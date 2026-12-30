#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

BLOODKEY_BIN="${BLOODKEY_BIN:-$ROOT/../bloodkey/target/bloodkey}"
PETARD_BIN="${PETARD_BIN:-$ROOT/../petard/target/petard}"
BLOODBAL_BIN="${BLOODBAL_BIN:-$ROOT/../bloodbal/target/bloodbal}"
B4_BIN="${B4_BIN:-$ROOT/../b4/target/b4}"
BLOODROW_BIN="${BLOODROW_BIN:-$ROOT/../bloodrow/target/bloodrow}"
BLOODPACT_BIN="${BLOODPACT_BIN:-$ROOT/../bloodpact/target/bloodpact}"
BIND="${BIND:-127.0.0.1}"
PORT="${PORT:-8080}"
BLOODKEY_PORT="${BLOODKEY_PORT:-6379}"
B4_PORT="${B4_PORT:-9000}"
BLOODROW_PORT="${BLOODROW_PORT:-8787}"
BLOODPACT_PORT="${BLOODPACT_PORT:-7001}"
DATA_DIR="${DATA_DIR:-/tmp/bloodmist-dist-${PORT}}"
SOCK_PATH="${SOCK_PATH:-/tmp/bloodmist-petard-${PORT}.sock}"
TLS_CERT="${TLS_CERT:-}"
TLS_KEY="${TLS_KEY:-}"
D1_COMPAT="${D1_COMPAT:-0}"
BLOODROW_D1_ARGS=()
if [ "$D1_COMPAT" = "1" ]; then
    BLOODROW_D1_ARGS=(--d1-compat)
fi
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

mkdir -p "$DATA_DIR/b4" "$DATA_DIR/bloodrow" "$DATA_DIR/bloodpact"
B4_STATUS="not found (build ../b4)"
PETARD_STORAGE_ARGS=()
if [ -x "$B4_BIN" ]; then
    echo "==> Starting b4 S3/R2 object store (http://${BIND}:${B4_PORT})..."
    "$B4_BIN" server --listen "${BIND}:${B4_PORT}" --data "${DATA_DIR}/b4" --anon &
    PIDS+=($!)
    B4_STATUS="http://${BIND}:${B4_PORT}/"
    PETARD_STORAGE_ARGS+=(--r2-backend "http://127.0.0.1:${B4_PORT}")
fi

BLOODROW_STATUS="not found (build ../bloodrow)"
if [ -x "$BLOODROW_BIN" ]; then
    echo "==> Starting bloodrow serverless SQLite 3 (http://${BIND}:${BLOODROW_PORT}, d1_compat=${D1_COMPAT})..."
    "$BLOODROW_BIN" server --listen "${BIND}:${BLOODROW_PORT}" --data "${DATA_DIR}/bloodrow" "${BLOODROW_D1_ARGS[@]}" &
    PIDS+=($!)
    BLOODROW_STATUS="http://${BIND}:${BLOODROW_PORT}/ (d1_compat=${D1_COMPAT})"
    PETARD_STORAGE_ARGS+=(--sql-backend "http://127.0.0.1:${BLOODROW_PORT}")
fi

BLOODPACT_STATUS="not found (build ../bloodpact)"
if [ -x "$BLOODPACT_BIN" ]; then
    echo "==> Starting bloodpact consensus node (${BIND}:${BLOODPACT_PORT})..."
    "$BLOODPACT_BIN" node --id 0 --http "${BIND}:${BLOODPACT_PORT}" --peer "${BIND}:$((BLOODPACT_PORT + 100))" --data "${DATA_DIR}/bloodpact" &
    PIDS+=($!)
    BLOODPACT_STATUS="${BIND}:${BLOODPACT_PORT}"
fi

echo "==> Starting bloodkey (${BIND}:${BLOODKEY_PORT})..."
"$BLOODKEY_BIN" --port "$BLOODKEY_PORT" &
PIDS+=($!)
sleep 0.3

echo "==> Starting petard 4-worker HVF/KVM pool (unix:${SOCK_PATH})..."
"$PETARD_BIN" daemon --config config/workers.toml --unix "$SOCK_PATH" --kv-backend "bloodkey://127.0.0.1:${BLOODKEY_PORT}" "${PETARD_STORAGE_ARGS[@]}" &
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
echo "  b4 S3/R2 Object Store:                     ${B4_STATUS}"
echo "  bloodrow SQLite 3 Server:                  ${BLOODROW_STATUS}"
echo "  bloodpact Consensus Node:                  ${BLOODPACT_STATUS}"
echo "  Press Ctrl-C to stop all services."
echo "=================================================================="
wait
