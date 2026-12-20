#!/usr/bin/env python3
"""Apply DEX Access Manager enforcement to the pinned RustDesk server source."""
from pathlib import Path
import sys

root = Path(sys.argv[1] if len(sys.argv) > 1 else "server-src")
rv_path = root / "src/rendezvous_server.rs"
relay_path = root / "src/relay_server.rs"


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{path}: expected exactly one {label} anchor, found {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


rv_helper = r'''
// DEX Access Manager is loopback-only. A missing API is fail-closed.
async fn dex_api_post(path: &str, body: serde_json::Value) -> bool {
    let path = path.to_owned();
    tokio::task::spawn_blocking(move || {
        let api = std::env::var("DEX_ACCESS_API")
            .unwrap_or_else(|_| "http://127.0.0.1:21120".to_owned());
        minreq::post(format!("{}{}", api.trim_end_matches('/'), path))
            .with_header("Content-Type", "application/json")
            .with_body(body.to_string())
            .with_timeout(3)
            .send()
            .map(|response| response.status_code == 200)
            .unwrap_or(false)
    })
    .await
    .unwrap_or(false)
}

async fn dex_register_device(id: &str) -> bool {
    dex_api_post("/v1/register", serde_json::json!({"id": id, "name": id, "key": ""})).await
}

async fn dex_relay_authorized(id: &str) -> bool {
    dex_api_post("/v1/authorize", serde_json::json!({"id": id, "action": "relay"})).await
}

fn split_dex_switch_code(value: &str) -> (String, String) {
    if let Some(rest) = value.strip_prefix("DEX1:") {
        if let Some((id, original)) = rest.split_once(':') {
            return (id.to_owned(), original.to_owned());
        }
    }
    (String::new(), value.to_owned())
}
'''

replace_once(
    rv_path,
    "fn relay_request_for_peer(request: RequestRelay, addr: SocketAddr) -> RequestRelay {",
    rv_helper + "\nfn relay_request_for_peer(request: RequestRelay, addr: SocketAddr) -> RequestRelay {",
    "rendezvous helper insertion",
)

old_peer = r'''                Some(rendezvous_message::Union::RegisterPeer(rp)) => {
                    // B registered
                    if !rp.id.is_empty() && rp.id.len() <= MAX_PEER_ID_LEN {
                        log::trace!("New peer registered: {:?} {:?}", &rp.id, &addr);
                        self.update_addr(rp.id, addr, socket).await?;'''
new_peer = r'''                Some(rendezvous_message::Union::RegisterPeer(rp)) => {
                    // Keep the DEX computer inventory current even when the client reuses
                    // a previously confirmed public key and therefore skips RegisterPk.
                    if !rp.id.is_empty() && rp.id.len() <= MAX_PEER_ID_LEN {
                        if !dex_register_device(&rp.id).await {
                            log::warn!("DEX registration denied or Access Manager unavailable for {}", rp.id);
                            let mut response = RendezvousMessage::new();
                            response.set_register_peer_response(RegisterPeerResponse {
                                request_pk: true,
                                ..Default::default()
                            });
                            socket.send(&response, addr).await?;
                            return Ok(());
                        }
                        log::trace!("New peer registered: {:?} {:?}", &rp.id, &addr);
                        self.update_addr(rp.id, addr, socket).await?;'''
replace_once(rv_path, old_peer, new_peer, "RegisterPeer inventory hook")

old_pk = r'''                    let id = rk.id;
                    let ip = addr.ip().to_string();
                    if id.len() < 6 || id.len() > MAX_PEER_ID_LEN {
                        return send_rk_res(socket, addr, UUID_MISMATCH).await;
                    } else if !self.check_ip_blocker(&ip, &id).await {'''
new_pk = r'''                    let id = rk.id;
                    let ip = addr.ip().to_string();
                    if id.len() < 6 || id.len() > MAX_PEER_ID_LEN {
                        return send_rk_res(socket, addr, UUID_MISMATCH).await;
                    } else if !dex_register_device(&id).await {
                        log::warn!("DEX registration denied or Access Manager unavailable for {}", id);
                        return send_rk_res(socket, addr, register_pk_response::Result::NOT_SUPPORT).await;
                    } else if !self.check_ip_blocker(&ip, &id).await {'''
replace_once(rv_path, old_pk, new_pk, "RegisterPk policy hook")

old_relay = r'''                Some(rendezvous_message::Union::RequestRelay(rf)) => {
                    if let Err(err) = validate_relay_uuid(&rf.uuid) {
                        log::warn!(
                            "Drop RequestRelay from {addr}: {err} (length {})",
                            rf.uuid.len()
                        );
                        return false;
                    }
                    // there maybe several attempt, so sink can be none
                    if let Some(sink) = sink.take() {
                        self.tcp_punch.lock().await.insert(try_into_v4(addr), sink);
                    }
                    if let Some(peer) = self.pm.get_in_memory(&rf.id).await {
                        let mut msg_out = RendezvousMessage::new();
                        msg_out.set_request_relay(relay_request_for_peer(rf, addr));
                        let peer_addr = peer.read().await.socket_addr;
                        self.tx.send(Data::Msg(msg_out.into(), peer_addr)).ok();
                    }
                    return true;
                }'''
new_relay = r'''                Some(rendezvous_message::Union::RequestRelay(mut rf)) => {
                    if let Err(err) = validate_relay_uuid(&rf.uuid) {
                        log::warn!(
                            "Drop RequestRelay from {addr}: {err} (length {})",
                            rf.uuid.len()
                        );
                        return false;
                    }
                    let (initiator_id, original_switch_code) =
                        split_dex_switch_code(&rf.switch_code);
                    if !dex_relay_authorized(&initiator_id).await {
                        log::warn!("DEX Relay authorization denied for initiator {:?}", initiator_id);
                        let mut response = RendezvousMessage::new();
                        response.set_relay_response(RelayResponse {
                            uuid: rf.uuid,
                            refuse_reason: "DEX Remote: Relay permission required".to_owned(),
                            ..Default::default()
                        });
                        Self::send_to_sink(sink, response).await;
                        return true;
                    }
                    rf.switch_code = original_switch_code;
                    // there maybe several attempt, so sink can be none
                    if let Some(sink) = sink.take() {
                        self.tcp_punch.lock().await.insert(try_into_v4(addr), sink);
                    }
                    if let Some(peer) = self.pm.get_in_memory(&rf.id).await {
                        let mut msg_out = RendezvousMessage::new();
                        msg_out.set_request_relay(relay_request_for_peer(rf, addr));
                        let peer_addr = peer.read().await.socket_addr;
                        self.tx.send(Data::Msg(msg_out.into(), peer_addr)).ok();
                    }
                    return true;
                }'''
replace_once(rv_path, old_relay, new_relay, "RequestRelay policy hook")

relay_helper = r'''
// hbbr independently checks the initiator. The responder leg has an empty id
// and is intentionally exempt under the agreed initiator-only Relay policy.
async fn dex_relay_authorized(id: &str) -> bool {
    let id = id.to_owned();
    tokio::task::spawn_blocking(move || {
        let api = std::env::var("DEX_ACCESS_API")
            .unwrap_or_else(|_| "http://127.0.0.1:21120".to_owned());
        let body = serde_json::json!({"id": id, "action": "relay"}).to_string();
        minreq::post(format!("{}/v1/authorize", api.trim_end_matches('/')))
            .with_header("Content-Type", "application/json")
            .with_body(body)
            .with_timeout(3)
            .send()
            .map(|response| response.status_code == 200)
            .unwrap_or(false)
    })
    .await
    .unwrap_or(false)
}

fn split_dex_licence_key(value: &str) -> (&str, &str) {
    value.rsplit_once("|DEX1:").unwrap_or((value, ""))
}
'''

replace_once(
    relay_path,
    "async fn make_pair_(",
    relay_helper + "\nasync fn make_pair_(",
    "hbbr helper insertion",
)

old_check = r'''                if !key.is_empty() && rf.licence_key != key {
                    log::warn!("Relay authentication failed from {} - invalid key", addr);
                    return;
                }
                if !rf.uuid.is_empty() {'''
new_check = r'''                let (server_licence_key, dex_initiator_id) =
                    split_dex_licence_key(&rf.licence_key);
                if !key.is_empty() && server_licence_key != key {
                    log::warn!("Relay authentication failed from {} - invalid key", addr);
                    return;
                }
                if !rf.id.is_empty() && !dex_relay_authorized(dex_initiator_id).await {
                    log::warn!("DEX Relay authorization denied for initiator {:?}", dex_initiator_id);
                    return;
                }
                if !rf.uuid.is_empty() {'''
replace_once(relay_path, old_check, new_check, "hbbr licence and Relay policy hook")

print("DEX Access Manager registration and initiator-only Relay enforcement applied")
