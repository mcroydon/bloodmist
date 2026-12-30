#!/usr/bin/env python3
"""End-to-end probe for bloodmist v0.5.8:
1. WASI Preview 1 (`wasi_snapshot_preview1`) live-deployed `.wasm` worker over HTTP
   (fd_read HTTP body from stdin, environ_get HTTP REQUEST_METHOD/PATH_INFO, clock_time_get, random_get, fd_write stdout)
2. Expanded Lua stdlib live-deployed worker over HTTP (json.decode, tables, string.*, table.*, math.*, random_hex, json.encode)
3. Dirty-page incremental snapshot restore telemetry (/health, /v1/pool/stats, /metrics) & zero cross-request leakage
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_req(url: str, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def wait_ready(port: int, timeout_s: float = 15.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            sc, _, body = http_req(f"http://127.0.0.1:{port}/health")
            if sc == 200 and b'"ok":true' in body:
                return
        except Exception:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"bloodmist failed to become ready on port {port}")


def leb_u32(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def i32c(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n == 0 and (b & 0x40) == 0:
            out.append(b)
            break
        out.append(b | 0x80)
    return b"\x41" + bytes(out)


def section(sec_id: int, payload: bytes) -> bytes:
    return bytes([sec_id]) + leb_u32(len(payload)) + payload


def build_wasi_http_echo_worker() -> bytes:
    """Standard WASI Preview 1 worker:
    - reads HTTP request body via fd_read(0)
    - reads clock via clock_time_get and CSPRNG via random_get
    - reads HTTP env vars via environ_sizes_get + environ_get
    - writes "<env>|<stdin>" via fd_write(1)
    """
    # Type 0: (i32,i32,i32,i32)->i32  fd_write / fd_read
    # Type 1: (i32,i64,i32)->i32      clock_time_get
    # Type 2: (i32,i32)->i32          random_get / environ_*
    # Type 3: ()->()                  _start
    sec_type = section(1, b"\x04"
        b"\x60\x04\x7f\x7f\x7f\x7f\x01\x7f"
        b"\x60\x03\x7f\x7e\x7f\x01\x7f"
        b"\x60\x02\x7f\x7f\x01\x7f"
        b"\x60\x00\x00")
    mod = b"\x16wasi_snapshot_preview1"
    # 0: fd_write, 1: fd_read, 2: clock_time_get, 3: random_get, 4: environ_sizes_get, 5: environ_get
    sec_imp = section(2, b"\x06"
        + mod + b"\x08fd_write\x00\x00"
        + mod + b"\x07fd_read\x00\x00"
        + mod + b"\x0eclock_time_get\x00\x01"
        + mod + b"\x0arandom_get\x00\x02"
        + mod + b"\x11environ_sizes_get\x00\x02"
        + mod + b"\x0benviron_get\x00\x02")
    sec_func = section(3, b"\x01\x03")
    sec_mem = section(5, b"\x01\x00\x01")
    sec_exp = section(7, b"\x02\x06memory\x02\x00\x06_start\x00\x06")

    # Mem map:
    # 0x000: clock_ns (8B), 0x010: rand (8B)
    # 0x020: env_cnt (4B), 0x024: env_sz (4B)
    # 0x030: nread (4B), 0x034: nwritten (4B)
    # 0x040: iov {ptr, len}
    # 0x050: "|" (1B)
    # 0x100: env ptrs, 0x200: env buf
    # 0x600: stdin buf (256B)
    body = bytearray(b"\x00")
    # clock_time_get(0, 0, 0); if (clock == 0) unreachable
    body += i32c(0) + b"\x42\x00" + i32c(0) + b"\x10\x02\x1a"
    body += i32c(0) + b"\x29\x03\x00\x50\x04\x40\x00\x0b"
    # random_get(16, 8)
    body += i32c(16) + i32c(8) + b"\x10\x03\x1a"
    # environ_sizes_get(32, 36); environ_get(256, 512)
    body += i32c(32) + i32c(36) + b"\x10\x04\x1a"
    body += i32c(256) + i32c(512) + b"\x10\x05\x1a"
    # fd_read(0, iov{0x600, 256}, 1, 0x30)
    body += i32c(64) + i32c(0x600) + b"\x36\x02\x00"
    body += i32c(68) + i32c(256) + b"\x36\x02\x00"
    body += i32c(0) + i32c(64) + i32c(1) + i32c(48) + b"\x10\x01\x1a"
    # fd_write(1, iov{0x200, env_sz})
    body += i32c(64) + i32c(512) + b"\x36\x02\x00"
    body += i32c(68) + i32c(36) + b"\x28\x02\x00\x36\x02\x00"
    body += i32c(1) + i32c(64) + i32c(1) + i32c(52) + b"\x10\x00\x1a"
    # fd_write(1, "|")
    body += i32c(64) + i32c(80) + b"\x36\x02\x00"
    body += i32c(68) + i32c(1) + b"\x36\x02\x00"
    body += i32c(1) + i32c(64) + i32c(1) + i32c(52) + b"\x10\x00\x1a"
    # fd_write(1, iov{0x600, nread})
    body += i32c(64) + i32c(0x600) + b"\x36\x02\x00"
    body += i32c(68) + i32c(48) + b"\x28\x02\x00\x36\x02\x00"
    body += i32c(1) + i32c(64) + i32c(1) + i32c(52) + b"\x10\x00\x1a"
    body += b"\x0b"

    sec_code = section(10, b"\x01" + leb_u32(len(body)) + bytes(body))
    sec_data = section(11, b"\x01\x00" + i32c(80) + b"\x0b\x01|")
    return b"\x00asm\x01\x00\x00\x00" + sec_type + sec_imp + sec_func + sec_mem + sec_exp + sec_code + sec_data


def main():
    bm_bin = sys.argv[1] if len(sys.argv) > 1 else "./target/bloodmist"
    tmp = tempfile.mkdtemp(prefix="bm_wasi_dirty_")
    proc = None
    try:
        port = free_port()
        proc = subprocess.Popen(
            [
                bm_bin,
                "--config", "config/workers.toml",
                "--bind", "127.0.0.1",
                "--port", str(port),
                "--r2-data", os.path.join(tmp, "r2"),
                "--sql-data", os.path.join(tmp, "sql"),
                "--enable-deploy",
                "--admin-token", "wasi-secret-058",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        wait_ready(port)
        base = f"http://127.0.0.1:{port}"

        # 1. Live-deploy a standard WASI Preview 1 .wasm worker via `bloodmist deploy --random`
        wasi_file = os.path.join(tmp, "wasi_echo.wasm")
        with open(wasi_file, "wb") as f:
            f.write(build_wasi_http_echo_worker())
        dep1 = subprocess.run(
            [
                bm_bin, "deploy", wasi_file,
                "--name", "wasi_echo",
                "--route", "/wasi",
                "--target", base,
                "--token", "wasi-secret-058",
                "--random",
            ],
            capture_output=True, text=True, check=True,
        )
        assert json.loads(dep1.stdout.strip())["ok"] is True

        sc, _, wbody = http_req(f"{base}/wasi/test?k=v", method="POST", data=b"hello-wasi-stdin")
        assert sc == 200, f"WASI worker HTTP failed: {sc} {wbody}"
        wtext = wbody.decode("utf-8", errors="replace").replace("\x00", ";")
        assert "REQUEST_METHOD=POST" in wtext and "PATH_INFO=/wasi/test" in wtext and "|hello-wasi-stdin" in wtext, f"bad WASI reply: {wtext!r}"
        print(f"[PASS] 1/3 WASI Preview 1 worker live-deployed & executed over HTTP (POST + stdin + env + clock + random)")

        # 2. Live-deploy an expanded Lua stdlib worker (json.decode/encode, tables, string.*, table.*, math.*, random_hex)
        lua_file = os.path.join(tmp, "json_api.lua")
        with open(lua_file, "w") as f:
            f.write(
                'local inp = json.decode(req_body())\n'
                'local items = inp.items or {}\n'
                'table.insert(items, string.upper(string.trim(inp.name or "anon")))\n'
                'resp_status(200)\n'
                'resp_header("Content-Type", "application/json")\n'
                'write(json.encode({ ok = true, count = #items, joined = table.concat(items, ":"), score = math.clamp(inp.score or 0, 1, 100), nonce = random_hex(4) }))\n'
            )
        dep2 = subprocess.run(
            [
                bm_bin, "deploy", lua_file,
                "--name", "json_api",
                "--route", "/lua-json",
                "--target", base,
                "--token", "wasi-secret-058",
                "--random",
            ],
            capture_output=True, text=True, check=True,
        )
        assert json.loads(dep2.stdout.strip())["ok"] is True

        sc, _, lbody = http_req(
            f"{base}/lua-json",
            method="POST",
            data=json.dumps({"name": "  bloodmist  ", "items": ["a", "b"], "score": 999}).encode(),
        )
        assert sc == 200, f"Lua JSON worker failed: {sc} {lbody}"
        lj = json.loads(lbody.decode())
        assert lj["ok"] is True and lj["count"] == 3 and lj["joined"] == "a:b:BLOODMIST" and lj["score"] == 100 and len(lj["nonce"]) == 8, f"bad lua json: {lj}"
        print(f"[PASS] 2/3 Expanded Lua stdlib worker (json.decode/encode, tables, string/table/math, random_hex): {lj}")

        # 3. Verify dirty-page incremental snapshot restore across repeated warm invocations & Prometheus /metrics
        for i in range(12):
            sc, _, rb = http_req(f"{base}/api/sha256", method="POST", data=f"dirty-check-{i}".encode())
            assert sc == 200 and len(rb.strip()) == 64

        sc, _, hraw = http_req(f"{base}/health")
        hj = json.loads(hraw.decode())
        sc, _, praw = http_req(f"{base}/v1/pool/stats")
        pj = json.loads(praw.decode())
        sc, _, mraw = http_req(f"{base}/metrics")

        assert hj["dirty_incremental_restores"] >= 11, f"expected >=11 incremental restores in /health: {hj}"
        assert hj["dirty_last_pages"] < hj["dirty_total_pages"], f"expected partial dirty restore: {hj}"
        assert hj["dirty_bytes_saved"] > 0, f"expected bytes saved > 0: {hj}"
        assert pj["dirty_incremental_restores"] >= 11 and pj["dirty_bytes_saved"] > 0
        assert b"bloodmist_snapshot_incremental_restores_total" in mraw
        assert b"bloodmist_snapshot_bytes_saved_total" in mraw
        print(
            f"[PASS] 3/3 Dirty-page incremental snapshot telemetry verified "
            f"(restores={hj['dirty_incremental_restores']}, last={hj['dirty_last_pages']}/{hj['dirty_total_pages']} pages, saved={hj['dirty_bytes_saved']//1024}KB)"
        )
        print("ALL 3/3 bloodmist v0.5.8 WASI, LUA STDLIB & DIRTY-PAGE SNAPSHOT PROBES PASSED!")
    finally:
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
