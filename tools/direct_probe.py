#!/usr/bin/env python3
"""End-to-end verification & keep-alive latency benchmark for the Direct Blood-to-Blood
single-binary `target/bloodmist` host (668 KB):
  bloodbal/pkg/h1 -> petard DirectRuntime (HVF/KVM) -> bloodkey/pkg/store
  ZERO Unix sockets. ZERO TCP loopback hops. ZERO HTTP re-parsing. ZERO RESP2 framing.
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BLOODMIST_BIN = os.path.join(ROOT, "target", "bloodmist")
WORKERS_TOML = os.path.join(ROOT, "config", "workers.toml")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def req(conn, method, path, body=b"", headers=None):
    hdrs = {"User-Agent": "bloodmist-direct-probe/0.2"}
    if headers:
        hdrs.update(headers)
    conn.request(method, path, body=body, headers=hdrs)
    r = conn.getresponse()
    data = r.read()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, data


def main():
    if not (os.path.isfile(BLOODMIST_BIN) and os.access(BLOODMIST_BIN, os.X_OK)):
        print(f"ERROR: missing {BLOODMIST_BIN}", file=sys.stderr)
        sys.exit(2)

    port = free_port()
    r2_tmp = tempfile.mkdtemp(prefix="bloodmist_r2_")
    sql_tmp = tempfile.mkdtemp(prefix="bloodmist_sql_")
    proc = subprocess.Popen(
        [BLOODMIST_BIN, "--config", WORKERS_TOML, "--bind", "127.0.0.1", "--port", str(port), "--r2-data", r2_tmp, "--sql-data", sql_tmp],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )

    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    try:
        health = None
        for _ in range(60):
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
                st, _, b = req(c, "GET", "/health")
                c.close()
                if st == 200:
                    health = json.loads(b.decode())
                    break
            except Exception:
                time.sleep(0.05)

        check(
            "direct:health_embedded_bloodkey",
            health is not None and health.get("ok") is True and health.get("mode") == "direct" and health.get("kv_backend") == "bloodkey-embedded" and health.get("apps") == 5,
            f"health={health}",
        )

        # Reuse ONE single HTTP/1.1 Keep-Alive connection across ALL endpoints!
        ka = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        try:
            st, h, b = req(ka, "GET", "/")
            html = b.decode("utf-8", errors="replace")
            m = re.search(r'(/assets/console_island[.-][a-f0-9]+\.wasm)', html)
            dyn_origin = f"http://127.0.0.1:{port}"
            check(
                "direct:blood_web_home_ssr_and_dynamic_origin",
                st == 200
                and h.get("x-bloodmist-mode") == "direct"
                and h.get("x-bloodmist-edge") == "blood-web-wasm"
                and "Aerosolized edge compute" in html
                and f"{dyn_origin}/api/counter" in html
                and "127.0.0.1:8080" not in html
                and m is not None,
                f"status={st} inferred_origin={dyn_origin} island={m.group(1) if m else None}",
            )

            st_w, h_w, b_w = req(ka, "GET", m.group(1) if m else "/missing")
            check(
                "direct:wasm_island_asset",
                st_w == 200 and h_w.get("content-type") == "application/wasm" and b_w[:4] == b"\x00asm",
                f"bytes={len(b_w)} cc={h_w.get('cache-control')}",
            )

            st_a, _, b_a = req(ka, "GET", "/about/")
            check(
                "direct:about_tier0_zero_js",
                st_a == 200 and "<script" not in b_a.decode("utf-8", errors="replace"),
                f"bytes={len(b_a)}",
            )

            st_d, h_d, _ = req(ka, "GET", "/docs")
            check("direct:blood_web_302_redirect", st_d == 302 and h_d.get("location") == "/about/", f"status={st_d}")

            st_p, _, b_p = req(ka, "GET", "/edge/ping?via=direct")
            jp = json.loads(b_p)
            check("direct:blood_web_json_reply", st_p == 200 and jp.get("query") == "via=direct", f"json={jp}")

            st_c1, _, b_c1 = req(ka, "POST", "/api/counter")
            st_c2, _, b_c2 = req(ka, "POST", "/api/counter")
            jc1, jc2 = json.loads(b_c1), json.loads(b_c2)
            check(
                "direct:blood_wasm_counter_in_process_bloodkey",
                st_c1 == 200 and st_c2 == 200 and jc1.get("count") == 1 and jc2.get("count") == 2,
                f"counts=[{jc1.get('count')},{jc2.get('count')}]",
            )

            st_s1, _, b_s1 = req(ka, "POST", "/go", body=b"direct=https://github.com/mcroydon/bloodmist")
            st_s2, h_s2, _ = req(ka, "GET", "/go/direct")
            check(
                "direct:url_shortener_201_302",
                st_s1 == 201 and st_s2 == 302 and h_s2.get("location") == "https://github.com/mcroydon/bloodmist",
                f"create={st_s1} redirect={st_s2}->{h_s2.get('location')}",
            )

            st_l, _, b_l = req(ka, "POST", "/api/lua?mode=direct", body=b"zero-sockets")
            jl = json.loads(b_l)
            check(
                "direct:lua_isolated_in_process_bloodkey",
                st_l == 200 and jl.get("echo") == "zero-sockets" and jl.get("kv_isolation") == "isolated",
                f"json={jl}",
            )

            st_h, _, b_h = req(ka, "POST", "/api/sha256", body=b"direct-blood-to-blood")
            check(
                "direct:native_sha256",
                st_h == 200 and b_h.decode().strip() == hashlib.sha256(b"direct-blood-to-blood").hexdigest(),
                f"sha256={b_h.decode().strip()[:16]}...",
            )

            st_kv, _, b_kv = req(ka, "GET", "/v1/kv/stats")
            jkv = json.loads(b_kv)
            check(
                "direct:embedded_bloodkey_store_stats",
                st_kv == 200 and jkv.get("backend") == "bloodkey-embedded" and jkv.get("dbsize", 0) >= 3 and jkv.get("keyspace_hits", 0) >= 2,
                f"stats={jkv}",
            )

            # Embedded zero-socket `b4` R2 object store CRUD & telemetry
            st_mb, _, _ = req(ka, "PUT", "/r2/assets")
            r2_payload = b"zero-socket-b4-r2-in-bloodmist"
            st_put, h_put, b_put = req(ka, "PUT", "/r2/assets/logo.txt", body=r2_payload)
            st_get, h_get, b_get = req(ka, "GET", "/r2/assets/logo.txt")
            st_hd, h_hd, _ = req(ka, "HEAD", "/r2/assets/logo.txt")
            st_ls, _, b_ls = req(ka, "GET", "/r2/assets")
            st_r2s, _, b_r2s = req(ka, "GET", "/v1/r2/stats")
            jr2 = json.loads(b_r2s)
            check(
                "direct:embedded_b4_r2_zero_socket_crud",
                st_mb == 200 and st_put == 200 and st_get == 200 and b_get == r2_payload
                and st_hd == 200 and int(h_hd.get("content-length", "0")) == len(r2_payload)
                and h_get.get("x-bloodmist-mode") == "direct"
                and st_ls == 200 and "logo.txt" in b_ls.decode()
                and st_r2s == 200 and jr2.get("backend") == "b4-embedded" and jr2.get("objects") == 1,
                f"stats={jr2} etag={h_put.get('etag')}",
            )

            # Embedded zero-socket `bloodrow` pure-Blood SQLite 3 CRUD, export & C sqlite3 interop
            st_sdb, _, _ = req(ka, "POST", "/sql/databases", body=b'{"name":"edgeapp"}')
            st_sm, _, b_sm = req(ka, "POST", "/sql/databases/edgeapp/migrate", body=json.dumps({
                "name": "001_notes",
                "sql": "CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)",
            }).encode())
            st_si, _, _ = req(ka, "POST", "/sql/databases/edgeapp/query", body=json.dumps({
                "sql": "INSERT INTO notes (body) VALUES (?)",
                "params": ["zero-socket-bloodrow"],
            }).encode())
            st_sq, _, b_sq = req(ka, "POST", "/sql/databases/edgeapp/query", body=b'{"sql":"SELECT id, body FROM notes"}')
            jsq = json.loads(b_sq)
            st_se, _, b_se = req(ka, "GET", "/sql/databases/edgeapp/export")
            st_ss, _, b_ss = req(ka, "GET", "/v1/sql/stats")
            jss = json.loads(b_ss)
            c_rows = []
            if st_se == 200 and b_se[:16] == b"SQLite format 3\x00":
                exp_p = os.path.join(sql_tmp, "exported.sqlite")
                with open(exp_p, "wb") as f:
                    f.write(b_se)
                c_con = sqlite3.connect(exp_p)
                try:
                    c_rows = c_con.execute("SELECT id, body FROM notes").fetchall()
                finally:
                    c_con.close()
            check(
                "direct:embedded_bloodrow_sql_zero_socket_and_sqlite3",
                st_sdb == 201 and st_sm == 200 and json.loads(b_sm).get("applied") is True
                and st_si == 200 and st_sq == 200 and jsq.get("rows") == [{"id": 1, "body": "zero-socket-bloodrow"}]
                and c_rows == [(1, "zero-socket-bloodrow")]
                and st_ss == 200 and jss.get("backend") == "bloodrow-embedded" and jss.get("databases") == 1,
                f"stats={jss} c_sqlite3_rows={c_rows}",
            )

            # Direct in-VM Lua -> b4 R2 & bloodrow SQL host hypercalls (zero sockets!)
            st_vmst, _, b_vmst = req(ka, "POST", "/api/lua?storage=1", body=b"vm-r2-sql-direct")
            jvmst = json.loads(b_vmst)
            check(
                "direct:worker_in_vm_r2_and_sql_bindings",
                st_vmst == 200 and jvmst.get("r2_echo") == "vm-r2-sql-direct" and jvmst.get("sql_ok") is True,
                f"json={jvmst}",
            )

            # Prometheus /metrics endpoint
            st_pm, h_pm, b_pm = req(ka, "GET", "/metrics")
            prom_txt = b_pm.decode("utf-8", errors="replace")
            check(
                "direct:prometheus_metrics_exposition",
                st_pm == 200
                and "bloodmist_vm_runs_total" in prom_txt
                and "bloodmist_r2_objects" in prom_txt
                and "bloodmist_sql_queries_total" in prom_txt
                and "bloodmist_tls_enabled" in prom_txt,
                f"bytes={len(b_pm)} ct={h_pm.get('content-type')}",
            )

            # Adversarial security regression checks
            # 1. JSON injection via /edge/ping query string
            st_j1, _, b_j1 = req(ka, "GET", '/edge/ping?a="},"pwned":true,"x":"')
            jj1 = json.loads(b_j1)
            check(
                "sec:edge_ping_json_injection_blocked",
                st_j1 == 200 and "pwned" not in jj1 and jj1.get("ok") is True,
                f"keys={sorted(jj1.keys())}",
            )

            # 2. JSON injection via Lua worker body & query
            st_j2, _, b_j2 = req(ka, "POST", '/api/lua?q=a"b', body=b'hi"},"pwned":true,"z":"')
            jj2 = json.loads(b_j2)
            check(
                "sec:lua_json_injection_blocked",
                st_j2 == 200 and "pwned" not in jj2 and jj2.get("kv_isolation") == "isolated",
                f"echo={jj2.get('echo')!r}",
            )

            # 3. Invalid slug injection on /go/<slug>
            st_j3, _, b_j3 = req(ka, "GET", '/go/bad"slug')
            check(
                "sec:shortener_invalid_slug_rejected",
                st_j3 == 400 and json.loads(b_j3).get("error") == "invalid_slug",
                f"status={st_j3}",
            )

            # 4. Static path traversal blocked
            st_t1, _, _ = req(ka, "GET", "/../workspace.blood")
            st_t2, _, _ = req(ka, "GET", "/%2e%2e/workspace.blood")
            check(
                "sec:static_path_traversal_blocked",
                st_t1 in (400, 404) and st_t2 in (400, 404),
                f"statuses=[{st_t1},{st_t2}]",
            )

            # 5. CVE-hardened bloodbal/h1 smuggling rejection check (CL + TE conflict -> 400!)
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw_s:
                raw_s.sendall(
                    b"POST /api/sha256 HTTP/1.1\r\n"
                    b"Host: localhost\r\n"
                    b"Content-Length: 4\r\n"
                    b"Transfer-Encoding: chunked\r\n\r\n"
                    b"0\r\n\r\n"
                )
                raw_resp = raw_s.recv(1024)
            check(
                "sec:bloodbal_h1_rejects_cl_te_smuggling",
                b"400 Bad Request" in raw_resp,
                f"resp={raw_resp.splitlines()[0] if raw_resp else b''}",
            )

            # 6. Hostile Host header rejected by bloodbal/h1 (RFC 9112)
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw_s2:
                raw_s2.sendall(
                    b"GET / HTTP/1.1\r\n"
                    b"Host: evil.com;rm -rf /\r\n\r\n"
                )
                raw_resp2 = raw_s2.recv(1024)
            check(
                "sec:hostile_host_header_rejected",
                b"400 Bad Request" in raw_resp2,
                f"resp={raw_resp2.splitlines()[0] if raw_resp2 else b''}",
            )

            # Microbenchmark 1: 200 warm Keep-Alive Native SHA-256 microVM calls (ZERO sockets between layers!)
            # Warm once so hot VM is sha256.bin
            req(ka, "POST", "/api/sha256", body=b"warm")
            t0 = time.monotonic()
            for _ in range(200):
                st_b, _, _ = req(ka, "POST", "/api/sha256", body=b"bench")
                assert st_b == 200
            sha_ms = (time.monotonic() - t0) * 1000.0
            sha_rps = 200.0 / (sha_ms / 1000.0)
            check(
                "bench:200_keepalive_native_microvm",
                True,
                f"200 runs in {sha_ms:.1f}ms ({sha_ms/200.0*1000.0:.0f} us/req, {sha_rps:,.0f} req/s)",
            )

            # Microbenchmark 2: 200 warm Keep-Alive Blood-to-Wasm + Embedded bloodkey KV calls!
            req(ka, "POST", "/api/counter")
            t1 = time.monotonic()
            for _ in range(200):
                st_b, _, _ = req(ka, "POST", "/api/counter")
                assert st_b == 200
            wasm_ms = (time.monotonic() - t1) * 1000.0
            wasm_rps = 200.0 / (wasm_ms / 1000.0)
            check(
                "bench:200_keepalive_blood_wasm_plus_bloodkey",
                True,
                f"200 runs in {wasm_ms:.1f}ms ({wasm_ms/200.0*1000.0:.0f} us/req, {wasm_rps:,.0f} req/s)",
            )
        finally:
            ka.close()
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            proc.kill()
        shutil.rmtree(r2_tmp, ignore_errors=True)
        shutil.rmtree(sql_tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSummary: {passed}/{total} Direct Blood-to-Blood probes passed")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
