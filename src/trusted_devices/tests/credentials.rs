use super::*;
use hbb_common::password_security::symmetric_crypt;

#[test]
fn id_credentials_saved_before_direct_ip_support_remain_readable() {
    const NAMESPACE: &str = "[\"rs.example.com\"]";
    const PUBLIC_KEY: [u8; TOKEN_BYTES] = [1; TOKEN_BYTES];

    initialize_config();
    let peer_id = uuid::Uuid::new_v4().to_string();
    let token = random_token().unwrap();
    let saved = serde_json::json!({
        "issuer": {
            "namespace": NAMESPACE,
            "public_key": PUBLIC_KEY,
        },
        "ciphertext": symmetric_crypt(&token, true).unwrap(),
    });
    PeerConfig::set_trusted_device_v2(&peer_id, saved.to_string(), Default::default()).unwrap();

    let credentials = Credentials::new(peer_id, NAMESPACE.into(), &PUBLIC_KEY).unwrap();
    assert_eq!(credentials.load().unwrap(), Some(token.to_vec()));
}


#[test]
fn host_uuid_migrates_existing_id_credential_and_survives_id_rotation() {
    const NAMESPACE: &str = "[\\\"rs.example.com\\\"]";
    const PUBLIC_KEY: [u8; TOKEN_BYTES] = [2; TOKEN_BYTES];

    initialize_config();
    let old_id = uuid::Uuid::new_v4().to_string();
    let host_uuid = uuid::Uuid::new_v4().as_bytes().to_vec();
    let token = random_token().unwrap();
    let saved = serde_json::json!({
        "issuer": {
            "namespace": NAMESPACE,
            "public_key": PUBLIC_KEY,
        },
        "ciphertext": symmetric_crypt(&token, true).unwrap(),
    });
    PeerConfig::set_trusted_device_v2(&old_id, saved.to_string(), Default::default()).unwrap();

    let mut credentials = Credentials::new(old_id.clone(), NAMESPACE.into(), &PUBLIC_KEY).unwrap();
    credentials.set_host_identity(&host_uuid, "");
    assert_eq!(credentials.load().unwrap(), Some(token.to_vec()));

    let new_token = random_token().unwrap();
    credentials.save(&new_token, Default::default()).unwrap();
    assert_eq!(credentials.load().unwrap(), Some(new_token.to_vec()));
    assert_eq!(
        PeerConfig::get_trusted_device_v2(&old_id).unwrap(),
        saved.to_string(),
        "Migration must not destroy the legacy entry before the new credential is saved"
    );
}
