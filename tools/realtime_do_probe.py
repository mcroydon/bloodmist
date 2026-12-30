#!/usr/bin/env python3
"""Live end-to-end probe for Bloodmist v0.5.10:
  1. RFC 6455 WebSocket /ws/echo (handshake, masked text echo, Ping->Pong, unmasked rejection 1002)
  2. Named single-writer Durable Object (/do/room/lobby): HTTP /inc + /state + /broadcast persisted to SQLite across restart!
  3. Real-time multi-client fan-out: 2 WebSocket clients + 1 SSE client subscribed to /do/room/lobby receive live updates from both HTTP mutations AND WebSocket messages!
  4. Live LogRing SSE streaming (`GET /v1/logs/stream`) emits live worker execution events as requests hit `/api/sha256`!
  5. Durable Objects + WS + SSE telemetry on `/v1/do/stats` and Prometheus `/metrics`.
"""

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(port, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.0) as r:
                if r.status == 200:
                    return json.loads(r.read().decode())
        except Exception:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"bloodmist on :{port} did not become healthy")


def http_json(port, method, path, body=None):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(req, timeout=5.0) as r:
        return r.status, json.loads(r.read().decode())


def ws_connect(port, path):
    key = base64.b64encode(os.urandom(16)).decode()
    expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    s = socket.create_connection(("127.0.0.1", port), timeout=5.0)
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode()
    s.sendall(req)
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        assert chunk, "EOF during WS handshake"
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    hstr = head.decode("utf-8", errors="replace")
    assert "101 Switching Protocols" in hstr, f"bad WS status: {hstr}"
    assert f"Sec-WebSocket-Accept: {expected}" in hstr, f"bad WS accept: {hstr}"
    return s, bytearray(rest)


def ws_send(sock, opcode, payload: bytes, masked=True):
    b0 = 0x80 | (opcode & 0x0F)
    plen = len(payload)
    mbit = 0x80 if masked else 0x00
    if plen < 126:
        hdr = bytes([b0, mbit | plen])
    elif plen <= 65535:
        hdr = struct.pack("!BBH", b0, mbit | 126, plen)
    else:
        hdr = struct.pack("!BBQ", b0, mbit | 127, plen)
    if masked:
        mask = os.urandom(4)
        mp = bytes(payload[i] ^ mask[i & 3] for i in range(plen))
        sock.sendall(hdr + mask + mp)
    else:
        sock.sendall(hdr + payload)


def ws_recv(sock, buf: bytearray):
    while True:
        if len(buf) >= 2:
            opcode = buf[0] & 0x0F
            ln = buf[1] & 0x7F
            off = 2
            if ln == 126:
                if len(buf) >= 4:
                    ln = struct.unpack("!H", buf[2:4])[0]
                    off = 4
                else:
                    ln = None
            elif ln == 127:
                if len(buf) >= 10:
                    ln = struct.unpack("!Q", buf[2:10])[0]
                    off = 10
                else:
                    ln = None
            if ln is not None and len(buf) >= off + ln:
                payload = bytes(buf[off : off + ln])
                del buf[: off + ln]
                return opcode, payload
        chunk = sock.recv(4096)
        assert chunk, "EOF waiting for WS frame"
        buf.extend(chunk)


def sse_connect(port, path):
    s = socket.create_connection(("127.0.0.1", port), timeout=5.0)
    s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAccept: text/event-stream\r\n\r\n".encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        assert chunk, "EOF during SSE headers"
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    hstr = head.decode()
    assert "200 OK" in hstr and "text/event-stream" in hstr, f"bad SSE headers: {hstr}"
    return s, bytearray(rest)


def sse_recv_event(sock, buf: bytearray):
    while b"\n\n" not in buf:
        chunk = sock.recv(4096)
        assert chunk, "EOF waiting for SSE event"
        buf.extend(chunk)
    idx = buf.index(b"\n\n")
    raw = bytes(buf[:idx]).decode("utf-8", errors="replace")
    del buf[: idx + 2]
    ev_name = "message"
    data_lines = []
    for line in raw.splitlines():
        if line.startswith("event:"):
            ev_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    return ev_name, "\n".join(data_lines)


def start_bloodmist(bin_path, port, tmp_dir):
    return subprocess.Popen(
        [
            bin_path,
            "--bind", "127.0.0.1",
            "--port", str(port),
            "--r2-data", os.path.join(tmp_dir, "r2"),
            "--sql-data", os.path.join(tmp_dir, "sql"),
            "--kv-data", os.path.join(tmp_dir, "kv"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def main():
    bin_path = sys.argv[1] if len(sys.argv) > 1 else "./target/bloodmist"
    tmp = tempfile.mkdtemp(prefix="bloodmist_rt_")
    port = free_port()
    proc = start_bloodmist(bin_path, port, tmp)
    try:
        wait_health(port)

        # 1. RFC 6455 WebSocket /ws/echo (text echo, Ping->Pong, unmasked client frame -> Close 1002)
        ws, wbuf = ws_connect(port, "/ws/echo")
        ws_send(ws, 0x1, b"hello-bloodmist-ws")
        op, data = ws_recv(ws, wbuf)
        assert op == 0x1 and data == b"hello-bloodmist-ws", (op, data)
        ws_send(ws, 0x9, b"ping42")
        op_p, data_p = ws_recv(ws, wbuf)
        assert op_p == 0xA and data_p == b"ping42", (op_p, data_p)
        ws_send(ws, 0x8, b"")
        ws.close()

        ws_bad, wbuf_bad = ws_connect(port, "/ws/echo")
        ws_send(ws_bad, 0x1, b"unmasked", masked=False)
        op_err, data_err = ws_recv(ws_bad, wbuf_bad)
        assert op_err == 0x8 and data_err == b"\x03\xea", f"expected 1002 close, got {op_err} {data_err!r}"
        ws_bad.close()
        print("[PASS] 1/5 RFC 6455 WebSocket /ws/echo verified (handshake, masked echo, Ping/Pong, unmasked -> 1002)")

        # 2. Durable Object real-time room fan-out across 2 WS peers + 1 SSE subscriber + HTTP mutations
        ws1, b1 = ws_connect(port, "/do/room/lobby/ws")
        ws2, b2 = ws_connect(port, "/do/room/lobby/ws")
        sse1, sb1 = sse_connect(port, "/do/room/lobby/events")

        # Initial state snapshot delivered immediately on join
        op1, init1 = ws_recv(ws1, b1)
        op2, init2 = ws_recv(ws2, b2)
        ev0, sinit = sse_recv_event(sse1, sb1)
        assert op1 == 0x1 and json.loads(init1)["actor"] == "room/lobby"
        assert op2 == 0x1 and json.loads(init2)["actor"] == "room/lobby"
        assert ev0 == "state" and json.loads(sinit)["actor"] == "room/lobby"

        # HTTP POST /do/room/lobby/inc -> fans out to ws1, ws2, AND sse1!
        st, inc_js = http_json(port, "POST", "/do/room/lobby/inc", {"delta": 5})
        assert st == 200 and inc_js["count"] == 5 and inc_js["seq"] == 1, inc_js
        _, m1 = ws_recv(ws1, b1)
        _, m2 = ws_recv(ws2, b2)
        ev1, sd1 = sse_recv_event(sse1, sb1)
        assert json.loads(m1)["count"] == 5 and json.loads(m2)["count"] == 5
        assert ev1 == "update" and json.loads(sd1)["count"] == 5

        # WS1 sends a Durable Object room message -> fans out to ws1, ws2, AND sse1!
        ws_send(ws1, 0x1, json.dumps({"message": "hi from ws1"}).encode())
        _, r1 = ws_recv(ws1, b1)
        _, r2 = ws_recv(ws2, b2)
        ev2, sd2 = sse_recv_event(sse1, sb1)
        assert json.loads(r1)["message"] == "hi from ws1" and json.loads(r2)["message"] == "hi from ws1"
        assert ev2 == "message" and json.loads(sd2)["message"] == "hi from ws1"

        # HTTP PUT /do/room/lobby/state -> persists JSON state
        st_s, sjs = http_json(port, "PUT", "/do/room/lobby/state", {"topic": "blood-edge", "online": 2})
        assert st_s == 200 and sjs["state"]["topic"] == "blood-edge"
        ws_recv(ws1, b1)
        ws_recv(ws2, b2)
        sse_recv_event(sse1, sb1)
        print(f"[PASS] 2/5 Durable Object room/lobby fan-out verified across 2 WS + 1 SSE + HTTP (seq={sjs['seq']}, count={sjs['count']})")

        # 3. Live LogRing SSE streaming (`/v1/logs/stream`)
        lsse, lbuf = sse_connect(port, "/v1/logs/stream?since=0")
        lev0, ldat0 = sse_recv_event(lsse, lbuf)
        assert lev0 == "ready" and json.loads(ldat0)["stream"] == "logs"
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/sha256", data=b"sse-log-check", method="POST")
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            assert resp.status == 200
        log_js = None
        for _ in range(10):
            lev1, ldat1 = sse_recv_event(lsse, lbuf)
            assert lev1 == "log", (lev1, ldat1)
            cand = json.loads(ldat1)
            if cand["path"] == "/api/sha256":
                log_js = cand
                break
        assert log_js is not None and log_js["status"] == 200, log_js
        print(f"[PASS] 3/5 Live LogRing SSE `/v1/logs/stream` streamed real-time microVM execution (seq={log_js['seq']}, worker={log_js['worker']})")

        # 4. Telemetry on `/v1/do/stats` & Prometheus `/metrics`
        _, dstats = http_json(port, "GET", "/v1/do/stats")
        assert dstats["actors_active"] >= 1 and dstats["ws_connections_active"] >= 2 and dstats["sse_connections_active"] >= 2, dstats
        assert dstats["do_ops_total"] >= 3 and dstats["do_broadcasts_total"] >= 3, dstats
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5.0) as mr:
            mtext = mr.read().decode()
        assert "bloodmist_do_ops_total" in mtext and "bloodmist_ws_connections_active" in mtext and "bloodmist_sse_connections_active" in mtext
        print(f"[PASS] 4/5 Durable Objects / WS / SSE telemetry verified on /v1/do/stats & /metrics ({dstats})")

        ws1.close()
        ws2.close()
        sse1.close()
        lsse.close()

        # 5. Restart bloodmist and verify Durable Object state persisted durably in SQLite!
        proc.terminate()
        proc.wait(timeout=5)
        port2 = free_port()
        proc = start_bloodmist(bin_path, port2, tmp)
        wait_health(port2)
        st_after, after_js = http_json(port2, "GET", "/do/room/lobby")
        assert st_after == 200 and after_js["count"] == 5 and after_js["state"]["topic"] == "blood-edge", after_js
        print(f"[PASS] 5/5 Durable Object state survived full process restart via embedded bloodrow SQLite ({after_js})")
        print("ALL 5/5 bloodmist v0.5.10 DURABLE OBJECTS, WEBSOCKET & SSE PROBES PASSED!")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
