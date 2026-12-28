#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

BLOODKEY_BIN="${BLOODKEY_BIN:-$ROOT/../bloodkey/target/bloodkey}"
PETARD_BIN="${PETARD_BIN:-$ROOT/../petard/target/petard}"
BLOODBAL_BIN="${BLOODBAL_BIN:-$ROOT/../bloodbal/target/bloodbal}"

for bin in "$BLOODKEY_BIN" "$PETARD_BIN" "$BLOODBAL_BIN"; do
    if [ ! -x "$bin" ]; then
        echo "error: missing executable $bin" >&2
        exit 1
    fi
done

if [ ! -f target/edge_router.wasm ] || [ ! -d target/dist ]; then
    echo "==> Building Bloodmist artifacts first..."
    ./scripts/build.sh
fi

PIDS=()
cleanup() {
    echo ""
    echo "==> Shutting down Bloodmist stack..."
    for pid in "${PIDS[@]:-}"; do
        kill -TERM "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
    rm -f /tmp/bloodmist-petard.sock
}
trap cleanup INT TERM EXIT

rm -f /tmp/bloodmist-petard.sock

echo "==> Starting bloodkey (127.0.0.1:6379)..."
"$BLOODKEY_BIN" --port 6379 &
PIDS+=($!)
sleep 0.3

echo "==> Starting petard 4-worker HVF/KVM pool (unix:/tmp/bloodmist-petard.sock)..."
"$PETARD_BIN" daemon --config config/workers.toml &
PIDS+=($!)

for _ in $(seq 1 60); do
    [ -S /tmp/bloodmist-petard.sock ] && break
    sleep 0.05
done

echo "==> Starting bloodbal edge proxy (http://127.0.0.1:8080)..."
"$BLOODBAL_BIN" --config config/bloodbal.toml &
PIDS+=($!)

echo ""
echo "=================================================================="
echo "  Bloodmist Pure-Blood Edge Workers Stack is LIVE!"
echo "  Web Console (blood-web SSR + WASM island): http://127.0.0.1:8080/"
echo "  Zero-JS Architecture Page:                 http://127.0.0.1:8080/about/"
echo "  blood-web Edge Worker Ping:                http://127.0.0.1:8080/edge/ping"
echo "  Blood-Wasm Counter (bloodkey KV):          POST http://127.0.0.1:8080/api/counter"
echo "  URL Shortener (201 -> 302):                POST http://127.0.0.1:8080/go"
echo "  Lua Isolated MicroVM:                      POST http://127.0.0.1:8080/api/lua"
echo "  Native SHA-256 MicroVM:                    POST http://127.0.0.1:8080/api/sha256"
echo "  Petard Live Telemetry:                     GET  http://127.0.0.1:8080/v1/metrics"
echo "  Press Ctrl-C to stop all services."
echo "=================================================================="
wait
