use super::TOKEN_BYTES;
use base::message_proto::{login_response, message, LoginResponse, Message};
use hbb_common::{
    anyhow::anyhow,
    bail,
    config::{Config, PeerConfig, PeerInfoSerde},
    password_security::symmetric_crypt,
    tokio, ResultType,
};
use serde_derive::{Deserialize, Serialize};
use std::convert::TryInto;

#[derive(Default)]
pub struct Session {
    credentials: Option<Credentials>,
    supported: bool,
    requested: bool,
    legacy: bool,
    loaded_token: Option<Vec<u8>>,
}

impl Session {
    pub async fn respond(
        &mut self,
        response: LoginResponse,
        interface: &impl crate::client::Interface,
    ) -> LoginResponse {
        match self.response(&response).await {
            Ok(supported) => {
                interface.get_lch().write().unwrap().enable_trusted_devices = supported
            }
            Err(error) => {
                interface.get_lch().write().unwrap().enable_trusted_devices = false;
                const ERROR_LOG_INTERVAL: std::time::Duration = std::time::Duration::from_secs(30);
                hbb_common::throttled_log!(
                    ERROR_LOG_INTERVAL,
                    error,
                    "Trusted-device storage: {error}"
                );
                interface.msgbox(
                    "custom-error-trusted-device",
                    "Error",
                    &format!("Trusted-device storage: {error}"),
                    "",
                );
            }
        }
        response
    }

    pub fn new(
        login: &crate::client::LoginConfigHandler,
        secured: bool,
        key: Option<&[u8]>,
    ) -> ResultType<Self> {
        // Direct-IP sessions have no authenticated rendezvous-server identity. Do not
        // send or persist trusted-device bearer tokens to an unconfirmed endpoint.
        if crate::common::is_direct_ip_access(login.get_id()) {
            return Ok(Self::default());
        }
        let Some(key) = key.filter(|_| secured) else {
            return Ok(Self::default());
        };
        let mut servers = login
            .other_server
            .as_ref()
            .map(|(_, server, _)| vec![server.clone()])
            .unwrap_or_else(Config::get_rendezvous_servers);
        servers.sort();
        let namespace = serde_json::to_string(&servers)?;
        let credentials = Credentials::new(login.get_id().to_owned(), namespace, key)?;
        Ok(Self {
            credentials: Some(credentials),
            ..Default::default()
        })
    }

    /// Select a stable credential key supplied by the host before authentication.
    /// Existing credentials under the old rendezvous ID remain a migration fallback.
    pub fn set_host_identity(&mut self, host_uuid: &[u8], legacy_id: &str) {
        if let Some(credentials) = self.credentials.as_mut() {
            credentials.set_host_identity(host_uuid, legacy_id);
        }
    }

    #[cfg(test)]
    pub async fn login(&mut self, message: Message) -> ResultType<Message> {
        self.login_with_challenge(message, "").await
    }

    pub async fn login_with_challenge(&mut self, mut message: Message, nonce: &str) -> ResultType<Message> {
        self.supported = false;
        self.requested = false;
        self.legacy = false;
        self.loaded_token = None;
        if let Some(message::Union::LoginRequest(request)) = message.union.as_mut() {
            request.my_legacy_id = Config::get_option("dex_stable_id");
            if crate::is_dex_remote() && request.my_legacy_id.is_empty() {
                request.my_legacy_id = Config::get_id();
            }
        }
        if let (Some(credentials), Some(message::Union::LoginRequest(request))) =
            (self.credentials.clone(), message.union.as_mut())
        {
            request.trusted_device_v2_supported = true;
            self.legacy = !request.hwid.is_empty();
            let needs_credential = if crate::is_dex_remote() {
                request.password.is_empty() && !nonce.is_empty()
            } else {
                !request.password.is_empty()
            };
            if needs_credential {
                request.trusted_device_v2_token.clear();
                let token = match tokio::task::spawn_blocking(move || credentials.load()).await? {
                    Ok(token) => token.unwrap_or_default(),
                    Err(error) => {
                        self.credentials = None;
                        self.legacy = false;
                        request.trusted_device_v2_supported = false;
                        const LOG_INTERVAL: std::time::Duration =
                            std::time::Duration::from_secs(30);
                        hbb_common::throttled_log!(LOG_INTERVAL, warn,
                            "Trusted-device credential unavailable; using normal authentication for this connection: {error}");
                        return Ok(message);
                    }
                };
                if !token.is_empty() {
                    self.loaded_token = Some(token.clone());
                }
                if crate::is_dex_remote() {
                    let mut challenge = b"DEX2-trust".to_vec();
                    challenge.extend_from_slice(nonce.as_bytes());
                    challenge.extend_from_slice(request.my_legacy_id.as_bytes());
                    let mut envelope = Config::get_key_pair().1;
                    envelope.extend_from_slice(&crate::common::dex_signed_message(&challenge)?);
                    envelope.extend_from_slice(&token);
                    request.trusted_device_v2_token = envelope.into();
                } else {
                    request.trusted_device_v2_token = token.into();
                }
            }
        }
        Ok(message)
    }

    pub fn outgoing(&mut self, mut message: Message) -> Message {
        if let Some(message::Union::Auth2fa(auth)) = message.union.as_mut() {
            self.legacy = false;
            auth.trust_this_device &= self.supported && self.credentials.is_some();
            self.requested = auth.trust_this_device;
        }
        message
    }

    pub async fn response(&mut self, response: &LoginResponse) -> ResultType<bool> {
        self.supported = response.trusted_device_v2_supported && self.credentials.is_some();
        let Some(credentials) = self.credentials.clone() else {
            return Ok(false);
        };
        if let Some(login_response::Union::PeerInfo(info)) = response.union.as_ref() {
            let token = response.trusted_device_v2_token.to_vec();
            if self.requested && token.is_empty() {
                bail!("Login succeeded, but the host did not remember this device");
            }
            let info = PeerInfoSerde {
                username: info.username.clone(),
                hostname: info.hostname.clone(),
                platform: info.platform.clone(),
            };
            if !token.is_empty() {
                if !self.requested
                    && !response.dex_auto_accept
                    && !(self.legacy && response.trusted_device_v2_supported)
                {
                    bail!("Host returned an unsolicited trusted-device credential");
                }
                tokio::task::spawn_blocking(move || credentials.save(&token, info)).await??;
            } else if let Some(previous_token) = self.loaded_token.take() {
                // A credential loaded under the old rendezvous ID is copied to the
                // stable host UUID only after the host has accepted the login.
                tokio::task::spawn_blocking(move || credentials.save(&previous_token, info)).await??;
            }
        }
        Ok(self.supported)
    }
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Issuer {
    namespace: String,
    public_key: Option<[u8; TOKEN_BYTES]>,
}

#[derive(Serialize, Deserialize)]
struct SavedToken {
    issuer: Issuer,
    ciphertext: Vec<u8>,
}

#[derive(Clone)]
pub(super) struct Credentials {
    peer_id: String,
    issuer: Issuer,
    legacy: Vec<(String, Issuer)>,
}

impl Credentials {
    pub fn new(peer_id: String, namespace: String, public_key: &[u8]) -> ResultType<Self> {
        Ok(Self {
            peer_id,
            issuer: Issuer {
                namespace,
                public_key: Some(
                    public_key
                        .try_into()
                        .map_err(|_| anyhow!("Invalid trusted host public key"))?,
                ),
            },
            legacy: Vec::new(),
        })
    }

    pub fn set_host_identity(&mut self, host_uuid: &[u8], legacy_id: &str) {
        if host_uuid.is_empty() {
            return;
        }
        let stable_id = format!("uuid:{}", crate::encode64(host_uuid.to_vec()));
        if self.peer_id != stable_id {
            self.legacy.push((self.peer_id.clone(), self.issuer.clone()));
            self.peer_id = stable_id.clone();
            if self.issuer.public_key.is_none() {
                self.issuer.namespace = format!("direct-ip-uuid:{stable_id}");
            }
        }
        // Keep the original rendezvous ID as a compatibility lookup for clients
        // that have not yet migrated their saved token to the UUID key.
        if !legacy_id.is_empty()
            && legacy_id != self.peer_id
            && self.issuer.public_key.is_some()
            && !self.legacy.iter().any(|(id, _)| id == legacy_id)
        {
            self.legacy.push((legacy_id.to_owned(), self.issuer.clone()));
        }
    }

    pub fn load(&self) -> ResultType<Option<Vec<u8>>> {
        let value = PeerConfig::get_trusted_device_v2(&self.peer_id)?;
        match self.decode(&value, &self.issuer) {
            Ok(Some(token)) => return Ok(Some(token)),
            Ok(None) => {},
            Err(error) => {
                const LOG_INTERVAL: std::time::Duration = std::time::Duration::from_secs(30);
                hbb_common::throttled_log!(LOG_INTERVAL, warn,
                    "Ignoring invalid trusted-device credential; re-enrollment is available: {error}");
            }
        }
        for (legacy_id, legacy_issuer) in &self.legacy {
            let legacy_value = PeerConfig::get_trusted_device_v2(legacy_id)?;
            if !legacy_value.is_empty() {
                if let Some(token) = self.decode(&legacy_value, legacy_issuer)? {
                    return Ok(Some(token));
                }
            }
        }
        Ok(None)
    }

    fn decode(&self, value: &str, issuer: &Issuer) -> ResultType<Option<Vec<u8>>> {
        if value.is_empty() {
            return Ok(None);
        }
        let saved: SavedToken = serde_json::from_str(value)
            .map_err(|_| anyhow!("Invalid stored trusted-device credential"))?;
        if &saved.issuer != issuer {
            return Ok(None);
        }
        let token = symmetric_crypt(&saved.ciphertext, false)
            .map_err(|_| anyhow!("Could not decrypt trusted-device credential"))?;
        if token.len() != TOKEN_BYTES {
            bail!("Invalid stored trusted-device credential");
        }
        Ok(Some(token))
    }

    pub fn save(&self, token: &[u8], info: PeerInfoSerde) -> ResultType<()> {
        if token.len() != TOKEN_BYTES {
            bail!("Invalid issued trusted-device credential");
        }
        let ciphertext = symmetric_crypt(token, true)
            .map_err(|_| anyhow!("Could not encrypt trusted-device credential"))?;
        let saved = SavedToken {
            issuer: self.issuer.clone(),
            ciphertext,
        };
        PeerConfig::set_trusted_device_v2(&self.peer_id, serde_json::to_string(&saved)?, info)
    }
}
