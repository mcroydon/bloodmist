#!/usr/bin/env python3
"""OpenTelemetry W3C traceparent & OTLP/HTTP JSON export probe for `target/bloodmist`."""

import http.client
import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BLOODMIST_BIN = os.path.join(ROOT, "target", "bloodmist")
WORKERS_TOML = os.path.join(ROOT, "config", "workers.toml")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    collected = []

    class OtlpHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(ln)
            if self.path == "/v1/traces":
                collected.append(json.loads(body.decode("utf-8")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    col_port = free_port()
    port = free_port()
    tmp = tempfile.mkdtemp(prefix="bloodmist_otel_")
    col_srv = http.server.ThreadingHTTPServer(("127.0.0.1", col_port), OtlpHandler)
    threading.Thread(target=col_srv.serve_forever, daemon=True).start()

    env = os.environ.copy()
    env["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://127.0.0.1:{col_port}/v1/traces"
    env["OTEL_SERVICE_NAME"] = "bloodmist-edge"

    proc = subprocess.Popen(
        [
            BLOODMIST_BIN,
            "--config", WORKERS_TOML,
            "--bind", "127.0.0.1",
            "--port", str(port),
            "--r2-data", os.path.join(tmp, "r2"),
            "--sql-data", os.path.join(tmp, "sql"),
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )

    trace_id = "0af7651916cd43dd8448eb211c80319c"
    parent_id = "b7ad6b7169203331"
    incoming_tp = f"00-{trace_id}-{parent_id}-01"

    try:
        resp_tp = ""
        for _ in range(60):
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
                c.request("GET", "/edge/ping", headers={"traceparent": incoming_tp})
                r = c.getresponse()
                r.read()
                resp_tp = r.getheader("traceparent", "")
                c.close()
                if r.status == 200:
                    break
            except Exception:
                time.sleep(0.05)

        assert resp_tp.startswith(f"00-{trace_id}-"), f"missing/bad response traceparent: {resp_tp}"
        child_span_id = resp_tp.split("-")[2]
        assert child_span_id != parent_id, "span id should be child"
        print(f"[PASS] otel:bloodmist_traceparent_echoed -- traceparent={resp_tp}")

        for _ in range(50):
            if collected:
                break
            time.sleep(0.05)

        assert collected, "no OTLP JSON span batch received from bloodmist"
        rs = collected[0]["resourceSpans"][0]
        res_attrs = {a["key"]: a["value"].get("stringValue") for a in rs["resource"]["attributes"]}
        assert res_attrs.get("service.name") == "bloodmist-edge", f"bad resource: {res_attrs}"
        sp = rs["scopeSpans"][0]["spans"][0]
        assert sp["traceId"] == trace_id and sp["parentSpanId"] == parent_id and sp["spanId"] == child_span_id
        attrs = {a["key"]: a["value"] for a in sp.get("attributes", [])}
        assert attrs.get("bloodmist.layer", {}).get("stringValue") == "petard"
        print(f"[PASS] otel:bloodmist_otlp_json_exported -- service={res_attrs.get('service.name')} layer=petard traceId={trace_id}")
        print("Summary: 2/2 Bloodmist OpenTelemetry probes passed")
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            proc.kill()
        col_srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
