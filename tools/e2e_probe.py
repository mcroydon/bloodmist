#!/usr/bin/env python3
"""End-to-end verification suite for the Bloodmist Pure-Blood Cloudflare Workers Stack:
   bloodbal (HTTP/1.1 reverse proxy)
     -> Unix domain socket
     -> petard daemon (--workers 4 HVF/KVM microVM pool)
         ├── /            : blood-web zero-import Cloudflare Worker + SSR/WASM static site
         ├── /api/counter : Blood-to-Wasm JSON API + bloodkey KV
         ├── /go/*        : Blood-to-Wasm URL shortener (201 Created -> 302 Found) + bloodkey KV
         ├── /api/lua     : Lua JSON microservice + isolated bloodkey KV namespace
         └── /api/sha256  : Bare-metal native C microVM
     -> bloodkey (Valkey/Redis-compatible KV)
"""

import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BLOODKEY_BIN = os.environ.get("BLOODKEY_BIN", os.path.abspath(os.path.join(ROOT, "..", "bloodkey", "target", "bloodkey")))
PETARD_BIN = os.environ.get("PETARD_BIN", os.path.abspath(os.path.join(ROOT, "..", "petard", "target", "petard")))
BLOODBAL_BIN = os.environ.get("BLOODBAL_BIN", os.path.abspath(os.path.join(ROOT, "..", "bloodbal", "target", "bloodbal")))
WORKERS_TOML = os.path.join(ROOT, "config", "workers.toml")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_req(port, method, path, body=b"", headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs = {"User-Agent": "bloodmist-e2e/0.1"}
    if headers:
        hdrs.update(headers)
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


def resp_cmd(port, *args):
    payload = f"*{len(args)}\r\n".encode()
    for a in args:
        ab = a.encode() if isinstance(a, str) else a
        payload += f"${len(ab)}\r\n".encode() + ab + b"\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=2.0) as s:
        s.sendall(payload)
        return s.recv(4096)


def kill_proc_group(proc):
    if proc is None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            proc.kill()


def main():
    for name, path in (("bloodkey", BLOODKEY_BIN), ("petard", PETARD_BIN), ("bloodbal", BLOODBAL_BIN)):
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            print(f"ERROR: missing {name} binary at {path}", file=sys.stderr)
            sys.exit(2)

    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    with tempfile.TemporaryDirectory() as td:
        sock_path = os.path.join(td, "bloodmist.sock")
        bk_port = free_port()
        bal_port = free_port()
        bal_cfg = os.path.join(td, "bloodbal.toml")
        with open(bal_cfg, "w") as f:
            f.write(
                f'listen = "127.0.0.1:{bal_port}"\n'
                f'pseudonym = "bloodmist"\n\n'
                f'[[pools]]\n'
                f'name = "petard_edge"\n'
                f'balance = "round_robin"\n'
                f'backends = ["unix:{sock_path}"]\n'
                f'health_check_path = "/health"\n'
                f'health_check_interval_ms = 2000\n\n'
                f'[[routes]]\n'
                f'path_prefix = "/"\n'
                f'pool = "petard_edge"\n'
            )

        bk_proc = subprocess.Popen(
            [BLOODKEY_BIN, "--port", str(bk_port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        pet_proc = None
        bal_proc = None
        try:
            for _ in range(40):
                try:
                    if b"PONG" in resp_cmd(bk_port, "PING"):
                        break
                except Exception:
                    time.sleep(0.05)

            pet_proc = subprocess.Popen(
                [
                    PETARD_BIN, "daemon",
                    "--config", WORKERS_TOML,
                    "--unix", sock_path,
                    "--workers", "4",
                    "--kv-backend", f"bloodkey://127.0.0.1:{bk_port}",
                ],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            for _ in range(80):
                if os.path.exists(sock_path):
                    break
                time.sleep(0.05)

            bal_proc = subprocess.Popen(
                [BLOODBAL_BIN, "--config", bal_cfg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            health = None
            for _ in range(60):
                try:
                    st, _, raw = http_req(bal_port, "GET", "/health")
                    if st == 200:
                        health = json.loads(raw.decode())
                        break
                except Exception:
                    time.sleep(0.05)

            check(
                "stack:bloodbal_unix_petard_4w_bloodkey_health",
                health is not None and health.get("ok") is True and health.get("apps") == 6 and health.get("pool_workers") == 4 and health.get("kv_backend") == "bloodkey",
                f"health={health}",
            )

            # 1. GET / -> blood-web edge_router.wasm -> ASSET dist/index.html + CSP!
            st, hdrs, body = http_req(bal_port, "GET", "/")
            html = body.decode("utf-8", errors="replace")
            hl = {k.lower(): v for k, v in hdrs.items()}
            wasm_match = re.search(r'(/assets/console_island[.-][a-f0-9]+\.wasm)', html)
            check(
                "web:home_ssr_html_and_csp",
                st == 200
                and "text/html" in hl.get("content-type", "")
                and hl.get("x-bloodmist-edge") == "blood-web-wasm"
                and "wasm-unsafe-eval" in hl.get("content-security-policy", "")
                and "Aerosolized edge compute" in html
                and wasm_match is not None,
                f"status={st} ct={hl.get('content-type')} island={wasm_match.group(1) if wasm_match else None}",
            )

            # 2. Fetch hashed console_island.wasm asset -> application/wasm + immutable Cache-Control!
            island_path = wasm_match.group(1) if wasm_match else "/assets/missing.wasm"
            st_w, hdrs_w, body_w = http_req(bal_port, "GET", island_path)
            hl_w = {k.lower(): v for k, v in hdrs_w.items()}
            check(
                "web:wasm_island_asset_mime_and_cache",
                st_w == 200
                and hl_w.get("content-type") == "application/wasm"
                and "immutable" in hl_w.get("cache-control", "")
                and body_w[:4] == b"\x00asm",
                f"path={island_path} bytes={len(body_w)} cc={hl_w.get('cache-control')}",
            )

            # 3. GET /about/ -> Tier 0 static HTML with ZERO <script> tags!
            st_a, hdrs_a, body_a = http_req(bal_port, "GET", "/about/")
            html_a = body_a.decode("utf-8", errors="replace")
            check(
                "web:about_tier0_zero_js",
                st_a == 200 and "How Bloodmist Works" in html_a and "<script" not in html_a,
                f"status={st_a} bytes={len(body_a)} scripts=0",
            )

            # 4. GET /docs -> 302 redirect from blood-web WorkerAction.Redirect
            st_d, hdrs_d, _ = http_req(bal_port, "GET", "/docs")
            hl_d = {k.lower(): v for k, v in hdrs_d.items()}
            check(
                "web:blood_web_worker_302_redirect",
                st_d == 302 and hl_d.get("location") == "/about/",
                f"status={st_d} location={hl_d.get('location')}",
            )

            # 5. GET /edge/ping -> 200 JSON from blood-web WorkerAction.Reply
            st_p, hdrs_p, body_p = http_req(bal_port, "GET", "/edge/ping?check=ok")
            hl_p = {k.lower(): v for k, v in hdrs_p.items()}
            ping_j = json.loads(body_p.decode())
            check(
                "web:blood_web_worker_json_reply",
                st_p == 200 and "application/json" in hl_p.get("content-type", "") and ping_j.get("worker") == "edge_router" and ping_j.get("query") == "check=ok",
                f"json={ping_j}",
            )

            # 6. Custom 404.html served on missing route
            st_4, _, body_4 = http_req(bal_port, "GET", "/does-not-exist")
            check(
                "web:custom_404_page",
                st_4 == 404 and "Evaporated into the mist" in body_4.decode("utf-8", errors="replace"),
                f"status={st_4}",
            )

            # 7. Blood-to-Wasm JSON API Counter + live bloodkey persistence
            st_c1, hdrs_c1, b_c1 = http_req(bal_port, "POST", "/api/counter")
            st_c2, _, b_c2 = http_req(bal_port, "POST", "/api/counter")
            st_c3, _, b_c3 = http_req(bal_port, "GET", "/api/counter")
            j1, j2, j3 = json.loads(b_c1), json.loads(b_c2), json.loads(b_c3)
            raw_kv = resp_cmd(bk_port, "GET", "petard:api_counter:count")
            hl_c1 = {k.lower(): v for k, v in hdrs_c1.items()}
            check(
                "service:blood_wasm_counter_and_bloodkey",
                st_c1 == 200 and st_c2 == 200 and st_c3 == 200
                and "application/json" in hl_c1.get("content-type", "")
                and j1.get("count") == 1 and j2.get("count") == 2 and j3.get("count") == 2
                and raw_kv == b"$1\r\n2\r\n",
                f"counts=[{j1.get('count')},{j2.get('count')},{j3.get('count')}] bloodkey={raw_kv!r}",
            )

            # 8. Blood-to-Wasm URL Shortener (POST /go -> 201 Created, GET /go/blood -> 302 Found!)
            st_s1, _, b_s1 = http_req(bal_port, "POST", "/go", body=b"blood=https://blood-lang.org")
            j_s1 = json.loads(b_s1)
            st_s2, hdrs_s2, _ = http_req(bal_port, "GET", "/go/blood")
            hl_s2 = {k.lower(): v for k, v in hdrs_s2.items()}
            st_s3, _, _ = http_req(bal_port, "GET", "/go/missing-slug")
            check(
                "service:blood_wasm_url_shortener_201_302_404",
                st_s1 == 201 and j_s1.get("short_url") == "/go/blood"
                and st_s2 == 302 and hl_s2.get("location") == "https://blood-lang.org"
                and st_s3 == 404,
                f"create={st_s1} redirect={st_s2}->{hl_s2.get('location')} missing={st_s3}",
            )

            # 9. Lua JSON Microservice + bloodkey namespace isolation proof
            st_l, hdrs_l, b_l = http_req(bal_port, "POST", "/api/lua?env=e2e", body=b"aerosol")
            hl_l = {k.lower(): v for k, v in hdrs_l.items()}
            j_l = json.loads(b_l)
            check(
                "service:lua_json_and_kv_isolation",
                st_l == 200 and "application/json" in hl_l.get("content-type", "")
                and j_l.get("echo") == "aerosol" and j_l.get("query") == "env=e2e"
                and j_l.get("kv_isolation") == "isolated" and j_l.get("calls") == 1,
                f"json={j_l}",
            )

            # 10. Bare-metal native C SHA-256 microVM
            st_h, _, b_h = http_req(bal_port, "POST", "/api/sha256", body=b"bloodmist-edge-stack")
            exp_sha = hashlib.sha256(b"bloodmist-edge-stack").hexdigest()
            check(
                "service:native_sha256_microvm",
                st_h == 200 and b_h.decode().strip() == exp_sha,
                f"sha256={b_h.decode().strip()[:16]}...",
            )

            # 11. 48 concurrent mixed requests across bloodbal -> unix -> 4-worker petard pool -> bloodkey!
            def call_mixed(i):
                m = i % 5
                if m == 0:
                    st, _, b = http_req(bal_port, "GET", "/")
                    return st == 200 and b"Aerosolized edge compute" in b
                elif m == 1:
                    st, _, b = http_req(bal_port, "GET", "/edge/ping")
                    return st == 200 and json.loads(b).get("ok") is True
                elif m == 2:
                    st, _, b = http_req(bal_port, "POST", "/api/counter")
                    return st == 200 and json.loads(b).get("count", 0) >= 3
                elif m == 3:
                    st, h, _ = http_req(bal_port, "GET", "/go/blood")
                    return st == 302 and {k.lower(): v for k, v in h.items()}.get("location") == "https://blood-lang.org"
                else:
                    payload = f"mist-{i}".encode()
                    st, _, b = http_req(bal_port, "POST", "/api/sha256", body=payload)
                    return st == 200 and b.decode().strip() == hashlib.sha256(payload).hexdigest()

            t0 = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                ok_cnt = sum(1 for ok in ex.map(call_mixed, range(48)) if ok)
            elapsed_ms = (time.monotonic() - t0) * 1000.0

            def sample_wid(_):
                st, _, b = http_req(bal_port, "GET", "/health")
                return json.loads(b).get("worker_id") if st == 200 else None

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                workers_seen = {w for w in ex.map(sample_wid, range(24)) if w is not None}

            check(
                "stack:48_concurrent_mixed_web_and_services",
                ok_cnt == 48 and len(workers_seen) >= 2,
                f"{ok_cnt}/48 mixed requests (web + blood-web + wasm + shortener + native) in {elapsed_ms:.1f}ms, workers_seen={sorted(workers_seen)}",
            )

        finally:
            kill_proc_group(bal_proc)
            kill_proc_group(pet_proc)
            kill_proc_group(bk_proc)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSummary: {passed}/{total} Bloodmist end-to-end stack probes passed")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
