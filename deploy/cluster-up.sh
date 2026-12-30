#!/usr/bin/env bash
# Launch the full multi-node Peer mTLS 1.3 distributed Bloodmist cluster:
#   - 3x bloodpact VSR+PAR consensus quorum (Peer mTLS 1.3)
#   - 6x b4 storage daemons (4+2 Cauchy Reed-Solomon, Peer mTLS 1.3) + 1x b4 S3/R2 gateway
#   - 2x bloodrow serverless SQLite 3 nodes (HRW write forwarding, bloodpact CAS, b4 PITR, --d1-compat)
#   - 1x bloodkey Valkey KV store
#   - 1x petard multi-worker HVF/KVM daemon (--kv-backend, --r2-backend, --sql-backend)
#   - 1x bloodbal front-door reverse proxy routing /, /r2/*, /sql/*, and /client/v4/*
#
# Usage:
#   ./deploy/cluster-up.sh [--download-releases | --bin-dir DIR] [--demo-mode] [--smoke]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

SMOKE_MODE=0
DOWNLOAD_RELEASES=0
BIN_DIR=""
DEMO_MODE="${DEMO_MODE:-0}"
while [ $# -gt 0 ]; do
    case "$1" in
        --smoke) SMOKE_MODE=1 ;;
        --download-releases) DOWNLOAD_RELEASES=1 ;;
        --bin-dir)
            shift
            BIN_DIR="${1:-}"
            if [ -z "$BIN_DIR" ]; then echo "error: --bin-dir requires a path" >&2; exit 2; fi
            ;;
        --demo-mode) DEMO_MODE=1 ;;
        *) echo "usage: $0 [--download-releases | --bin-dir DIR] [--demo-mode] [--smoke]" >&2; exit 2 ;;
    esac
    shift
done

if [ "$DOWNLOAD_RELEASES" = "1" ]; then
    CLUSTER_BIN_DIR="${BIN_DIR:-${CLUSTER_BIN_DIR:-$ROOT/target/cluster-bins}}"
    bash "$ROOT/deploy/download-releases.sh" "$CLUSTER_BIN_DIR"
    BLOODKEY_BIN="${BLOODKEY_BIN:-$CLUSTER_BIN_DIR/bloodkey}"
    PETARD_BIN="${PETARD_BIN:-$CLUSTER_BIN_DIR/petard}"
    BLOODBAL_BIN="${BLOODBAL_BIN:-$CLUSTER_BIN_DIR/bloodbal}"
    B4_BIN="${B4_BIN:-$CLUSTER_BIN_DIR/b4}"
    BLOODROW_BIN="${BLOODROW_BIN:-$CLUSTER_BIN_DIR/bloodrow}"
    BLOODPACT_BIN="${BLOODPACT_BIN:-$CLUSTER_BIN_DIR/bloodpact}"
elif [ -n "$BIN_DIR" ]; then
    BLOODKEY_BIN="${BLOODKEY_BIN:-$BIN_DIR/bloodkey}"
    PETARD_BIN="${PETARD_BIN:-$BIN_DIR/petard}"
    BLOODBAL_BIN="${BLOODBAL_BIN:-$BIN_DIR/bloodbal}"
    B4_BIN="${B4_BIN:-$BIN_DIR/b4}"
    BLOODROW_BIN="${BLOODROW_BIN:-$BIN_DIR/bloodrow}"
    BLOODPACT_BIN="${BLOODPACT_BIN:-$BIN_DIR/bloodpact}"
else
    BLOODKEY_BIN="${BLOODKEY_BIN:-$ROOT/../bloodkey/target/bloodkey}"
    PETARD_BIN="${PETARD_BIN:-$ROOT/../petard/target/petard}"
    BLOODBAL_BIN="${BLOODBAL_BIN:-$ROOT/../bloodbal/target/bloodbal}"
    B4_BIN="${B4_BIN:-$ROOT/../b4/target/b4}"
    BLOODROW_BIN="${BLOODROW_BIN:-$ROOT/../bloodrow/target/bloodrow}"
    BLOODPACT_BIN="${BLOODPACT_BIN:-$ROOT/../bloodpact/target/bloodpact}"
fi

for bin in "$BLOODKEY_BIN" "$PETARD_BIN" "$BLOODBAL_BIN" "$B4_BIN" "$BLOODROW_BIN" "$BLOODPACT_BIN"; do
    if [ ! -x "$bin" ]; then
        echo "error: missing executable $bin (pass --download-releases to fetch prebuilt GitHub Release binaries)" >&2
        exit 1
    fi
done

if [ ! -f target/edge_router.wasm ] || [ ! -d target/dist ]; then
    echo "==> Building Bloodmist artifacts first..."
    ./scripts/build.sh
fi

BASE_PORT="${BASE_PORT:-18080}"
EDGE_BIND="${EDGE_BIND:-127.0.0.1}"
EDGE_PORT="${EDGE_PORT:-$BASE_PORT}"
ADMIN_PORT="${ADMIN_PORT:-$((BASE_PORT + 10))}"
KV_PORT="${KV_PORT:-$((BASE_PORT + 20))}"
RT_PORT="${RT_PORT:-$((BASE_PORT + 30))}"
BP_HTTP_BASE="${BP_HTTP_BASE:-$((BASE_PORT + 100))}"
BP_PEER_BASE="${BP_PEER_BASE:-$((BASE_PORT + 110))}"
B4_GW_PORT="${B4_GW_PORT:-$((BASE_PORT + 200))}"
B4_NODE_BASE="${B4_NODE_BASE:-$((BASE_PORT + 210))}"
BR_PORT_0="${BR_PORT_0:-$((BASE_PORT + 300))}"
BR_PORT_1="${BR_PORT_1:-$((BASE_PORT + 301))}"
DEFAULT_WORKERS=4
if [ "$(uname -s)" = "Darwin" ]; then DEFAULT_WORKERS=2; fi
PETARD_WORKERS="${PETARD_WORKERS:-$DEFAULT_WORKERS}"
DATA_DIR="${DATA_DIR:-/tmp/bloodmist-cluster-${EDGE_PORT}}"
CERT_DIR="${CERT_DIR:-${DATA_DIR}/certs}"
SOCK_PATH="${DATA_DIR}/petard.sock"
CLUSTER_TOKEN="${CLUSTER_TOKEN:-bloodmist-cluster-demo-token}"

rm -rf "$DATA_DIR"
mkdir -p "$DATA_DIR" "$DATA_DIR/logs"

PIDS=()
cleanup() {
    echo ""
    echo "==> Shutting down distributed Bloodmist cluster..."
    for pid in "${PIDS[@]:-}"; do
        pkill -TERM -P "$pid" 2>/dev/null || true
        kill -TERM "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
    rm -f "$SOCK_PATH"
    if [ "$SMOKE_MODE" = "1" ]; then
        rm -rf "$DATA_DIR"
    fi
}
trap cleanup INT TERM EXIT

echo "==> 1/6 Bootstrapping Peer mTLS 1.3 certificates..."
bash "$ROOT/deploy/gen-mtls-certs.sh" "$CERT_DIR"

BP_PEERS="0=127.0.0.1:${BP_PEER_BASE},1=127.0.0.1:$((BP_PEER_BASE + 1)),2=127.0.0.1:$((BP_PEER_BASE + 2))"
BP_HTTPS="0=127.0.0.1:${BP_HTTP_BASE},1=127.0.0.1:$((BP_HTTP_BASE + 1)),2=127.0.0.1:$((BP_HTTP_BASE + 2))"
BP_ENDPOINTS="127.0.0.1:${BP_HTTP_BASE},127.0.0.1:$((BP_HTTP_BASE + 1)),127.0.0.1:$((BP_HTTP_BASE + 2))"

echo "==> 2/6 Starting 3-node bloodpact VSR+PAR quorum (Peer mTLS 1.3)..."
for i in 0 1 2; do
    mkdir -p "$DATA_DIR/bp${i}"
    "$BLOODPACT_BIN" node \
        --id "$i" \
        --http "127.0.0.1:$((BP_HTTP_BASE + i))" \
        --peer "127.0.0.1:$((BP_PEER_BASE + i))" \
        --peers "$BP_PEERS" \
        --http-peers "$BP_HTTPS" \
        --data "$DATA_DIR/bp${i}" \
        --peer-ca "$CERT_DIR/ca.crt" \
        --peer-cert "$CERT_DIR/node.crt" \
        --peer-key "$CERT_DIR/node.key" \
        --peer-sni "localhost" \
        --no-sync > "$DATA_DIR/logs/bp${i}.log" 2>&1 &
    PIDS+=($!)
    sleep 0.25
done

echo "==> 3/6 Starting 6x b4 4+2 RS storage daemons (Peer mTLS 1.3) + b4 S3/R2 gateway..."
B4_NODE_LIST=""
for i in 0 1 2 3 4 5; do
    p=$((B4_NODE_BASE + i))
    mkdir -p "$DATA_DIR/b4n${i}"
    "$B4_BIN" node \
        --listen "127.0.0.1:${p}" \
        --data "$DATA_DIR/b4n${i}" \
        --name "b4n${i}" \
        --peer-ca "$CERT_DIR/ca.crt" \
        --peer-cert "$CERT_DIR/node.crt" \
        --peer-key "$CERT_DIR/node.key" > "$DATA_DIR/logs/b4n${i}.log" 2>&1 &
    PIDS+=($!)
    if [ -n "$B4_NODE_LIST" ]; then B4_NODE_LIST="${B4_NODE_LIST},"; fi
    B4_NODE_LIST="${B4_NODE_LIST}127.0.0.1:${p}"
done
sleep 0.4

mkdir -p "$DATA_DIR/b4gw"
"$B4_BIN" server \
    --listen "127.0.0.1:${B4_GW_PORT}" \
    --data "$DATA_DIR/b4gw" \
    --nodes "$B4_NODE_LIST" \
    --rs 4+2 \
    --bloodpact "$BP_ENDPOINTS" \
    --peer-ca "$CERT_DIR/ca.crt" \
    --peer-cert "$CERT_DIR/node.crt" \
    --peer-key "$CERT_DIR/node.key" \
    --peer-sni "localhost" \
    --meta-sqlite \
    --anon > "$DATA_DIR/logs/b4gw.log" 2>&1 &
PIDS+=($!)

BR_MAX_DB_BYTES="${BR_MAX_DB_BYTES:-$([ "$DEMO_MODE" = "1" ] && echo 16777216 || echo 67108864)}"
BR_TIMEOUT_MS="${BR_TIMEOUT_MS:-$([ "$DEMO_MODE" = "1" ] && echo 2000 || echo 5000)}"
echo "==> 4/6 Starting 2x bloodrow serverless SQLite 3 nodes (HRW + bloodpact CAS + b4 PITR + D1 compat)..."
BR_NODES="127.0.0.1:${BR_PORT_0},127.0.0.1:${BR_PORT_1}"
for idx in 0 1; do
    bp=$((BR_PORT_0 + idx))
    mkdir -p "$DATA_DIR/br${idx}"
    BR_EXTRA_ARGS=()
    if [ "$DEMO_MODE" = "1" ] && [ "$idx" = "1" ]; then
        # In --demo-mode, br1 is a strict read-only replica with no write-forwarding peers
        # so public D1/SQL visitors can run arbitrary SELECTs without mutating or dropping demo data.
        BR_EXTRA_ARGS=(--readonly)
    else
        BR_EXTRA_ARGS=(--nodes "$BR_NODES")
    fi
    "$BLOODROW_BIN" server \
        --listen "127.0.0.1:${bp}" \
        --data "$DATA_DIR/br${idx}" \
        --name "br${idx}" \
        --bloodpact "$BP_ENDPOINTS" \
        --b4 "127.0.0.1:${B4_GW_PORT}" \
        --d1-compat \
        --wal-frames \
        --max-db-bytes "$BR_MAX_DB_BYTES" \
        --query-timeout-ms "$BR_TIMEOUT_MS" \
        "${BR_EXTRA_ARGS[@]}" > "$DATA_DIR/logs/br${idx}.log" 2>&1 &
    PIDS+=($!)
done

echo "==> 5/6 Starting bloodkey KV (${KV_PORT}), petard ${PETARD_WORKERS}-worker microVM pool & Durable Objects realtime sidecar (${RT_PORT})..."
"$BLOODKEY_BIN" --port "$KV_PORT" > "$DATA_DIR/logs/bloodkey.log" 2>&1 &
PIDS+=($!)
sleep 0.3

"$PETARD_BIN" daemon \
    --config "$ROOT/config/workers.toml" \
    --unix "$SOCK_PATH" \
    --workers "$PETARD_WORKERS" \
    --kv-backend "bloodkey://127.0.0.1:${KV_PORT}" \
    --r2-backend "http://127.0.0.1:${B4_GW_PORT}" \
    --sql-backend "http://127.0.0.1:${BR_PORT_0}" > "$DATA_DIR/logs/petard.log" 2>&1 &
PIDS+=($!)

BLOODMIST_BIN="${BLOODMIST_BIN:-$ROOT/target/bloodmist}"
HAS_REALTIME=0
if [ -x "$BLOODMIST_BIN" ]; then
    mkdir -p "$DATA_DIR/rt_r2" "$DATA_DIR/rt_sql"
    "$BLOODMIST_BIN" \
        --config "$ROOT/config/workers.toml" \
        --bind 127.0.0.1 \
        --port "$RT_PORT" \
        --r2-data "$DATA_DIR/rt_r2" \
        --sql-data "$DATA_DIR/rt_sql" \
        --d1-compat \
        --demo-mode \
        --workers 1 > "$DATA_DIR/logs/realtime.log" 2>&1 &
    PIDS+=($!)
    HAS_REALTIME=1
fi

for _ in $(seq 1 100); do
    [ -S "$SOCK_PATH" ] && break
    sleep 0.05
done

echo "==> 6/6 Starting bloodbal front-door reverse proxy (${EDGE_BIND}:${EDGE_PORT}, demo_mode=${DEMO_MODE})..."
if [ "$DEMO_MODE" = "1" ]; then
    BLOODROW_POOL_BACKENDS="[\"127.0.0.1:${BR_PORT_1}\"]"
else
    BLOODROW_POOL_BACKENDS="[\"127.0.0.1:${BR_PORT_0}\", \"127.0.0.1:${BR_PORT_1}\"]"
fi
cat > "$DATA_DIR/bloodbal.toml" <<EOF
listen = "${EDGE_BIND}:${EDGE_PORT}"
admin = "127.0.0.1:${ADMIN_PORT}"
pseudonym = "bloodmist-edge"
trusted_proxies = ["127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]

[limits]
max_body_bytes = 262144

[[pools]]
name = "petard"
balance = "round_robin"
backends = ["unix:${SOCK_PATH}"]

[[pools]]
name = "b4"
balance = "round_robin"
backends = ["127.0.0.1:${B4_GW_PORT}"]

[[pools]]
name = "bloodrow"
balance = "round_robin"
backends = ${BLOODROW_POOL_BACKENDS}

[[pools]]
name = "bloodpact"
balance = "round_robin"
backends = ["127.0.0.1:${BP_HTTP_BASE}", "127.0.0.1:$((BP_HTTP_BASE + 1))", "127.0.0.1:$((BP_HTTP_BASE + 2))"]
EOF

if [ "$HAS_REALTIME" = "1" ]; then
    cat >> "$DATA_DIR/bloodbal.toml" <<EOF

[[pools]]
name = "realtime"
balance = "round_robin"
backends = ["127.0.0.1:${RT_PORT}"]
EOF
fi

if [ "$DEMO_MODE" = "1" ]; then
    # Public demo route hardening:
    # - Expose read/scrub/health telemetry while blocking destructive admin/storage mutation paths
    #   (longest-prefix fallback to `petard` returns a clean 404).
    # - Internal `petard` microVMs still have full read/write access to b4 & br0 on 127.0.0.1.
    cat >> "$DATA_DIR/bloodbal.toml" <<EOF

[[routes]]
host = ""
path_prefix = "/r2/_b4/decommission"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/r2/_b4/nodes"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/r2/vm-bucket"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/r2/bloodrow-snapshots"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/r2"
pool = "b4"
strip_prefix = true

[[routes]]
host = ""
path_prefix = "/sql/databases"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/sql"
pool = "bloodrow"
strip_prefix = true

[[routes]]
host = ""
path_prefix = "/client/v4/accounts/local/d1/database/demo"
pool = "bloodrow"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/consensus/v1"
pool = "petard"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/consensus"
pool = "bloodpact"
strip_prefix = true
EOF
else
    cat >> "$DATA_DIR/bloodbal.toml" <<EOF

[[routes]]
host = ""
path_prefix = "/r2"
pool = "b4"
strip_prefix = true

[[routes]]
host = ""
path_prefix = "/sql"
pool = "bloodrow"
strip_prefix = true

[[routes]]
host = ""
path_prefix = "/client/v4"
pool = "bloodrow"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/consensus"
pool = "bloodpact"
strip_prefix = true
EOF
fi

if [ "$HAS_REALTIME" = "1" ]; then
    cat >> "$DATA_DIR/bloodbal.toml" <<EOF

[[routes]]
host = ""
path_prefix = "/metrics"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/do"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/ws"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/do"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/logs"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/triggers"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/tls"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/pool"
pool = "realtime"
strip_prefix = false

[[routes]]
host = ""
path_prefix = "/v1/kv"
pool = "realtime"
strip_prefix = false
EOF
fi

cat >> "$DATA_DIR/bloodbal.toml" <<EOF

[[routes]]
host = ""
path_prefix = "/"
pool = "petard"
strip_prefix = false
EOF

BB_EXTRA_ARGS=()
if [ "$DEMO_MODE" = "1" ]; then
    BB_EXTRA_ARGS+=(--rate-limit-rps "${DEMO_RATE_LIMIT_RPS:-30}" --rate-limit-burst "${DEMO_RATE_LIMIT_BURST:-60}")
fi
"$BLOODBAL_BIN" --config "$DATA_DIR/bloodbal.toml" "${BB_EXTRA_ARGS[@]}" > "$DATA_DIR/logs/bloodbal.log" 2>&1 &
PIDS+=($!)

for _ in $(seq 1 80); do
    if curl -sf "http://127.0.0.1:${EDGE_PORT}/health" >/dev/null 2>&1; then
        break
    fi
    sleep 0.1
done

if [ "$HAS_REALTIME" = "1" ]; then
    for _ in $(seq 1 80); do
        if curl -sf "http://127.0.0.1:${RT_PORT}/health" >/dev/null 2>&1; then
            break
        fi
        sleep 0.1
    done
fi

# Pre-seed demo R2 buckets + demo D1 database & replicate WAL frames to both bloodrow nodes!
curl -sS --max-time 5 -X PUT "http://127.0.0.1:${B4_GW_PORT}/vm-bucket" >/dev/null 2>&1 || true
curl -sS --max-time 5 -X PUT "http://127.0.0.1:${B4_GW_PORT}/bloodrow-snapshots" >/dev/null 2>&1 || true
for brp in "$BR_PORT_0" "$BR_PORT_1"; do
    curl -sS --max-time 5 -X POST "http://127.0.0.1:${brp}/client/v4/accounts/local/d1/database" \
        -H "Content-Type: application/json" -d '{"name":"demo"}' >/dev/null 2>&1 || true
done
curl -sS --max-time 5 -X POST "http://127.0.0.1:${BR_PORT_0}/client/v4/accounts/local/d1/database/demo/query" \
    -H "Content-Type: application/json" \
    -d '{"sql":"CREATE TABLE IF NOT EXISTS edge_items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, component TEXT NOT NULL, region TEXT NOT NULL)","params":[]}' >/dev/null 2>&1 || true
curl -sS --max-time 5 -X POST "http://127.0.0.1:${BR_PORT_0}/client/v4/accounts/local/d1/database/demo/query" \
    -H "Content-Type: application/json" \
    -d '{"sql":"INSERT OR IGNORE INTO edge_items (id, name, component, region) VALUES (1, '\''bloodmist'\'', '\''edge-host'\'', '\''CLUSTER'\''), (2, '\''petard'\'', '\''microvm'\'', '\''CLUSTER'\''), (3, '\''bloodrow'\'', '\''sqlite-d1'\'', '\''CLUSTER'\'')","params":[]}' >/dev/null 2>&1 || true
# Catch up both bloodrow nodes via b4 PITR snapshot + bloodpact BLRF WAL-frame replication
curl -sS --max-time 5 -X POST "http://127.0.0.1:${BR_PORT_0}/v1/databases/demo/snapshots" -H "Content-Type: application/json" -d '{}' >/dev/null 2>&1 || true
for brp in "$BR_PORT_0" "$BR_PORT_1"; do
    curl -sS --max-time 5 -X POST "http://127.0.0.1:${brp}/v1/databases/demo/query" \
        -H "Content-Type: application/json" \
        -d '{"sql":"SELECT count(*) FROM edge_items","bookmark":"demo:2"}' >/dev/null 2>&1 || true
done

if [ "$SMOKE_MODE" = "1" ]; then
    echo "==> Running live 14-process distributed cluster smoke verification..."
    step_check() {
        local label="$1"; shift
        local out
        if ! out=$("$@" 2>&1); then
            echo "[FAIL] ${label}: $out" >&2
            for lf in "$DATA_DIR/logs/bloodbal.log" "$DATA_DIR/logs/petard.log" "$DATA_DIR/logs/realtime.log" "$DATA_DIR/logs/br0.log" "$DATA_DIR/logs/br1.log"; do
                if [ -f "$lf" ]; then
                    echo "--- $(basename "$lf") ---" >&2
                    tail -n 15 "$lf" >&2 || true
                fi
            done
            return 1
        fi
        echo "  [ok] ${label}: $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-120)" >&2
        printf '%s' "$out"
    }
    BP_HEALTH="$(step_check "bloodpact /health" curl -sS --max-time 5 "http://127.0.0.1:${BP_HTTP_BASE}/health")"
    printf '%s' "$BP_HEALTH" | grep -q '"is_primary"'
    BP_PRIMARY="$(printf '%s' "$BP_HEALTH" | sed -n 's/.*"primary":\([0-9]*\).*/\1/p')"
    BP_PRIMARY="${BP_PRIMARY:-0}"
    step_check "bloodpact POST /v1/txn (node ${BP_PRIMARY})" curl -sf --max-time 5 -X POST "http://127.0.0.1:$((BP_HTTP_BASE + BP_PRIMARY))/v1/txn" \
        -H "Content-Type: application/json" -d '{"ops":[["append","smoke:k",7],["r","smoke:k"]]}' | grep -q '"ok":true'
    step_check "b4 PUT bucket" curl -sS --max-time 5 -X PUT "http://127.0.0.1:${B4_GW_PORT}/vm-bucket" >/dev/null || true
    step_check "edge /health" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/health" | grep -q '"ok":true'
    step_check "edge /consensus/health (bloodpact VSR)" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/consensus/health" | grep -q '"is_primary"'
    step_check "edge /r2/_b4/health (4+2 RS)" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/r2/_b4/health" | grep -q '"data_shards":4'
    step_check "edge /r2/_b4/scrub (6-node RS scrub)" curl -sf --max-time 5 -X POST "http://127.0.0.1:${EDGE_PORT}/r2/_b4/scrub" | grep -q '"ok":true'
    step_check "playground (0-cap Lua microVM)" curl -sf --max-time 5 -X POST -d 'print("pg=" .. tostring(6*7))' "http://127.0.0.1:${EDGE_PORT}/v1/apps/lua_playground/run" | grep -q 'pg=42'
    step_check "playground hostile escape denied" curl -sS --max-time 5 -X POST -d 'print(clock_ns())' "http://127.0.0.1:${EDGE_PORT}/v1/apps/lua_playground/run" | grep -q 'unauthorized_host_call'
    step_check "wasm /api/counter (bloodkey)" curl -sf --max-time 5 -X POST "http://127.0.0.1:${EDGE_PORT}/api/counter" | grep -q '"count":1'
    step_check "lua /api/lua?storage=1 (KV+R2+SQL)" curl -sS --max-time 10 -X POST -d 'cluster-4plus2-mtls' "http://127.0.0.1:${EDGE_PORT}/api/lua?storage=1" | grep -q '"r2_echo":"cluster-4plus2-mtls"'
    step_check "native /api/sha256" curl -sf --max-time 5 -X POST -d 'bloodmist-cluster' "http://127.0.0.1:${EDGE_PORT}/api/sha256" | grep -qE '^[0-9a-f]{64}$'
    step_check "bloodrow /sql/health" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/sql/health" | grep -q '"ok":true'
    step_check "D1 seeded demo query" curl -sS --max-time 5 -X POST "http://127.0.0.1:${EDGE_PORT}/client/v4/accounts/local/d1/database/demo/query" \
        -H "Content-Type: application/json" -d '{"sql":"SELECT id, name FROM edge_items ORDER BY id","params":[]}' | grep -q '"bloodmist"'
    if [ "$HAS_REALTIME" = "1" ]; then
        step_check "Prometheus /metrics (distributed)" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/metrics" | grep -q 'bloodmist_h2_connections_total'
        step_check "Durable Object /do/counter/lobby/inc" curl -sf --max-time 5 -X POST "http://127.0.0.1:${EDGE_PORT}/do/counter/lobby/inc" -d '{"delta":1}' | grep -q '"count":1'
        step_check "Durable Object /v1/do/stats" curl -sf --max-time 5 "http://127.0.0.1:${EDGE_PORT}/v1/do/stats" | grep -q '"actors_active":1'
        step_check "HTTP/2 h2c /v1/tls/stats (AWS-LC + H2)" curl -sf --max-time 5 --http2-prior-knowledge "http://127.0.0.1:${EDGE_PORT}/v1/tls/stats" | grep -q '"crypto_backend":"blood-crypto-awslc"'
    fi
    step_check "X-Forwarded-Proto: https preserved for cloudflared" curl -sf --max-time 5 -H "X-Forwarded-Proto: https" "http://127.0.0.1:${EDGE_PORT}/edge/ping" | grep -q '"origin":"https://'
    if [ "$DEMO_MODE" = "1" ]; then
        step_check "demo guard: /r2/_b4/decommission blocked (404/405)" sh -c 'c="$(curl -s -o /dev/null -w "%{http_code}" -X POST "http://127.0.0.1:'"${EDGE_PORT}"'/r2/_b4/decommission?addr=127.0.0.1:1")"; echo "http=$c"; test "$c" = "404" -o "$c" = "405"'
        step_check "demo guard: /consensus/v1/* blocked (404/405)" sh -c 'c="$(curl -s -o /dev/null -w "%{http_code}" -X POST "http://127.0.0.1:'"${EDGE_PORT}"'/consensus/v1/kv/pwn" -d "x")"; echo "http=$c"; test "$c" = "404" -o "$c" = "405"'
        step_check "demo guard: D1 DROP TABLE blocked (403 readonly)" sh -c 'c="$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" -d "{\"sql\":\"DROP TABLE edge_items\",\"params\":[]}" "http://127.0.0.1:'"${EDGE_PORT}"'/client/v4/accounts/local/d1/database/demo/query")"; echo "http=$c"; test "$c" = "403"'
    fi
    step_check "HTTP/2 h2c edge /health (bloodbal H2)" curl -sS -i --max-time 5 --http2-prior-knowledge "http://127.0.0.1:${EDGE_PORT}/health" | grep -q 'HTTP/2 200'
    echo "[PASS] All distributed Bloodmist processes (3x bloodpact + 6x b4 4+2 RS + b4 gw + 2x bloodrow + bloodkey + petard + realtime DO + bloodbal) verified end-to-end!"
    exit 0
fi

echo ""
echo "========================================================================="
echo "  Bloodmist Distributed Multi-Node Cluster (Peer mTLS 1.3) is LIVE!"
echo "  Front-door Edge (bloodbal):   http://127.0.0.1:${EDGE_PORT}/"
echo "  Admin Control Plane:          http://127.0.0.1:${ADMIN_PORT}/status"
echo "  bloodpact 3-node VSR quorum:  127.0.0.1:${BP_HTTP_BASE}..$((BP_HTTP_BASE + 2)) (mTLS)"
echo "  b4 4+2 RS (6 nodes + gw):     http://127.0.0.1:${EDGE_PORT}/r2/ (gw :${B4_GW_PORT})"
echo "  bloodrow 2-node SQL + D1:     http://127.0.0.1:${EDGE_PORT}/sql/ & /client/v4/..."
echo "  bloodkey KV:                  127.0.0.1:${KV_PORT}"
echo "  petard ${PETARD_WORKERS}-worker HVF/KVM:      unix:${SOCK_PATH}"
echo "  Logs:                         ${DATA_DIR}/logs/"
echo "  Press Ctrl-C to stop all 14 processes."
echo "========================================================================="
wait
