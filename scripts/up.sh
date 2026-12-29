#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

BLOODKEY_BIN="${BLOODKEY_BIN:-$ROOT/../bloodkey/target/bloodkey}"
PETARD_BIN="${PETARD_BIN:-$ROOT/../petard/target/petard}"
BLOODBAL_BIN="${BLOODBAL_BIN:-$ROOT/../bloodbal/target/bloodbal}"
BIND="${BIND:-127.0.0.1}"
PORT="${PORT:-8080}"
BLOODKEY_PORT="${BLOODKEY_PORT:-6379}"
SOCK_PATH="${SOCK_PATH:-/tmp/bloodmist-petard-${PORT}.sock}"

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
    rm -f "$SOCK_PATH"
}
trap cleanup INT TERM EXIT

rm -f "$SOCK_PATH"

echo "==> Starting bloodkey (${BIND}:${BLOODKEY_PORT})..."
"$BLOODKEY_BIN" --port "$BLOODKEY_PORT" &
PIDS+=($!)
sleep 0.3

echo "==> Starting petard 4-worker HVF/KVM pool (unix:${SOCK_PATH})..."
"$PETARD_BIN" daemon --config config/workers.toml --unix "$SOCK_PATH" --kv-backend "bloodkey://127.0.0.1:${BLOODKEY_PORT}" &
PIDS+=($!)

for _ in $(seq 1 60); do
    [ -S "$SOCK_PATH" ] && break
    sleep 0.05
done

echo "==> Starting bloodbal edge proxy (http://${BIND}:${PORT})..."
"$BLOODBAL_BIN" --listen "${BIND}:${PORT}" --upstream "unix:${SOCK_PATH}" &
PIDS+=($!)

echo ""
echo "=================================================================="
echo "  Bloodmist Pure-Blood Edge Workers Stack is LIVE!"
echo "  Web Console (blood-web live SSR + island): http://${BIND}:${PORT}/"
echo "  Zero-JS Architecture Page:                 http://${BIND}:${PORT}/about/"
echo "  blood-web Edge Worker Ping:                http://${BIND}:${PORT}/edge/ping"
echo "  Blood-Wasm Counter (bloodkey KV):          POST http://${BIND}:${PORT}/api/counter"
echo "  URL Shortener (201 -> 302):                POST http://${BIND}:${PORT}/go"
echo "  Lua Isolated MicroVM:                      POST http://${BIND}:${PORT}/api/lua"
echo "  Native SHA-256 MicroVM:                    POST http://${BIND}:${PORT}/api/sha256"
echo "  Petard Live Telemetry:                     GET  http://${BIND}:${PORT}/v1/metrics"
echo "  Press Ctrl-C to stop all services."
echo "=================================================================="
wait
