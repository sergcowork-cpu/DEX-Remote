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
    generation: [u8; TOKEN_BYTES],
    records: Vec<Record>,
}

#[derive(Serialize, Deserialize)]
struct Record {
    verifier: [u8; TOKEN_BYTES],
    info: DeviceInfo,
}

pub struct Attempt {
    generation: [u8; TOKEN_BYTES],
    supports_v2: bool,
    trusted: bool,
    verifier: Option<[u8; TOKEN_BYTES]>,
    enroll: bool,
}

impl Attempt {
    pub fn disabled() -> Self {
        Self {
            generation: [0; TOKEN_BYTES],
            supports_v2: false,
            trusted: false,
            verifier: None,
            enroll: false,
        }
    }

    pub fn is_trusted(&self) -> bool {
        self.trusted
    }

    pub fn can_enroll(&self) -> bool {
        self.supports_v2 && !self.trusted
    }

    pub fn set_enroll(&mut self, enroll: bool) {
        self.enroll = enroll && self.supports_v2 && !self.trusted;
    }

    pub fn check(&self) -> ResultType<()> {
        if !self.trusted {
            return Ok(());
        }
        let _lock = lock()?;
        let store = read_store()?;
        let verifier = self
            .verifier
            .as_ref()
            .ok_or_else(|| anyhow!("Trusted-device verifier is unavailable"))?;
        if !utils::memcmp(&store.generation, &self.generation)
            || !store
                .records
                .iter()
                .any(|record| utils::memcmp(&record.verifier, verifier))
        {
            return Err(anyhow!(
                "Always-allow permission was revoked; reconnect and authenticate again"
            ));
        }
        Ok(())
    }

    pub fn finish(self, info: DeviceInfo) -> ResultType<Vec<u8>> {
        if !self.enroll || !self.supports_v2 {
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
        store.records.push(Record { verifier, info });
        if store.records.len() > MAX_DEVICES {
            let excess = store.records.len() - MAX_DEVICES;
            store.records.drain(0..excess);
        }
        write_store(&store)?;
        Ok(token.to_vec())
    }
}

pub fn begin(token: &[u8], supports_v2: bool) -> ResultType<Attempt> {
    let _lock = lock()?;
    let store = read_store()?;
    let verifier = if supports_v2 {
        token_verifier(token)
    } else {
        None
    };
    let trusted = verifier.is_some_and(|candidate| {
        store.records.iter().any(|record| {
            utils::memcmp(&record.verifier, &candidate)
        })
    });
    Ok(Attempt {
        generation: store.generation,
        supports_v2,
        trusted,
        verifier,
        enroll: false,
    })
}

pub fn clear() -> ResultType<()> {
    let _lock = lock()?;
    let mut store = Store::default();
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
    if path.exists() {
        std::fs::remove_file(&path)?;
    }
    std::fs::rename(&temporary, &path)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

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
            enroll: false,
        };
        attempt.set_enroll(true);
        assert!(attempt.is_trusted());
        assert!(!attempt.can_enroll());
        assert!(attempt.finish(DeviceInfo::default()).unwrap().is_empty());
    }
}
