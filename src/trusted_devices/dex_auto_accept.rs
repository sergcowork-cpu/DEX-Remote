use super::{random_token, token_verifier, DeviceInfo, TOKEN_BYTES};
use hbb_common::{
    anyhow::anyhow,
    config::Config2,
    password_security::symmetric_crypt,
    sodiumoxide::utils,
    ResultType,
};
use serde_derive::{Deserialize, Serialize};
use std::sync::{Mutex, MutexGuard};

const MAX_DEVICES: usize = 128;
static STORE_LOCK: Mutex<()> = Mutex::new(());

#[derive(Default, Serialize, Deserialize)]
struct Store {
    #[serde(default)]
    pin: String,
    generation: [u8; TOKEN_BYTES],
    records: Vec<Record>,
}

#[derive(Serialize, Deserialize)]
struct Record {
    verifier: [u8; TOKEN_BYTES],
    // Stable DEX device identity. Empty on pre-binding records; those require
    // manual approval once before a UUID-bound credential is issued.
    #[serde(default)]
    device_uuid: String,
    #[serde(default)]
    allow_uac: bool,
    info: DeviceInfo,
}

fn matches_device(record: &Record, verifier: &[u8; TOKEN_BYTES], device_uuid: &str) -> bool {
    !device_uuid.is_empty()
        && !record.device_uuid.is_empty()
        && record.device_uuid == device_uuid
        && utils::memcmp(&record.verifier, verifier)
}

pub struct Attempt {
    generation: [u8; TOKEN_BYTES],
    supports_v2: bool,
    trusted: bool,
    verifier: Option<[u8; TOKEN_BYTES]>,
    device_uuid: String,
    enroll: bool,
    allow_uac: bool,
}

impl Attempt {
    pub fn disabled() -> Self {
        Self {
            generation: [0; TOKEN_BYTES],
            supports_v2: false,
            trusted: false,
            verifier: None,
            device_uuid: String::new(),
            enroll: false,
            allow_uac: false,
        }
    }

    pub fn is_trusted(&self) -> bool {
        self.trusted
    }

    pub fn can_enroll(&self) -> bool {
        self.supports_v2 && !self.trusted && !self.device_uuid.is_empty()
    }

    pub fn set_enroll(&mut self, enroll: bool) {
        self.enroll = enroll
            && self.supports_v2
            && !self.trusted
            && !self.device_uuid.is_empty();
    }

    pub fn set_uac(&mut self, allowed: bool) {
        if !self.trusted {
            self.allow_uac = self.enroll && allowed;
        }
    }

    pub fn trusted_uac(&self) -> bool {
        self.trusted && self.allow_uac
    }

    pub fn check(&mut self) -> ResultType<()> {
        if !self.trusted {
            return Ok(());
        }
        let _lock = lock()?;
        let store = read_store()?;
        let verifier = self
            .verifier
            .as_ref()
            .ok_or_else(|| anyhow!("Trusted-device verifier is unavailable"))?;
        let record = store.records.iter().find(|record| {
            matches_device(record, verifier, &self.device_uuid)
        });
        self.allow_uac = record.is_some_and(|grant| grant.allow_uac);
        if !utils::memcmp(&store.generation, &self.generation) || record.is_none() {
            return Err(anyhow!(
                "Always-allow permission was revoked; reconnect and authenticate again"
            ));
        }
        Ok(())
    }

    pub fn finish(self, info: DeviceInfo) -> ResultType<Vec<u8>> {
        if !self.enroll || !self.supports_v2 || self.device_uuid.is_empty() {
            return Ok(Vec::new());
        }
        let _lock = lock()?;
        let mut store = read_store()?;
        if !utils::memcmp(&store.generation, &self.generation) {
            return Err(anyhow!(
                "Always-allow permission was revoked while the connection was pending"
            ));
        }
        let token = random_token()?;
        let verifier = token_verifier(&token)
            .ok_or_else(|| anyhow!("Could not create trusted-device verifier"))?;
        store
            .records
            .retain(|record| !utils::memcmp(&record.verifier, &verifier));
        store.records.push(Record {
            verifier,
            device_uuid: self.device_uuid,
            allow_uac: self.allow_uac,
            info,
        });
        if store.records.len() > MAX_DEVICES {
            let excess = store.records.len() - MAX_DEVICES;
            store.records.drain(0..excess);
        }
        write_store(&store)?;
        Ok(token.to_vec())
    }
}

pub fn begin(token: &[u8], supports_v2: bool, device_uuid: &str) -> ResultType<Attempt> {
    let _lock = lock()?;
    let store = read_store()?;
    let verifier = if supports_v2 {
        token_verifier(token)
    } else {
        None
    };
    let device_uuid = device_uuid.to_owned();
    let trusted = verifier.is_some_and(|candidate| {
        store.records.iter().any(|record| matches_device(record, &candidate, &device_uuid))
    });
    Ok(Attempt {
        generation: store.generation,
        supports_v2,
        trusted,
        verifier,
        device_uuid,
        enroll: false,
        allow_uac: false,
    })
}

fn management_id(record: &Record) -> String {
    crate::common::encode64(super::sha256::hash(record.device_uuid.as_bytes()).0)
}

pub fn pin() -> ResultType<String> {
    let _lock = lock()?;
    Ok(read_store()?.pin)
}

pub fn set_pin(pin: String) -> ResultType<()> {
    if !pin.bytes().all(|b| b.is_ascii_digit()) || pin.len() > 128 {
        return Err(anyhow!("Invalid PIN"));
    }
    let _lock = lock()?;
    let mut store = read_store()?;
    store.pin = pin;
    write_store(&store)
}

pub fn uac_devices() -> ResultType<String> {
    let _lock = lock()?;
    let store = read_store()?;
    let mut devices = std::collections::BTreeMap::new();
    for record in &store.records {
        devices.insert(management_id(record), serde_json::json!({
            "name": record.info.name, "id": record.info.id, "uac": record.allow_uac
        }));
    }
    Ok(serde_json::to_string(&devices)?)
}

pub fn revoke_uac(id: &str) -> ResultType<()> {
    let _lock = lock()?;
    let mut store = read_store()?;
    for record in &mut store.records {
        if record.allow_uac && management_id(record) == id {
            record.allow_uac = false;
        }
    }
    write_store(&store)
}

pub fn clear() -> ResultType<()> {
    let _lock = lock()?;
    let mut store = read_store()?;
    store.records.clear();
    store.generation = random_token()?;
    write_store(&store)
}

fn lock() -> ResultType<MutexGuard<'static, ()>> {
    STORE_LOCK
        .lock()
        .map_err(|_| anyhow!("Always-allow device storage lock is poisoned"))
}

fn store_path() -> std::path::PathBuf {
    let mut path = Config2::file();
    path.set_file_name("dex_auto_accept_v1");
    path
}

fn read_store() -> ResultType<Store> {
    let path = store_path();
    let encrypted = match std::fs::read(&path) {
        Ok(value) => value,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            let mut store = Store::default();
            store.generation = random_token()?;
            write_store(&store)?;
            return Ok(store);
        }
        Err(error) => return Err(error.into()),
    };
    let plaintext = symmetric_crypt(&encrypted, false)
        .map_err(|_| anyhow!("Could not decrypt always-allow device storage"))?;
    serde_json::from_slice(&plaintext)
        .map_err(|_| anyhow!("Invalid always-allow device storage"))
}

fn write_store(store: &Store) -> ResultType<()> {
    let path = store_path();
    let parent = path
        .parent()
        .ok_or_else(|| anyhow!("Always-allow storage directory is unavailable"))?;
    std::fs::create_dir_all(parent)?;
    let plaintext = serde_json::to_vec(store)?;
    let encrypted = symmetric_crypt(&plaintext, true)
        .map_err(|_| anyhow!("Could not encrypt always-allow device storage"))?;
    let temporary = path.with_extension("tmp");
    std::fs::write(&temporary, encrypted)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&temporary, std::fs::Permissions::from_mode(0o600))?;
    }
    std::fs::rename(&temporary, &path)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pin_is_optional_and_independent_of_device_revocation() {
        crate::trusted_devices::tests::initialize_config();
        assert!(pin().unwrap().is_empty());
        set_pin("123456".into()).unwrap();
        assert!(pin().unwrap() == "123456");
        clear().unwrap();
        assert!(pin().unwrap() == "123456");
        set_pin("987654".into()).unwrap();
        assert!(pin().unwrap() == "987654");
        set_pin(String::new()).unwrap();
        assert!(pin().unwrap().is_empty());
    }

    #[test]
    fn old_grants_preserve_trust_without_uac() {
        let legacy = serde_json::json!({
            "verifier": vec![7u8; TOKEN_BYTES],
            "device_uuid": "existing",
            "info": DeviceInfo::default(),
        });
        let record: Record = serde_json::from_value(legacy).unwrap();
        assert!(matches_device(&record, &[7; TOKEN_BYTES], "existing"));
        assert!(!record.allow_uac);
    }

    #[test]
    fn uac_is_persisted_only_with_explicit_enrollment() {
        for trust in [false, true] {
            for allow in [false, true] {
                let mut attempt = Attempt::disabled();
                attempt.supports_v2 = true;
                attempt.device_uuid = "controller".into();
                attempt.set_enroll(trust);
                attempt.set_uac(allow);
                assert_eq!(attempt.allow_uac, trust && allow);
            }
        }
    }

    #[test]
    fn trusted_tokens_are_bound_to_the_stable_device_uuid() {
        let record = Record {
            verifier: [7; TOKEN_BYTES],
            device_uuid: "stable-uuid-a".into(),
            info: DeviceInfo::default(),
            allow_uac: false,
        };
        assert!(matches_device(&record, &[7; TOKEN_BYTES], "stable-uuid-a"));
        assert!(!matches_device(&record, &[7; TOKEN_BYTES], "stable-uuid-b"));
        assert!(!matches_device(&record, &[7; TOKEN_BYTES], ""));
        assert!(!matches_device(&record, &[8; TOKEN_BYTES], "stable-uuid-a"));
    }

    #[test]
    fn legacy_trust_records_without_a_stable_uuid_require_manual_approval() {
        let record = Record {
            verifier: [7; TOKEN_BYTES],
            device_uuid: String::new(),
            info: DeviceInfo::default(),
            allow_uac: false,
        };
        assert!(!matches_device(&record, &[7; TOKEN_BYTES], "stable-uuid-a"));
    }

    #[test]
    fn disabled_attempt_cannot_become_trusted_or_enroll() {
        let mut attempt = Attempt::disabled();
        attempt.set_enroll(true);
        assert!(!attempt.is_trusted());
        assert!(!attempt.can_enroll());
        assert!(attempt.finish(DeviceInfo::default()).unwrap().is_empty());
    }

    #[test]
    fn an_existing_trust_grant_cannot_be_reenrolled_from_the_accept_dialog() {
        let mut attempt = Attempt {
            generation: [1; TOKEN_BYTES],
            supports_v2: true,
            trusted: true,
            verifier: Some([2; TOKEN_BYTES]),
            device_uuid: "device-uuid".into(),
            enroll: false,
            allow_uac: false,
        };
        attempt.set_enroll(true);
        assert!(attempt.is_trusted());
        assert!(!attempt.can_enroll());
        assert!(attempt.finish(DeviceInfo::default()).unwrap().is_empty());
    }
}
