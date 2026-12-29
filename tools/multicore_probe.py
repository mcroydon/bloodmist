#!/usr/bin/env python3
"""v0.5.6 Multi-Core Pool, SHM IPC, R2 Scrub & SQL Quota Probe for bloodmist:
1. Launches `bloodmist --workers 4 --sql-max-db-bytes 32768 --d1-compat`.
2. Verifies `/v1/pool/stats` reports 4 active workers (shm-pool on macOS HVF / kvm-inproc on Linux KVM).
3. Fires 24 concurrent parallel requests to stateless hardware microVM `/api/sha256` across 8 threads,
   verifying exact SHA-256 outputs, multiple `X-Bloodmist-Worker: shm-*` worker IDs, and `shm_dispatched_total >= 12`!
4. Verifies `POST /v1/r2/scrub` + `/v1/r2/stats` scrub telemetry + `/metrics` pool/scrub/compaction counters.
5. Verifies `--sql-max-db-bytes 32768` returns `413 Payload Too Large` on embedded `bloodrow` SQL & D1 v4!
"""

import concurrent.futures
import hashlib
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


def http_req(url: str, method: str = "GET", data=None, headers=None):
    hdrs = headers or {}
    if isinstance(data, dict):
        data = json.dumps(data).encode()
        hdrs = {**hdrs, "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def wait_ready(port: int, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            code, _, _ = http_req(f"http://127.0.0.1:{port}/health")
            if code == 200:
                return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"bloodmist on port {port} did not become healthy")


def main():
    bm_bin = sys.argv[1] if len(sys.argv) > 1 else "./target/bloodmist"
    if not os.path.exists(bm_bin):
        raise SystemExit(f"bloodmist binary not found: {bm_bin}")

    tmp = tempfile.mkdtemp(prefix="bloodmist_multicore_")
    port = free_port()
    r2_dir = os.path.join(tmp, "r2")
    sql_dir = os.path.join(tmp, "sql")

    proc = subprocess.Popen(
        [
            bm_bin,
            "--config", "config/workers.toml",
            "--bind", "127.0.0.1",
            "--port", str(port),
            "--workers", "4",
            "--r2-data", r2_dir,
            "--sql-data", sql_dir,
            "--sql-max-db-bytes", "32768",
            "--d1-compat",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    try:
        wait_ready(port)
        base = f"http://127.0.0.1:{port}"

        # Probe 1: Pool telemetry reports 4 active workers
        code, _, raw = http_req(f"{base}/v1/pool/stats")
        assert code == 200, f"pool stats failed: {code}"
        pstats = json.loads(raw.decode())
        assert pstats["ok"] is True
        assert pstats["workers"] == 4, f"expected 4 workers, got {pstats}"
        assert pstats["mode"] in ("shm-pool", "kvm-inproc"), f"unexpected mode: {pstats}"
        print(f"[PASS] 1/5 Multi-core pool active: mode={pstats['mode']} workers={pstats['workers']} shm_workers={pstats['shm_workers']}")

        # Probe 2: 24 concurrent parallel SHA-256 microVM requests across 8 threads
        def one_sha(i: int):
            msg = f"bloodmist-multicore-payload-{i}".encode()
            expected = hashlib.sha256(msg).hexdigest()
            sc, hdrs, body = http_req(f"{base}/api/sha256", method="POST", data=msg)
            assert sc == 200, f"req {i} failed: {sc} {body}"
            got = body.decode().strip()
            assert expected in got, f"req {i} sha mismatch: expected {expected} in {got}"
            worker_hdr = hdrs.get("X-Bloodmist-Worker") or hdrs.get("x-bloodmist-worker") or "inline"
            return worker_hdr

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(one_sha, i) for i in range(24)]
            seen_workers = [f.result() for f in futs]

        code, _, raw = http_req(f"{base}/v1/pool/stats")
        pstats2 = json.loads(raw.decode())
        if pstats2["mode"] == "shm-pool":
            unique_shm = {w for w in seen_workers if w.startswith("shm-")}
            assert len(unique_shm) >= 2, f"expected >=2 distinct SHM workers, saw {seen_workers}"
            assert pstats2["shm_dispatched_total"] >= 12, f"expected >=12 SHM dispatches, got {pstats2}"
            print(f"[PASS] 2/5 24 concurrent microVM SHA-256 requests served across {sorted(unique_shm)} (dispatched={pstats2['shm_dispatched_total']}, parallel_peak={pstats2['shm_parallel_peak']})")
        else:
            print(f"[PASS] 2/5 24 concurrent microVM SHA-256 requests served across KVM in-process pool (slots={pstats2['inproc_pool_slots']})")

        # Probe 3: Embedded b4 R2 PUT + proactive POST /v1/r2/scrub + /v1/r2/stats
        code, _, _ = http_req(f"{base}/r2/scrubtest", method="PUT")
        assert code == 200
        code, _, _ = http_req(f"{base}/r2/scrubtest/hello.txt", method="PUT", data=b"hello-scrub-v056")
        assert code == 200
        code, _, sraw = http_req(f"{base}/v1/r2/scrub", method="POST")
        assert code == 200
        srep = json.loads(sraw.decode())
        assert srep["ok"] is True and srep["objects_scrubbed"] >= 1 and srep["corrupt_shards"] == 0
        code, _, r2st_raw = http_req(f"{base}/v1/r2/stats")
        r2st = json.loads(r2st_raw.decode())
        assert r2st["scrub_runs_total"] >= 1 and r2st["stripe_bytes"] == 4_194_304
        print(f"[PASS] 3/5 Embedded b4 R2 scrub verified (objects_scrubbed={srep['objects_scrubbed']}, stripe_bytes={r2st['stripe_bytes']})")

        # Probe 4: Embedded bloodrow SQL --sql-max-db-bytes quota enforces 413 on REST & D1 v4
        code, _, _ = http_req(f"{base}/sql/databases", method="POST", data={"name": "qdb"})
        assert code == 201
        code, _, _ = http_req(f"{base}/sql/databases/qdb/query", method="POST", data={"sql": "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)"})
        assert code == 200
        big = "Z" * 40_000
        code, _, qraw = http_req(f"{base}/sql/databases/qdb/query", method="POST", data={"sql": "INSERT INTO t (id, v) VALUES (1, ?)", "params": [big]})
        assert code == 413, f"expected 413 quota_exceeded on /sql, got {code} {qraw}"
        code, _, d1raw = http_req(f"{base}/client/v4/accounts/local/d1/database/qdb/query", method="POST", data={"sql": "INSERT INTO t (id, v) VALUES (2, ?)", "params": [big]})
        assert code == 413, f"expected 413 quota_exceeded on D1 v4, got {code} {d1raw}"
        print("[PASS] 4/5 Embedded bloodrow --sql-max-db-bytes enforced (413 on /sql & D1 v4)")

        # Probe 5: Prometheus /metrics exposes new v0.5.6 gauges/counters
        code, _, mraw = http_req(f"{base}/metrics")
        assert code == 200
        mtxt = mraw.decode()
        for metric in (
            "bloodmist_pool_workers 4",
            "bloodmist_shm_dispatched_total",
            "bloodmist_r2_scrub_repairs_total",
            "bloodmist_sql_compacted_ops_total",
        ):
            assert metric in mtxt, f"missing metric '{metric}' in /metrics"
        print("[PASS] 5/5 Prometheus /metrics exposes pool, SHM, R2 scrub & SQL compaction telemetry")

        print("ALL 5/5 bloodmist v0.5.6 MULTI-CORE POOL, SCRUB & QUOTA PROBES PASSED!")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
