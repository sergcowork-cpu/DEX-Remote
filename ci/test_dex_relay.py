"""Isolated container transport test. Generate rendezvous_pb2 from the pinned server first."""
import asyncio
import base64
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import uuid

import websockets
from nacl.signing import SigningKey
from rendezvous_pb2 import RendezvousMessage as Message

HOST = "127.0.0.1"
RELAY = socket.gethostbyname(socket.gethostname())
KEY = "dex-test"
SOURCE, TARGET = "1111111111", "2222222222"


async def send(writer, payload):
    width = 1 if len(payload) < 64 else 2
    writer.write(((len(payload) << 2) + width - 1).to_bytes(width, "little") + payload)
    await writer.drain()


async def receive(reader):
    first = await reader.readexactly(1)
    header = first + await reader.readexactly(first[0] & 3)
    return await reader.readexactly(int.from_bytes(header, "little") >> 2)


async def response(reader):
    for _ in range(2):
        packet = Message.FromString(await receive(reader))
        if not packet.HasField("key_exchange"):
            assert packet.HasField("relay_response"), packet.WhichOneof("union")
            return packet.relay_response
    raise AssertionError("Missing response")


async def connect(role, device, session, key, ws):
    packet = Message()
    leg = packet.request_relay
    leg.id, leg.uuid, leg.switch_code, leg.licence_key = device, session, role, KEY
    if ws:
        stream = await websockets.connect(f"ws://{RELAY}:21119")
        write, read = stream.send, stream.recv
    else:
        reader, stream = await asyncio.open_connection(RELAY, 21117)
        write = lambda data: send(stream, data)
        read = lambda: receive(reader)
    await write(packet.SerializeToString())
    nonce = await read()
    assert len(nonce) == 32
    await write(bytes(key.sign(f"DEX2-leg:{session}:{role}:".encode() + nonce)))
    return (stream, None if ws else reader)


async def test_pair(target, keys, reverse, ws):
    session = str(uuid.uuid4())
    controller, request = await asyncio.open_connection(HOST, 21116)
    packet = Message()
    peer = packet.punch_hole_request if reverse else packet.request_relay
    peer.id, peer.switch_code = TARGET, f"DEX1:{SOURCE}:"
    if reverse:
        peer.licence_key = KEY
    else:
        peer.uuid, peer.relay_server, peer.secure = session, HOST, True
    await send(request, packet.SerializeToString())
    forwarded = Message.FromString(await asyncio.to_thread(target.recv, 65535))
    route = getattr(forwarded, forwarded.WhichOneof("union"))
    ack, reply = await asyncio.open_connection(HOST, 21116)
    answer = Message()
    rr = answer.relay_response
    rr.id, rr.uuid, rr.relay_server, rr.socket_addr = TARGET, session, HOST, route.socket_addr
    rr.refuse_reason = base64.b64encode(keys[TARGET].sign(b"DEX2-response" + rr.SerializeToString())).decode()
    await send(reply, answer.SerializeToString())
    assert (await response(ack)).uuid == session
    assert (await response(controller)).uuid == session
    reply.close()
    request.close()
    wrong, rejected = await connect("initiator", SOURCE, session, keys[TARGET], False)
    assert await rejected.read(1) == b""
    wrong.close()
    a, reader_a = await connect("initiator", SOURCE, session, keys[SOURCE], ws)
    b, reader_b = await connect("target", TARGET, session, keys[TARGET], ws)
    if ws:
        await a.send(b"hello")
        assert await b.recv() == b"hello"
        await b.send(b"reply")
        assert await a.recv() == b"reply"
        await a.close()
        await b.close()
    else:
        a.write(b"hello")
        assert await reader_b.readexactly(5) == b"hello"
        b.write(b"reply")
        assert await reader_a.readexactly(5) == b"reply"
        a.close()
        b.close()
    reader, replay = await asyncio.open_connection(RELAY, 21117)
    packet = Message()
    leg = packet.request_relay
    leg.id, leg.uuid, leg.switch_code, leg.licence_key = SOURCE, session, "initiator", KEY
    await send(replay, packet.SerializeToString())
    assert await reader.read(1) == b""
    replay.close()
    print("PASS", "NAT" if reverse else "explicit", "WS" if ws else "TCP", flush=True)


async def main():
    keys = {device: SigningKey.generate() for device in (SOURCE, TARGET)}
    sockets = {}
    for device, key in keys.items():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(4)
        sock.connect((HOST, 21116))
        sockets[device] = sock
        packet = Message()
        pk = packet.register_pk
        pk.id, pk.uuid, pk.pk = device, uuid.uuid4().bytes, bytes(key.verify_key)
        sock.send(packet.SerializeToString())
        result = Message.FromString(sock.recv(65535))
        assert result.HasField("register_pk_response") and result.register_pk_response.result == 0
    for reverse in (False, True):
        for ws in (False, True):
            await asyncio.wait_for(test_pair(sockets[TARGET], keys, reverse, ws), 12)
    for sock in sockets.values():
        sock.close()


if __name__ == "__main__":
    binaries = Path(sys.argv[1]).resolve()
    manager = Path(sys.argv[2]).resolve()
    with tempfile.TemporaryDirectory() as work:
        processes = []
        try:
            for cmd in ([sys.executable, manager], [binaries/"hbbs", "-b", HOST, "-k", KEY],
                        [binaries/"hbbr", "-b", RELAY, "-k", KEY]):
                processes.append(subprocess.Popen(cmd, cwd=work, env=dict(os.environ,
                    DEX_DB=work+"/test.db", DEX_ACCESS_API="http://127.0.0.1:21120")))
            import time
            time.sleep(2)
            assert all(p.poll() is None for p in processes)
            asyncio.run(main())
        finally:
            for p in processes:
                p.terminate()
                p.wait(timeout=5)
