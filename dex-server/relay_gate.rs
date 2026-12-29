// Included by patch_server_access.py in the pinned hbbr module.
async fn dex_ticket(action: &'static str, body: serde_json::Value) -> Option<serde_json::Value> {
    tokio::task::spawn_blocking(move || {
        let api = std::env::var("DEX_ACCESS_API")
            .unwrap_or_else(|_| "http://127.0.0.1:21120".to_owned());
        let reply = minreq::post(format!("{}/v1/relay-ticket/{}", api.trim_end_matches('/'), action))
            .with_header("Content-Type", "application/json")
            .with_body(body.to_string())
            .with_timeout(3)
            .send().ok()?;
        if reply.status_code != 200 { return None; }
        serde_json::from_slice(reply.as_bytes()).ok()
    }).await.ok()?
}

async fn dex_prove(stream: &mut impl StreamTrait, rf: &RequestRelay) -> Option<String> {
    let role = rf.switch_code.as_str();
    if rf.id.is_empty() || rf.uuid.is_empty() || !matches!(role, "initiator" | "target") {
        return None;
    }
    let mut body = serde_json::json!({"session_id":rf.uuid,"role":role,"id":rf.id});
    let binding = dex_ticket("inspect", body.clone()).await?;
    let generation = binding["generation"].as_str()?;
    let pk = sign::PublicKey::from_slice(&base64::decode(binding["pk"].as_str()?).ok()?)?;
    let nonce = sodiumoxide::randombytes::randombytes(32);
    timeout(3000, stream.send_raw(nonce.clone().into())).await.ok()?.ok()?;
    let proof = timeout(5000, stream.recv()).await.ok()??.ok()?;
    let mut expected = format!("DEX2-leg:{}:{}:", rf.uuid, role).into_bytes();
    expected.extend_from_slice(&nonce);
    if proof.len() != expected.len() + 64
        || sign::verify(&proof, &pk).ok()? != expected {
        return None;
    }
    body["generation"] = generation.into();
    let result = dex_ticket("consume", body).await?;
    if result["allowed"] != true { return None; }
    Some(generation.to_owned())
}
