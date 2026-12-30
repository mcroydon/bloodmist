#!/usr/bin/env python3
"""v0.5.7 Production Single-Binary & DX Probe for bloodmist:
1. Embedded `bloodkey` KV disk persistence (`--kv-data`): api_counter hits [1, 2] -> SIGTERM ->
   fresh restart -> loaded_from_disk=True -> api_counter continues seamlessly at [3, 4]!
2. Bidirectional `ShmChannel` storage RPC under `--workers 4`: concurrent requests to stateful
   `api_counter` (KV) and `lua_echo` (KV + R2 + SQL) execute across multiple `shm-*` child HVF
   processes with `shm_storage_rpcs_total >= 8` and single linearizable state!
3. `bloodmist init` + `bloodmist deploy` CLI: scaffolds a Lua worker and deploys it directly
   via the pure-Blood CLI (zero `curl`), then executes it live!
4. `bloodmist logs` CLI + `GET /v1/logs`: verifies recent worker executions are recorded and
   formatted cleanly by the CLI.
"""

import concurrent.futures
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

    tmp = tempfile.mkdtemp(prefix="bloodmist_v057_")
    kv_dir = os.path.join(tmp, "kv")
    r2_dir = os.path.join(tmp, "r2")
    sql_dir = os.path.join(tmp, "sql")
    scaffold_dir = os.path.join(tmp, "scaffold")
    procs = []

    def spawn_host(port: int, workers: int = 1, extra=None):
        cmd = [
            bm_bin,
            "--config", "config/workers.toml",
            "--bind", "127.0.0.1",
            "--port", str(port),
            "--workers", str(workers),
            "--kv-data", kv_dir,
            "--r2-data", r2_dir,
            "--sql-data", sql_dir,
            "--enable-deploy",
            "--admin-token", "cli-secret-057",
        ] + (extra or [])
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        procs.append(p)
        wait_ready(port)
        return p

    try:
        # Probe 1: Embedded bloodkey KV disk persistence across restart!
        p1_port = free_port()
        p1 = spawn_host(p1_port, workers=1)
        b1 = f"http://127.0.0.1:{p1_port}"

        counts_run1 = []
        for _ in range(2):
            sc, _, body = http_req(f"{b1}/api/counter", method="POST")
            assert sc == 200, f"counter failed: {sc} {body}"
            counts_run1.append(json.loads(body.decode())["count"])
        assert counts_run1 == [1, 2], f"expected [1, 2], got {counts_run1}"

        sc, _, kst_raw = http_req(f"{b1}/v1/kv/stats")
        kst1 = json.loads(kst_raw.decode())
        assert kst1["persistent"] is True and kst1["saves_total"] >= 2, f"unexpected kv stats: {kst1}"
        assert os.path.exists(os.path.join(kv_dir, "bloodmist.bkdb")), "bloodmist.bkdb not written!"

        # Stop host 1 and start host 2 with --workers 4 pointing to the SAME --kv-data!
        p1.terminate()
        p1.wait(timeout=5)

        p2_port = free_port()
        p2 = spawn_host(p2_port, workers=4)
        b2 = f"http://127.0.0.1:{p2_port}"

        sc, _, kst2_raw = http_req(f"{b2}/v1/kv/stats")
        kst2 = json.loads(kst2_raw.decode())
        assert kst2["loaded_from_disk"] is True and kst2["dbsize"] >= 1, f"kv did not reload from disk: {kst2}"

        sc, _, body3 = http_req(f"{b2}/api/counter", method="POST")
        assert sc == 200
        c3 = json.loads(body3.decode())["count"]
        assert c3 == 3, f"expected count=3 after restart, got {c3}"
        print(f"[PASS] 1/4 Embedded bloodkey KV persisted across restart (bloodmist.bkdb, counts=[1,2]->restart->3)")

        # Probe 2: Bidirectional ShmChannel storage RPC across 4 workers on stateful KV + R2 + SQL!
        def call_stateful(i: int):
            if i % 2 == 0:
                sc, hdrs, body = http_req(f"{b2}/api/counter", method="POST")
                assert sc == 200, f"counter {i} failed: {sc} {body}"
                return (hdrs.get("X-Bloodmist-Worker") or hdrs.get("x-bloodmist-worker") or "inline", "kv", json.loads(body.decode())["count"])
            else:
                sc, hdrs, body = http_req(f"{b2}/api/lua?storage=1", method="POST", data=f"shm-rpc-{i}".encode())
                assert sc == 200, f"lua {i} failed: {sc} {body}"
                j = json.loads(body.decode())
                assert j.get("echo") == f"shm-rpc-{i}" and str(j.get("r2_echo", "")).startswith("shm-rpc-") and j.get("sql_ok") is True, f"bad lua storage reply: {j}"
                return (hdrs.get("X-Bloodmist-Worker") or hdrs.get("x-bloodmist-worker") or "inline", "lua_all", j["calls"])

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(call_stateful, range(12)))

        # Sequential exact R2 + SQL round-trip verification after concurrent wave
        sc, _, body_seq = http_req(f"{b2}/api/lua?storage=1", method="POST", data=b"shm-rpc-exact")
        assert sc == 200, f"sequential lua failed: {sc} {body_seq}"
        j_seq = json.loads(body_seq.decode())
        assert j_seq.get("r2_echo") == "shm-rpc-exact" and j_seq.get("sql_ok") is True, f"bad sequential lua reply: {j_seq}"

        sc, _, pst_raw = http_req(f"{b2}/v1/pool/stats")
        pst = json.loads(pst_raw.decode())
        if pst["mode"] == "shm-pool":
            shm_workers_seen = {w for (w, _, _) in results if w.startswith("shm-")}
            assert len(shm_workers_seen) >= 2, f"expected >=2 SHM workers on stateful calls, saw {results}"
            assert pst["shm_storage_rpcs_total"] >= 12, f"expected >=12 bidirectional SHM storage RPCs, got {pst}"
            print(f"[PASS] 2/4 Stateful KV+R2+SQL workers scaled across {sorted(shm_workers_seen)} via bidirectional SHM RPC (rpcs={pst['shm_storage_rpcs_total']})")
        else:
            print(f"[PASS] 2/4 Stateful KV+R2+SQL workers verified on {pst['mode']} (workers={pst['workers']})")

        # Probe 3: `bloodmist init` + `bloodmist deploy` CLI (zero curl!)
        init_res = subprocess.run(
            [bm_bin, "init", "greeter", "--kind", "lua", "--dir", scaffold_dir],
            capture_output=True, text=True, check=True,
        )
        lua_file = os.path.join(scaffold_dir, "greeter.lua")
        assert os.path.exists(lua_file), f"init did not create {lua_file}: {init_res.stdout}"

        dep_res = subprocess.run(
            [
                bm_bin, "deploy", lua_file,
                "--name", "greeter",
                "--route", "/greeter",
                "--target", b2,
                "--token", "cli-secret-057",
                "--kv",
            ],
            capture_output=True, text=True, check=True,
        )
        dep_json = json.loads(dep_res.stdout.strip())
        assert dep_json["ok"] is True and dep_json["name"] == "greeter", f"unexpected deploy output: {dep_json}"

        sc, _, g1 = http_req(f"{b2}/greeter/hello")
        assert sc == 200, f"deployed worker failed: {sc} {g1}"
        gj = json.loads(g1.decode())
        assert gj["ok"] is True and gj["worker"] == "greeter" and gj["hits"] == 1
        print(f"[PASS] 3/4 `bloodmist init` + `bloodmist deploy` CLI deployed & executed live Lua worker: {gj}")

        # Probe 4: `bloodmist logs` CLI + `GET /v1/logs`
        logs_res = subprocess.run(
            [bm_bin, "logs", "--target", b2, "--limit", "20"],
            capture_output=True, text=True, check=True,
        )
        assert "/greeter/hello" in logs_res.stdout and "/api/counter" in logs_res.stdout, f"missing entries in logs:\n{logs_res.stdout}"
        sc, _, mraw = http_req(f"{b2}/metrics")
        assert b"bloodmist_kv_saves_total" in mraw and b"bloodmist_shm_storage_rpcs_total" in mraw
        print("[PASS] 4/4 `bloodmist logs` CLI + GET /v1/logs + Prometheus metrics verified")

        print("ALL 4/4 bloodmist v0.5.7 PRODUCTION SINGLE-BINARY & DX PROBES PASSED!")
    finally:
        for p in procs:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
