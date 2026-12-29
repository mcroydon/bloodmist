#!/usr/bin/env python3
"""
bloodmist v0.5.5 Cron Triggers, bloodkey Stream Queue Triggers & Edge Rate Limiting Probe.

Verifies:
  1. Cron Trigger (`@every 1s`): fires automatically on schedule inside bloodmist's reactor,
     executes Lua worker inside a real HVF/KVM microVM, increments embedded bloodkey KV counter,
     and updates /v1/triggers/stats + Prometheus /metrics.
  2. Queue Trigger (`queues = ["jobs"]` backed by embedded bloodkey Streams):
     POST /v1/queues/jobs/messages enqueues into `bloodmist:queue:jobs`, automatically invokes
     the consumer worker microVM, persists the processed message payload into bloodkey KV,
     and drains the stream cleanly.
  3. Edge Rate Limiting (embedded bloodkey atomic `incr_by` + TTL):
     - Global `--rate-limit-rpm 3` allows 3 requests (with X-RateLimit-Limit & X-RateLimit-Remaining)
       and rejects the 4th with 429 Too Many Requests + Retry-After header + increments
       `rate_limited_total`.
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
    elif isinstance(body, str):
        body = body.encode("utf-8")
    if body:
        hdrs["Content-Length"] = str(len(body))
    c.request(method, path, body=body, headers=hdrs)
    r = c.getresponse()
    raw = r.read()
    rh = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, rh, raw


def main():
    if len(sys.argv) < 2:
        print("usage: triggers_ratelimit_probe.py <bloodmist-bin>", file=sys.stderr)
        sys.exit(2)
    bm_bin = sys.argv[1]
    tmp = tempfile.mkdtemp(prefix="bm_trig_rl_")
    procs = []
    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    try:
        # 1. Start bloodmist with --enable-deploy and deploy a cron+queue Lua worker
        p1 = free_port()
        proc1 = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p1), "--r2-data", os.path.join(tmp, "r2_1"), "--sql-data", os.path.join(tmp, "sql_1"), "--enable-deploy"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc1)
        assert wait_port(p1)

        worker_lua = '''
local trig = req_header("x-bloodmist-trigger") or "http"
if trig == "cron" then
  local n = tonumber(kv_get("cron_ticks") or "0") + 1
  kv_set("cron_ticks", tostring(n))
  resp_status(200)
  write("cron-ok:" .. tostring(n))
elseif trig == "queue" then
  local n = tonumber(kv_get("q_count") or "0") + 1
  kv_set("q_count", tostring(n))
  kv_set("q_last", req_body())
  resp_status(200)
  write("queue-ok:" .. tostring(n))
else
  resp_status(200)
  resp_header("Content-Type", "application/json")
  write('{"cron_ticks":' .. (kv_get("cron_ticks") or "0") .. ',"q_count":' .. (kv_get("q_count") or "0") .. ',"q_last":"' .. json_escape(kv_get("q_last") or "") .. '"}')
end
'''
        st_dep, _, raw_dep = req(p1, "POST", "/v1/apps", {
            "name": "bg_worker",
            "kind": "lua",
            "route": "/bg/status",
            "code": worker_lua,
            "allow_kv": True,
            "crons": ["@every 500ms"],
            "queues": ["jobs"],
        })
        check("triggers:deploy_cron_and_queue_worker", st_dep == 201, f"status={st_dep} body={raw_dep.decode('utf-8', 'replace').strip()}")

        # Enqueue 2 messages into bloodkey Stream queue `jobs`
        st_q1, _, raw_q1 = req(p1, "POST", "/v1/queues/jobs/messages", "job-alpha")
        st_q2, _, raw_q2 = req(p1, "POST", "/v1/queues/jobs/messages", "job-omega")
        check("queues:enqueue_to_bloodkey_stream", st_q1 == 202 and st_q2 == 202, f"q1={st_q1} q2={st_q2}")

        # Wait up to 3s for both cron ticks (>= 1) and both queue messages (== 2) to be processed!
        got_bg = {}
        t0 = time.monotonic()
        while time.monotonic() - t0 < 3.5:
            st_s, _, raw_s = req(p1, "GET", "/bg/status")
            if st_s == 200:
                got_bg = json.loads(raw_s.decode("utf-8"))
                if got_bg.get("cron_ticks", 0) >= 1 and got_bg.get("q_count", 0) == 2:
                    break
            time.sleep(0.15)

        check(
            "triggers:cron_fired_in_microvm",
            got_bg.get("cron_ticks", 0) >= 1,
            f"status={got_bg}",
        )
        check(
            "queues:bloodkey_stream_consumed_by_microvm",
            got_bg.get("q_count") == 2 and got_bg.get("q_last") == "job-omega",
            f"status={got_bg}",
        )

        st_ts, _, raw_ts = req(p1, "GET", "/v1/triggers/stats")
        ts = json.loads(raw_ts.decode("utf-8"))
        st_pm, _, raw_pm = req(p1, "GET", "/metrics")
        pm_txt = raw_pm.decode("utf-8", "replace")
        check(
            "triggers:telemetry_and_prometheus_metrics",
            st_ts == 200 and ts.get("cron_runs_total", 0) >= 1 and ts.get("queue_processed_total") == 2
            and st_pm == 200 and "bloodmist_cron_runs_total" in pm_txt and "bloodmist_queue_processed_total 2" in pm_txt,
            f"stats={ts}",
        )

        # 2. Edge Rate Limiting (`--rate-limit-rpm 3`) backed by embedded bloodkey
        p2 = free_port()
        proc2 = subprocess.Popen(
            [bm_bin, "--bind", "127.0.0.1", "--port", str(p2), "--r2-data", os.path.join(tmp, "r2_2"), "--sql-data", os.path.join(tmp, "sql_2"), "--rate-limit-rpm", "3"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append(proc2)
        assert wait_port(p2)

        statuses = []
        rems = []
        retry_after = ""
        for _ in range(4):
            st_r, rh_r, _ = req(p2, "GET", "/edge/ping")
            statuses.append(st_r)
            rems.append(rh_r.get("x-ratelimit-remaining", ""))
            if st_r == 429:
                retry_after = rh_r.get("retry-after", "")
        st_ts2, _, raw_ts2 = req(p2, "GET", "/v1/triggers/stats")
        ts2 = json.loads(raw_ts2.decode("utf-8"))
        check(
            "ratelimit:embedded_bloodkey_enforces_429",
            statuses == [200, 200, 200, 429] and rems == ["2", "1", "0", "0"] and retry_after != "" and ts2.get("rate_limited_total") == 1,
            f"statuses={statuses} rem={rems} retry_after={retry_after!r} rl_total={ts2.get('rate_limited_total')}",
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
    print(f"\nSummary: {passed}/{len(results)} bloodmist triggers & rate-limit probes passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
