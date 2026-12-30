use super::{ConnAuditPrimaryAuth, ConnAuditTwoFactor, Connection};
use crate::trusted_devices::{
    authority::Unavailable,
    host::{self, LoginProof},
    DeviceInfo,
};
use base::message_proto::LoginResponse;

impl Connection<'_> {
    pub(super) async fn begin_trusted_device(&mut self) -> bool {
        if self.conn_audit_primary_auth != ConnAuditPrimaryAuth::PermanentPassword
            || (!self.stream.is_secured() && !crate::common::is_direct_ip_access(&self.lr.username))
            || self.require_2fa.is_none()
            || self.from_switch
            || !hbb_common::config::Config::get_bool_option(
                base::config::keys::OPTION_ENABLE_TRUSTED_DEVICES,
            )
            || (!self.lr.trusted_device_v2_supported && self.lr.hwid.is_empty())
        {
            self.lr.trusted_device_v2_token.clear();
            return true;
        }
        let result = match LoginProof::from_login(&mut self.lr, &self.hash) {
            Ok(proof) => host::begin(proof).await,
            Err(error) => Err(error),
        };
        match result {
            Ok(Some((attempt, valid, totp))) => {
                self.trusted_device = attempt;
                self.require_2fa = Some(totp);
                if valid {
                    self.require_2fa = None;
                    self.set_conn_audit_two_factor(ConnAuditTwoFactor::TrustedDevice);
                }
                true
            }
            Ok(None) => true,
            Err(error) => {
                self.send_login_error_before_close(error).await;
                false
            }
        }
    }

    pub(super) async fn check_trusted_device(&mut self) -> bool {
        if let Some(attempt) = self.trusted_device.as_mut() {
            if let Err(error) = attempt.check().await {
                if self.conn_audit_two_factor == ConnAuditTwoFactor::Totp
                    && error.is::<Unavailable>()
                {
                    // Retain the ticket for the final authentication check.
                    attempt.enroll = false;
                    host::log_unavailable(&error);
                    return true;
                }
                self.trusted_device = None;
                self.send_login_error_before_close(error).await;
                self.on_close("Trusted-device authentication failed", false)
                    .await;
                return false;
            }
        }
        let dex_auto_accept_error = self
            .dex_auto_accept
            .as_mut()
            .and_then(|attempt| attempt.check().err());
        if let Some(error) = dex_auto_accept_error {
            self.dex_auto_accept = None;
            self.send_login_error_before_close(error).await;
            self.on_close("DEX Remote always-allow authentication failed", false)
                .await;
            return false;
        }
        true
    }

    pub(super) async fn enroll_trusted_device(&mut self, response: &mut LoginResponse) -> bool {
        let Some(attempt) = self.trusted_device.take() else {
            return true;
        };
        if !response.has_peer_info()
            || self.conn_audit_primary_auth != ConnAuditPrimaryAuth::PermanentPassword
        {
            return true;
        }
        let info = DeviceInfo {
            id: self.lr.my_id.clone(),
            name: self.lr.my_name.clone(),
            platform: self.lr.my_platform.clone(),
            ..Default::default()
        };
        match attempt.finish(info).await {
            Ok(token) => {
                response.trusted_device_v2_supported = self.lr.trusted_device_v2_supported;
                response.trusted_device_v2_token = token.into();
                true
            }
            Err(error) => {
                if self.conn_audit_two_factor == ConnAuditTwoFactor::Totp
                    && error.is::<Unavailable>()
                {
                    host::log_unavailable(&error);
                    return true;
                }
                self.send_login_error_before_close(error).await;
                self.on_close("Trusted-device enrollment failed", false)
                    .await;
                false
            }
        }
    }

    pub(super) fn begin_dex_auto_accept(&mut self) -> hbb_common::ResultType<bool> {
        // Tokens are bearer credentials. Only accept or issue them over the authenticated
        // rendezvous transport, never for a direct-IP endpoint with no verified server key.
        if !self.lr.trusted_device_v2_supported
            || !self.stream.is_secured()
            || crate::common::is_direct_ip_access(&self.lr.username)
            || self.lr.my_legacy_id.is_empty()
        {
            self.lr.trusted_device_v2_token.clear();
            self.dex_auto_accept = None;
            return Ok(false);
        }
        use hbb_common::sodiumoxide::crypto::sign;
        let envelope = std::mem::take(&mut self.lr.trusted_device_v2_token);
        let mut challenge = b"DEX2-trust".to_vec();
        challenge.extend_from_slice(self.hash.challenge.as_bytes());
        challenge.extend_from_slice(self.lr.my_legacy_id.as_bytes());
        let end = 32 + 64 + challenge.len();
        self.dex_auto_accept = None;
        if envelope.len() != end && envelope.len() != end + crate::trusted_devices::TOKEN_BYTES {
            return Ok(false);
        }
        let Some(key) = sign::PublicKey::from_slice(&envelope[..32]) else {
            return Ok(false);
        };
        if sign::verify(&envelope[32..end], &key).ok() != Some(challenge) {
            return Ok(false);
        }
        let identity = format!("DEX2:{}:{}", crate::common::encode64(&envelope[..32]), self.lr.my_legacy_id);
        let attempt = crate::trusted_devices::dex_auto_accept::begin(
            &envelope[end..], true, &identity,
        )?;
        let trusted = attempt.is_trusted();
        self.dex_auto_accept = Some(attempt);
        Ok(trusted)
    }

    pub(super) fn enroll_dex_auto_accept(&mut self, response: &mut LoginResponse) -> bool {
        let Some(attempt) = self.dex_auto_accept.take() else {
            return true;
        };
        if !response.has_peer_info()
            || self.conn_audit_primary_auth != ConnAuditPrimaryAuth::Click
        {
            return true;
        }
        let info = DeviceInfo {
            time: hbb_common::get_time(),
            expires_at: Some(0),
            id: self.lr.my_id.clone(),
            name: self.lr.my_name.clone(),
            platform: self.lr.my_platform.clone(),
        };
        match attempt.finish(info) {
            Ok(token) if !token.is_empty() => {
                response.trusted_device_v2_supported = true;
                response.dex_auto_accept = true;
                response.trusted_device_v2_token = token.into();
            }
            Ok(_) => {}
            Err(error) => {
                // A failed enrollment must not turn a manually approved session into a denial.
                // No token is issued, so the next connection will require manual approval again.
                super::log::warn!("Could not save DEX Remote always-allow permission: {error:#}");
            }
        }
        true
    }
}
