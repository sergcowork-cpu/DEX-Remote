#!/usr/bin/env python3
"""Apply the DEX access-policy integration to the pinned RustDesk server source.

The patch intentionally uses existing protobuf fields so the pinned hbb_common
submodule does not need to be forked. DEX identity is carried in switch_code
(rendezvous request) and as a suffix of licence_key (hbbr request).
"""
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
// DEX access checks run against the loopback-only Access Manager API. A missing
// API is a fail-closed condition: the server must not silently bypass an enabled policy.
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

old_branch = r'''                Some(rendezvous_message::Union::RequestRelay(rf)) => {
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
new_branch = r'''                Some(rendezvous_message::Union::RequestRelay(mut rf)) => {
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
                    // Strip the DEX identity envelope before forwarding the original switch code.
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
replace_once(rv_path, old_branch, new_branch, "RequestRelay branch")

relay_helper = r'''
// hbbr independently enforces the initiator's DEX Relay grant. The responder leg
// has no target id and is deliberately not required to hold a Relay grant.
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
    "relay helper insertion",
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
replace_once(relay_path, old_check, new_check, "hbbr licence check")

print("DEX access-policy patch applied successfully")
