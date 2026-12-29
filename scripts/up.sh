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
TLS_CERT="${TLS_CERT:-}"
TLS_KEY="${TLS_KEY:-}"
SCHEME="http"
BLOODBAL_TLS_ARGS=()
if [ -n "$TLS_CERT" ] || [ -n "$TLS_KEY" ]; then
    if [ -z "$TLS_CERT" ] || [ -z "$TLS_KEY" ]; then
        echo "error: TLS_CERT and TLS_KEY must both be set" >&2
        exit 2
    fi
    SCHEME="https"
    BLOODBAL_TLS_ARGS=(--tls-cert "$TLS_CERT" --tls-key "$TLS_KEY")
fi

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

echo "==> Starting bloodbal edge proxy (${SCHEME}://${BIND}:${PORT})..."
"$BLOODBAL_BIN" --listen "${BIND}:${PORT}" --upstream "unix:${SOCK_PATH}" "${BLOODBAL_TLS_ARGS[@]}" &
PIDS+=($!)

echo ""
echo "=================================================================="
echo "  Bloodmist Pure-Blood Edge Workers Stack is LIVE!"
echo "  Web Console (blood-web live SSR + island): ${SCHEME}://${BIND}:${PORT}/"
echo "  Zero-JS Architecture Page:                 ${SCHEME}://${BIND}:${PORT}/about/"
echo "  blood-web Edge Worker Ping:                ${SCHEME}://${BIND}:${PORT}/edge/ping"
echo "  Blood-Wasm Counter (bloodkey KV):          POST ${SCHEME}://${BIND}:${PORT}/api/counter"
echo "  URL Shortener (201 -> 302):                POST ${SCHEME}://${BIND}:${PORT}/go"
echo "  Lua Isolated MicroVM:                      POST ${SCHEME}://${BIND}:${PORT}/api/lua"
echo "  Native SHA-256 MicroVM:                    POST ${SCHEME}://${BIND}:${PORT}/api/sha256"
echo "  Petard Live Telemetry:                     GET  ${SCHEME}://${BIND}:${PORT}/v1/metrics"
echo "  Press Ctrl-C to stop all services."
echo "=================================================================="
wait
