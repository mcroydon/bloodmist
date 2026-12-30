#!/usr/bin/env python3
"""Native pure-Blood TLS 1.3 end-to-end verification probe for `target/bloodmist`."""

import http.client
import json
import os
import shutil
import signal
import socket
import ssl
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


def generate_test_pki(tmpdir):
    """Generate ephemeral CA + localhost P-256 PKCS#8 cert/key (portable across OpenSSL 3/4 and macOS LibreSSL)."""
    ca_key = os.path.join(tmpdir, "ca.key")
    ca_crt = os.path.join(tmpdir, "ca.crt")
    srv_raw_key = os.path.join(tmpdir, "srv_raw.key")
    srv_key = os.path.join(tmpdir, "srv.key")
    srv_csr = os.path.join(tmpdir, "srv.csr")
    srv_crt = os.path.join(tmpdir, "srv.crt")
    ext_cfg = os.path.join(tmpdir, "ext.cnf")
    ca_cfg = os.path.join(tmpdir, "ca.cnf")

    with open(ca_cfg, "w") as f:
        f.write(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_ca\n"
            "prompt = no\n"
            "[dn]\n"
            "CN = bloodmist-test-ca\n"
            "[v3_ca]\n"
            "basicConstraints = critical, CA:TRUE\n"
            "keyUsage = critical, keyCertSign, cRLSign\n"
            "subjectKeyIdentifier = hash\n"
        )
    with open(ext_cfg, "w") as f:
        f.write(
            "basicConstraints = critical, CA:FALSE\n"
            "keyUsage = critical, digitalSignature\n"
            "extendedKeyUsage = serverAuth\n"
            "subjectKeyIdentifier = hash\n"
            "authorityKeyIdentifier = keyid,issuer\n"
            "subjectAltName = DNS:localhost,IP:127.0.0.1\n"
        )

    def run_ssl(args):
        res = subprocess.run(["openssl"] + args, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"openssl {' '.join(args)} failed: {res.stderr}")

    run_ssl(["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key])
    run_ssl(["req", "-new", "-x509", "-sha256", "-days", "2", "-key", ca_key, "-config", ca_cfg, "-out", ca_crt])
    run_ssl(["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", srv_raw_key])
    run_ssl(["pkcs8", "-topk8", "-nocrypt", "-in", srv_raw_key, "-out", srv_key])
    run_ssl(["req", "-new", "-sha256", "-key", srv_key, "-subj", "/CN=localhost", "-out", srv_csr])
    run_ssl(["x509", "-req", "-sha256", "-days", "2", "-in", srv_csr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial", "-extfile", ext_cfg, "-out", srv_crt])
    return ca_crt, srv_crt, srv_key


def req(conn, method, path, body=b"", headers=None):
    hdrs = {"User-Agent": "bloodmist-tls-probe/0.5"}
    if headers:
        hdrs.update(headers)
    conn.request(method, path, body=body, headers=hdrs)
    r = conn.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()


def main():
    if not (os.path.isfile(BLOODMIST_BIN) and os.access(BLOODMIST_BIN, os.X_OK)):
        print(f"ERROR: missing {BLOODMIST_BIN}", file=sys.stderr)
        sys.exit(2)

    tmp = tempfile.mkdtemp(prefix="bloodmist_tls_")
    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    proc = None
    plain_proc = None
    try:
        ca_crt, srv_crt, srv_key = generate_test_pki(tmp)
        r2_tmp = os.path.join(tmp, "r2")
        sql_tmp = os.path.join(tmp, "sql")
        port = free_port()

        # 0. Reject half-configured TLS CLI flags
        bad = subprocess.run(
            [BLOODMIST_BIN, "--config", WORKERS_TOML, "--tls-cert", srv_crt],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
        )
        check("tls:rejects_half_configured_flags", bad.returncode == 2, f"rc={bad.returncode}")

        proc = subprocess.Popen(
            [
                BLOODMIST_BIN,
                "--config", WORKERS_TOML,
                "--bind", "127.0.0.1",
                "--port", str(port),
                "--r2-data", r2_tmp,
                "--sql-data", sql_tmp,
                "--tls-cert", srv_crt,
                "--tls-key", srv_key,
                "--tls-handshake-timeout-ms", "600",
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )

        ctx = ssl.create_default_context(cafile=ca_crt)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3

        ready = False
        tls_ver = None
        for _ in range(80):
            try:
                c = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=2.0)
                st, _, b = req(c, "GET", "/health")
                tls_ver = c.sock.version() if c.sock else None
                c.close()
                if st == 200 and json.loads(b).get("ok") is True:
                    ready = True
                    break
            except Exception:
                time.sleep(0.05)

        check("tls:verified_ca_tls13_health", ready and tls_ver == "TLSv1.3", f"version={tls_ver}")
        if not ready:
            sys.exit(1)

        # Single Keep-Alive TLS 1.3 connection across SSR, Wasm+KV, R2, SQL, and TLS telemetry
        ka = http.client.HTTPSConnection("localhost", port, context=ctx, timeout=5.0)
        try:
            st_h, hdr_h, b_h = req(ka, "GET", "/")
            html = b_h.decode("utf-8", errors="replace")
            exp_origin = f"https://localhost:{port}"
            check(
                "tls:ssr_infers_https_origin",
                st_h == 200 and exp_origin in html and hdr_h.get("x-bloodmist-edge") == "blood-web-wasm",
                f"status={st_h} origin={exp_origin}",
            )

            st_p, _, b_p = req(ka, "GET", "/edge/ping?tls=1")
            jp = json.loads(b_p)
            check(
                "tls:edge_ping_https_origin",
                st_p == 200 and jp.get("origin") == exp_origin,
                f"origin={jp.get('origin')}",
            )

            st_c, _, b_c = req(ka, "POST", "/api/counter")
            check(
                "tls:wasm_counter_and_embedded_bloodkey",
                st_c == 200 and json.loads(b_c).get("count") == 1,
                f"body={b_c.decode().strip()}",
            )

            st_b, _, _ = req(ka, "PUT", "/r2/tlsbucket")
            st_po, _, _ = req(ka, "PUT", "/r2/tlsbucket/secret.txt", body=b"encrypted-r2-payload")
            st_go, _, b_go = req(ka, "GET", "/r2/tlsbucket/secret.txt")
            check(
                "tls:embedded_b4_r2_over_tls13",
                st_b == 200 and st_po == 200 and st_go == 200 and b_go == b"encrypted-r2-payload",
                f"bytes={len(b_go)}",
            )

            st_sd, _, _ = req(ka, "POST", "/sql/databases", body=b'{"name":"tlsdb"}')
            st_sq, _, b_sq = req(ka, "POST", "/sql/databases/tlsdb/query", body=b'{"sql":"SELECT 42 AS answer"}')
            check(
                "tls:embedded_bloodrow_sql_over_tls13",
                st_sd == 201 and st_sq == 200 and json.loads(b_sq).get("rows") == [{"answer": 42}],
                f"body={b_sq.decode().strip()}",
            )

            # Reject cleartext HTTP on TLS listener
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw:
                raw.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
                resp = raw.recv(1024)
            check(
                "tls:rejects_cleartext_http",
                b"200 OK" not in resp and b"bloodmist" not in resp,
                f"raw_bytes={len(resp)}",
            )

            # Stalled handshake timeout protection
            t0 = time.monotonic()
            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as stall:
                stall.settimeout(2.5)
                try:
                    data = stall.recv(64)
                    closed = (data == b"")
                except (ConnectionResetError, TimeoutError, socket.timeout):
                    closed = True
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            check(
                "tls:stalled_handshake_timed_out",
                closed and elapsed_ms < 2200.0,
                f"closed={closed} elapsed={elapsed_ms:.0f}ms",
            )

            st_ts, _, b_ts = req(ka, "GET", "/v1/tls/stats")
            jts = json.loads(b_ts)
            check(
                "tls:telemetry_endpoint",
                st_ts == 200
                and jts.get("tls_enabled") is True
                and jts.get("tls_version") == "1.3"
                and jts.get("http2") is True
                and jts.get("crypto_backend") == "blood-crypto-awslc"
                and jts.get("tls_handshakes_completed", 0) >= 2
                and jts.get("tls_handshakes_failed", 0) >= 2,
                f"stats={jts}",
            )

            # HTTP/2 (ALPN `h2`) over AWS-LC TLS 1.3 via curl --http2
            r_h2 = subprocess.run(
                [
                    "curl", "-sS", "-i", "--http2", "--cacert", ca_crt,
                    "--resolve", f"localhost:{port}:127.0.0.1",
                    f"https://localhost:{port}/v1/tls/stats",
                ],
                capture_output=True, text=True, timeout=5,
            )
            check(
                "tls:http2_alpn_h2_over_tls13",
                ("HTTP/2 200" in r_h2.stdout) and ('"http2":true' in r_h2.stdout) and ('"h2_connections_total":1' in r_h2.stdout),
                f"rc={r_h2.returncode} h2={'HTTP/2 200' in r_h2.stdout}",
            )
        finally:
            ka.close()

        # Verify spoofed X-Forwarded-Proto: https is stripped on plaintext HTTP listener!
        plain_port = free_port()
        plain_proc = subprocess.Popen(
            [
                BLOODMIST_BIN,
                "--config", WORKERS_TOML,
                "--bind", "127.0.0.1",
                "--port", str(plain_port),
                "--r2-data", os.path.join(tmp, "r2_plain"),
                "--sql-data", os.path.join(tmp, "sql_plain"),
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        spoof_ok = False
        spoof_origin = ""
        for _ in range(60):
            try:
                pc = http.client.HTTPConnection("127.0.0.1", plain_port, timeout=2.0)
                st_sp, _, b_sp = req(pc, "GET", "/edge/ping", headers={"X-Forwarded-Proto": "https"})
                pc.close()
                if st_sp == 200:
                    spoof_origin = json.loads(b_sp).get("origin", "")
                    spoof_ok = spoof_origin == f"http://127.0.0.1:{plain_port}"
                    break
            except Exception:
                time.sleep(0.05)
        check("sec:plaintext_strips_spoofed_xfp_https", spoof_ok, f"origin={spoof_origin}")

        # Verify cleartext HTTP/2 (`h2c` prior knowledge) on plaintext listener
        r_h2c = subprocess.run(
            ["curl", "-sS", "-i", "--http2-prior-knowledge", f"http://127.0.0.1:{plain_port}/health"],
            capture_output=True, text=True, timeout=5,
        )
        check(
            "h2c:cleartext_prior_knowledge_over_http",
            ("HTTP/2 200" in r_h2c.stdout) and ('"ok":true' in r_h2c.stdout),
            f"rc={r_h2c.returncode} h2c={'HTTP/2 200' in r_h2c.stdout}",
        )

    finally:
        for p in (proc, plain_proc):
            if p is not None:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                except Exception:
                    pass
                try:
                    p.wait(timeout=3.0)
                except Exception:
                    p.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSummary: {passed}/{total} Bloodmist TLS 1.3 probes passed")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
