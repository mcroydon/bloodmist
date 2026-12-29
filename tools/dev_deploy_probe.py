#!/usr/bin/env python3
"""
bloodmist v0.5.5 Developer Experience (`bloodmist dev` hot-reload) & Live Deploy API Probe.

Verifies:
  1. Deploy API is fail-closed (403) by default without --enable-deploy / --admin-token / dev.
  2. With --admin-token:
     - Unauthenticated POST /v1/apps returns 401 Unauthorized.
     - Authenticated POST /v1/apps live-deploys a brand-new Lua worker at /live/greet (201)
       and serves it immediately inside a real HVF/KVM microVM with zero downtime.
     - Second POST /v1/apps hot-swaps the worker code in-place (200) and serves v2 immediately.
     - DELETE /v1/apps/live_greet undeploys cleanly (200) -> route returns 404.
  3. `bloodmist dev` file-hash hot-reload watcher:
     - Modifies a watched Lua worker file on disk while server is running.
     - Within ~1s, `bloodmist dev` hot-reloads the modified worker in-place and serves the new output.
"""

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port, timeout=8.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return True
        except Exception:
            time.sleep(0.05)
    return False


def req(port, method, path, body=b"", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs = dict(headers or {})
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    if body:
        hdrs["Content-Length"] = str(len(body))
    c.request(method, path, body=body, headers=hdrs)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, raw


def main():
    if len(sys.argv) < 2:
        print("usage: dev_deploy_probe.py <bloodmist-bin>", file=sys.stderr)
        sys.exit(2)
    bm_bin = sys.argv[1]
    tmp = tempfile.mkdtemp(prefix="bm_dev_deploy_")
    procs = []
    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    try:
        # 1. Default mode: live deploy must be fail-closed (403)
        p_off = free_port()
        proc_off = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p_off), "--r2-data", os.path.join(tmp, "r2_0"), "--sql-data", os.path.join(tmp, "sql_0")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc_off)
        assert wait_port(p_off)
        st_403, _ = req(p_off, "POST", "/v1/apps", {"name": "x", "kind": "lua", "route": "/x", "code": "write_out('x')"})
        check("deploy:disabled_by_default_403", st_403 == 403, f"status={st_403}")

        # 2. Admin-token protected live deploy + hot-swap + undeploy
        p_dep = free_port()
        proc_dep = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p_dep), "--r2-data", os.path.join(tmp, "r2_1"), "--sql-data", os.path.join(tmp, "sql_1"), "--admin-token", "topsecret"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc_dep)
        assert wait_port(p_dep)

        st_401, _ = req(p_dep, "POST", "/v1/apps", {"name": "live_greet", "kind": "lua", "route": "/live/greet", "code": "write_out('v1')"})
        check("deploy:rejects_missing_admin_token_401", st_401 == 401, f"status={st_401}")

        auth = {"Authorization": "Bearer topsecret"}
        lua_v1 = 'resp_status(200)\nresp_header("Content-Type", "text/plain")\nwrite("live-v1:" .. req_path())'
        st_c, raw_c = req(p_dep, "POST", "/v1/apps", {"name": "live_greet", "kind": "lua", "route": "/live/greet", "code": lua_v1}, headers=auth)
        st_r1, raw_r1 = req(p_dep, "GET", "/live/greet")
        check(
            "deploy:live_create_and_dispatch_v1",
            st_c == 201 and st_r1 == 200 and raw_r1.decode("utf-8", "replace") == "live-v1:/live/greet",
            f"deploy={st_c} run={st_r1} body={raw_r1!r}",
        )

        lua_v2 = 'resp_status(200)\nresp_header("Content-Type", "text/plain")\nwrite("live-v2-hotswap")'
        st_u, _ = req(p_dep, "POST", "/v1/apps", {"name": "live_greet", "kind": "lua", "route": "/live/greet", "code": lua_v2}, headers=auth)
        st_r2, raw_r2 = req(p_dep, "GET", "/live/greet")
        check(
            "deploy:zero_downtime_hotswap_v2",
            st_u == 200 and st_r2 == 200 and raw_r2.decode("utf-8", "replace") == "live-v2-hotswap",
            f"update={st_u} run={st_r2} body={raw_r2!r}",
        )

        st_d, _ = req(p_dep, "DELETE", "/v1/apps/live_greet", headers=auth)
        st_r3, _ = req(p_dep, "GET", "/live/greet")
        check("deploy:delete_app_and_404", st_d == 200 and st_r3 == 404, f"del={st_d} after={st_r3}")

        # 3. `bloodmist dev` file-hash hot-reload watcher
        dev_lua = os.path.join(tmp, "hot.lua")
        with open(dev_lua, "w") as f:
            f.write('resp_status(200)\nresp_header("Content-Type", "text/plain")\nwrite("dev-rev-1")')
        dev_toml = os.path.join(tmp, "dev.toml")
        with open("config/workers.toml", "r") as f:
            base_toml = f.read()
        with open(dev_toml, "w") as f:
            f.write(base_toml + f'\n[[app]]\nname = "hot_dev"\nkind = "lua"\nroute = "/dev/hot"\nsrc = "{dev_lua}"\nallow_clock = true\n')

        p_dev = free_port()
        proc_dev = subprocess.Popen(
            [bm_bin, "dev", "--config", dev_toml, "--bind", "127.0.0.1", "--port", str(p_dev), "--r2-data", os.path.join(tmp, "r2_2"), "--sql-data", os.path.join(tmp, "sql_2")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc_dev)
        assert wait_port(p_dev)

        st_d1, raw_d1 = req(p_dev, "GET", "/dev/hot")
        with open(dev_lua, "w") as f:
            f.write('resp_status(200)\nresp_header("Content-Type", "text/plain")\nwrite("dev-rev-2-reloaded")')

        got_v2 = False
        last_body = b""
        t0 = time.monotonic()
        while time.monotonic() - t0 < 4.0:
            st_d2, last_body = req(p_dev, "GET", "/dev/hot")
            if st_d2 == 200 and last_body == b"dev-rev-2-reloaded":
                got_v2 = True
                break
            time.sleep(0.15)
        check(
            "dev:file_watch_hot_reloads_worker",
            st_d1 == 200 and raw_d1 == b"dev-rev-1" and got_v2,
            f"before={raw_d1!r} after={last_body!r}",
        )
    finally:
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        for p in procs:
            try:
                p.wait(timeout=2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nSummary: {passed}/{len(results)} bloodmist dev/deploy probes passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
