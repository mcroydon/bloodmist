#!/usr/bin/env python3
"""
bloodmist v0.5.4 Opt-In Cloudflare D1 Compatibility Layer & Edge Console Demo Probe.

Verifies:
  1. Without --d1-compat: /client/v4/accounts/local/d1/database/demo/query returns 404
     with helpful D1 error envelope and /v1/sql/stats reports d1_compat=false.
  2. With --d1-compat:
     - /v1/sql/stats reports d1_compat=true.
     - Pre-seeded "demo" DB responds immediately to the exact /query and /raw requests
       triggered by the blood-web Edge Console D1 Demo buttons.
     - Full Cloudflare D1 v4 CRUD (create, list, /query, /raw, /batch, guardrail 403, delete)
       works directly over zero-socket embedded bloodrow.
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


def req_json(port, method, path, payload=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs = {"Content-Type": "application/json"}
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    if body:
        hdrs["Content-Length"] = str(len(body))
    c.request(method, path, body=body, headers=hdrs)
    r = c.getresponse()
    raw = r.read()
    rh = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, rh, json.loads(raw.decode("utf-8"))


def main():
    if len(sys.argv) < 2:
        print("usage: d1_compat_probe.py <bloodmist-bin>", file=sys.stderr)
        sys.exit(2)
    bm_bin = sys.argv[1]
    tmp = tempfile.mkdtemp(prefix="bm_d1_")
    procs = []
    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    try:
        # 1. Default mode (D1 compat disabled)
        p_off = free_port()
        proc_off = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p_off), "--r2-data", os.path.join(tmp, "r2_off"), "--sql-data", os.path.join(tmp, "sql_off")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc_off)
        assert wait_port(p_off)
        st_so, _, j_so = req_json(p_off, "GET", "/v1/sql/stats")
        st_do, _, j_do = req_json(p_off, "POST", "/client/v4/accounts/local/d1/database/demo/query", {"sql": "SELECT 1"})
        check(
            "bloodmist_d1:disabled_by_default_404",
            st_so == 200 and j_so.get("d1_compat") is False and st_do == 404 and j_do.get("success") is False,
            f"status={st_do} d1_compat={j_so.get('d1_compat')}",
        )

        # 2. Enabled mode (--d1-compat)
        p_on = free_port()
        proc_on = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p_on), "--r2-data", os.path.join(tmp, "r2_on"), "--sql-data", os.path.join(tmp, "sql_on"), "--d1-compat"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc_on)
        assert wait_port(p_on)

        st_sn, _, j_sn = req_json(p_on, "GET", "/v1/sql/stats")
        check("bloodmist_d1:stats_reports_enabled", st_sn == 200 and j_sn.get("d1_compat") is True, f"stats={j_sn}")

        base = "/client/v4/accounts/local/d1/database"
        # Exact Edge Console demo queries against pre-seeded "demo" DB
        st_dq, rh_dq, j_dq = req_json(p_on, "POST", f"{base}/demo/query", {"sql": "SELECT id, name, component, region FROM edge_items ORDER BY id", "params": []})
        dq_rows = (j_dq.get("result") or [{}])[0].get("results", [])
        check(
            "bloodmist_d1:console_demo_query_seeded",
            st_dq == 200 and j_dq.get("success") is True and len(dq_rows) == 3 and dq_rows[0].get("name") == "bloodmist" and rh_dq.get("x-d1-bookmark", "").startswith("demo:"),
            f"rows={len(dq_rows)} first={dq_rows[0] if dq_rows else None}",
        )

        st_dr, _, j_dr = req_json(p_on, "POST", f"{base}/demo/raw", {"sql": "SELECT id, name, component FROM edge_items ORDER BY id", "params": []})
        dr_res = (j_dr.get("result") or [{}])[0].get("results", {})
        check(
            "bloodmist_d1:console_demo_raw_seeded",
            st_dr == 200 and dr_res.get("columns") == ["id", "name", "component"] and len(dr_res.get("rows", [])) == 3,
            f"cols={dr_res.get('columns')} count={len(dr_res.get('rows', []))}",
        )

        # Full D1 CRUD + Batch + Guardrail
        st_cr, _, j_cr = req_json(p_on, "POST", base, {"name": "edgeapp"})
        st_bt, _, j_bt = req_json(
            p_on, "POST", f"{base}/edgeapp/batch",
            {"statements": [
                {"sql": "CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)"},
                {"sql": "INSERT INTO kv (k, v) VALUES (?, ?)", "params": ["mode", "d1-compat"]},
                {"sql": "SELECT k, v FROM kv"},
            ]},
        )
        bt_res = j_bt.get("result") or []
        st_blk, _, j_blk = req_json(p_on, "POST", f"{base}/edgeapp/query", {"sql": "ATTACH DATABASE '/tmp/pwn.db' AS p"})
        st_del, _, j_del = req_json(p_on, "DELETE", f"{base}/edgeapp")
        check(
            "bloodmist_d1:crud_batch_and_guardrail",
            st_cr == 200 and st_bt == 200 and len(bt_res) == 3 and bt_res[2].get("results") == [{"k": "mode", "v": "d1-compat"}]
            and st_blk == 403 and j_blk.get("success") is False and st_del == 200 and j_del.get("success") is True,
            f"cr={st_cr} bt={len(bt_res)} blk={st_blk} del={st_del}",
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
    print(f"\nSummary: {passed}/{len(results)} bloodmist D1 compatibility probes passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
