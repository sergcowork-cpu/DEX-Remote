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

replace_once(rv_path, "if peer.info.ip != ip && peer.pk != rk.pk {",
             "if peer.pk != rk.pk {", "pin registered device key")
replace_once(rv_path, "if peer.uuid.is_empty() {", "if peer.uuid.is_empty() && peer.pk.is_empty() {", "first registration")

replace_once(rv_path, "fn split_dex_switch_code(", r"""
struct DexPending {
    source: String,
    target: String,
    uuid: Option<String>,
    started: Instant,
}
static DEX_PENDING: Lazy<Mutex<HashMap<SocketAddr, DexPending>>> = Lazy::new(Default::default);

async fn dex_pending(addr: SocketAddr, source: String, target: String, uuid: Option<String>) {
    let mut pending = DEX_PENDING.lock().await;
    pending.retain(|_, entry| entry.started.elapsed().as_secs() < 30);
    let addr = try_into_v4(addr);
    pending.remove(&addr);
    if pending.len() < 4096 && !source.is_empty() && source != target {
        pending.insert(addr, DexPending {source, target, uuid, started: Instant::now()});
    }
}

fn split_dex_switch_code(""", "pending relay requests")
replace_once(rv_path, "rf.switch_code = original_switch_code;", """rf.switch_code = original_switch_code;
                    dex_pending(addr, initiator_id, rf.id.clone(), Some(rf.uuid.clone())).await;""", "explicit relay")
replace_once(rv_path, "allow_err!(self.handle_tcp_punch_hole_request(addr, ph, key, ws).await);", """
                    let mut ph = ph;
                    let (source, original) = split_dex_switch_code(&ph.switch_code);
                    ph.switch_code = original;
                    dex_pending(addr, source, ph.id.clone(), None).await;
                    allow_err!(self.handle_tcp_punch_hole_request(addr, ph, key, ws).await);""", "NAT relay")
replace_once(rv_path, "let addr_b = AddrMangle::decode(&rr.socket_addr);", r"""let addr_b = AddrMangle::decode(&rr.socket_addr);
                    let pending_addr = try_into_v4(addr_b);
                    let Some(request) = DEX_PENDING.lock().await.remove(&pending_addr) else { return false };
                    if request.started.elapsed().as_secs() >= 30 || request.target != rr.id()
                        || request.uuid.as_ref().map_or(false, |uuid| uuid != &rr.uuid)
                        || rr.uuid.is_empty() || !self.tcp_punch.lock().await.contains_key(&pending_addr) {
                        return false;
                    }
                    let Some(source) = self.pm.get(&request.source).await else { return false };
                    let Some(target) = self.pm.get(&request.target).await else { return false };
                    let source_pk = source.read().await.pk.clone();
                    let target_pk = target.read().await.pk.clone();
                    let Some(pk) = sign::PublicKey::from_slice(&target_pk) else { return false };
                    let Ok(proof) = base64::decode(&rr.refuse_reason) else { return false };
                    let Ok(signed) = sign::verify(&proof, &pk) else { return false };
                    let Some(body) = signed.strip_prefix(b"DEX2-response") else { return false };
                    let Ok(verified) = RelayResponse::parse_from_bytes(body) else { return false };
                    if verified.socket_addr != rr.socket_addr || verified.uuid != rr.uuid
                        || verified.id() != rr.id() || verified.relay_server != rr.relay_server
                        || !verified.refuse_reason.is_empty() { return false; }
                    rr = verified;
                    if !dex_api_post("/v1/relay-ticket/issue", serde_json::json!({
                        "session_id": rr.uuid, "initiator": request.source, "target": request.target,
                        "initiator_pk": base64::encode(&source_pk), "target_pk": base64::encode(&target_pk)
                    })).await { return false; }
                    let mut ack = RendezvousMessage::new();
                    ack.set_relay_response(RelayResponse { uuid: rr.uuid.clone(), ..Default::default() });
                    Self::send_to_sink(sink, ack).await;""", "signed response")

helper = Path(__file__).with_name("relay_gate.rs").read_text(encoding="utf-8")
replace_once(relay_path, "async fn make_pair_(", helper + "\nasync fn make_pair_(", "relay gate")
replace_once(relay_path, "if !rf.uuid.is_empty() {", """let Some(pair_id) = dex_prove(&mut stream, &rf).await else { return };
                let mut rf = rf;
                rf.uuid = pair_id;
                if !rf.uuid.is_empty() {""", "both relay legs")
replace_once(relay_path, 'log::info!("Relayrequest {} from {} got paired", rf.uuid, addr);',
             'log::info!("DEX relay paired from {}", addr);', "private pairing id")
replace_once(relay_path, 'log::info!("New relay request {} from {}", rf.uuid, addr);',
             'log::info!("New DEX relay request from {}", addr);', "private waiter id")
print("DEX signed relay gate applied")
