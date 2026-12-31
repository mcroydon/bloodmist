# bloodmist

**Cloudflare-in-a-box in pure Blood**: a self-hosted edge platform unifying HTTP/2 & AWS-LC TLS 1.3 routing, sub-millisecond hardware microVM workers (WASI Preview 1, Blood-Wasm, Lua, native C), Durable Objects (WebSockets & SSE), Valkey KV & Streams, 4+2 Reed-Solomon S3/R2 object storage, serverless SQLite 3 (with Cloudflare D1 v4 compat), and VSR+PAR consensus — with **zero sockets between layers** in single-binary mode, zero guest Linux kernel, zero Node, and zero user-written JavaScript.

![Bloodmist Live Edge Console](docs/screenshot.png)

Every component in the stack is written in **Blood `0.0.28`** with **zero `unsafe` in Blood**, **zero lint findings**, **statically-linked AWS-LC TLS 1.3 & cryptography** (`tls.awslc` / `crypto.awslc` — zero dynamic `libssl`/`libcrypto` links), **end-to-end HTTP/2** (`h2` ALPN + `h2c`), and **OpenTelemetry** (`pkg/otel` W3C `traceparent` + OTLP/HTTP JSON export + Prometheus `/metrics`). The architecture scales cleanly in both directions:

1. **Scale Down — Single-Binary Direct Mode (`./target/bloodmist`):** Embeds `bloodbal` (`pkg/h1`), AWS-LC TLS 1.3 + HTTP/2 (`h2`/`h2c`), Durable Objects + RFC 6455 WebSockets + SSE, cron/queue triggers, edge rate limiting, OpenTelemetry, `petard` (`DirectRuntime` HVF/KVM + `--workers N` multi-core pool / lock-free SHM IPC), `bloodkey` (`pkg/store` + BKDB persistence), `b4` (`pkg/engine`), and `bloodrow` (`rowstore` pure-Blood SQLite 3 + optional `--d1-compat`) in **one process with zero inter-tier sockets**.
2. **Scale Up — Distributed Multi-Node Cluster (`./deploy/cluster-up.sh` or multi-host):** Splits each tier into a 15-process independently scalable cluster communicating over **AWS-LC Ed25519 Peer mTLS 1.3 & HTTP/2**, backed by `bloodpact` Multi-VSR+PAR consensus, `b4` 4+2 Cauchy Reed-Solomon erasure coding with BLAKE3 bit-rot scrubbing & self-healing, `bloodrow` HRW write forwarding + WAL-frame replication + PITR snapshots, `bloodkey` replication + Sentinel HA, and **`bloodhound`** live OTLP/Prometheus/HDR observability mounted at `/observability`. Runs comfortably on a **$5–$10/mo 2 vCPU / 2 GB RAM `/dev/kvm` VPS** using prebuilt SHA256-verified binaries + `bloodmist-web-bundle.tar.gz` (`deploy/cloud-init-kvm.yml`, zero Blood compiler or LTO on the VPS).

## Architecture

![Bloodmist Single-Binary Direct vs Distributed Cluster Architecture](docs/architecture.svg)

<details>
<summary>Raw Mermaid Architecture Diagrams (Single-Binary & Distributed Modes)</summary>

### Mode 1: Single-Binary Direct Blood-to-Blood Mode (Zero Inter-Tier Sockets)

```mermaid
flowchart TB
    Client["Browser / curl / D1 Client<br/>HTTP/2 (h2/h2c), HTTP/1.1, WS/WSS, SSE · AWS-LC TLS 1.3"]
    Otel["OpenTelemetry Collector<br/>OTLP/HTTP JSON & Prometheus /metrics"]

    subgraph BM["bloodmist Single Binary (std.sys.Poll non-blocking reactor)"]
        TLS["tls.awslc + http.H2Conn<br/>Statically-Linked AWS-LC TLS 1.3 & HTTP/2"]
        H1["bloodbal / pkg/h1<br/>Zero-Alloc RFC 9112/9110 Parser + Rate Limit"]
        RT["Realtime & Triggers<br/>Durable Objects · RFC 6455 WS · SSE · Cron · Queues"]
        OT["pkg/otel<br/>W3C traceparent + Span Batcher"]

        subgraph Compute["petard DirectRuntime (HVF/KVM · 9 us Dirty-Page Snapshots · --workers N)"]
            W1["edge_router.wasm<br/>blood-web Live SSR + wasm32 Edge Console"]
            W2["api_counter.wasm & shortener.wasm<br/>Blood-to-Wasm & WASI Preview 1 Workers"]
            W3["hello.lua & lua_playground<br/>Lua MicroVM (KV/R2/SQL & 0-cap Sandbox)"]
            W4["sha256.bin<br/>Bare-Metal Native C MicroVM"]
        end

        subgraph Embedded["In-Process Storage (Direct Function Calls, 0 Sockets)"]
            KV["bloodkey / pkg/store + persist<br/>Valkey KV, Streams & BKDB Persistence"]
            R2["b4 / pkg/engine<br/>S3/R2 Object Store (/r2/*) + Scrubber"]
            SQL["bloodrow / rowstore<br/>Pure-Blood SQLite 3 (/sql/* & --d1-compat)"]
        end
    end

    Client --> TLS --> H1
    H1 --> OT
    OT -.->|"OTLP/HTTP JSON"| Otel
    H1 --> RT --> SQL
    H1 --> Compute
    H1 --> R2
    H1 --> SQL
    Compute -->|"In-VM hostcalls (0 sockets)"| KV
    Compute -->|"In-VM hostcalls (0 sockets)"| R2
    Compute -->|"In-VM hostcalls (0 sockets)"| SQL
```

### Mode 2: Fully Distributed Multi-Node Cluster Mode (Ed25519 Peer mTLS 1.3 + HTTP/2 + HA)

```mermaid
flowchart TB
    Clients["Clients / Browsers / S3 & D1 SDKs<br/>HTTP/2 (h2/h2c), HTTPS (AWS-LC TLS 1.3), WS/SSE, RESP3/TLS"]
    Collector["bloodhound v0.1.7 Observability Plane (/observability)<br/>OTLP/gRPC + HTTP Protobuf/JSON · Prometheus · Time-Series SVG · Redacted Public UI"]

    subgraph Edge["Edge Ingress, Compute & Realtime Tier"]
        LB["bloodbal Edge Proxies<br/>HTTP/2 + AWS-LC TLS 1.3 + O(1) Rate Limit + Health Checks"]
        PD["petard Daemon Pools (--workers N)<br/>Multi-Process HVF/KVM MicroVMs (WASI/Wasm/Lua/Native)"]
        DO["bloodmist Realtime Sidecar<br/>Durable Objects · RFC 6455 WebSockets · SSE"]
    end

    subgraph Data["Distributed State, Storage & SQL Tier"]
        BK["bloodkey Primary + Replicas<br/>Valkey 8.1 KV, Streams & Sentinel HA (AWS-LC TLS 1.3)"]
        BR["bloodrow SQLite Nodes (HRW + --readonly Replica)<br/>HTTP/2 · Native /v1/* + Optional --d1-compat"]
        B4GW["b4 S3/R2 Gateways<br/>HTTP/2 · AWS-LC SigV4 · 4+2 Cauchy RS · bsqlite Index"]
        B4N["b4 Storage Daemons (6+ Nodes)<br/>4 MiB Striped BLAKE3-Verified RS Shards + Scrubber"]
        BP["bloodpact Quorum (3-5 Nodes)<br/>Multi-VSR+PAR Consensus + SWIM + Atomic /v1/txn"]
    end

    Clients --> LB
    LB -->|"HTTP + traceparent"| PD
    LB -->|"WS / SSE / DO"| DO
    PD -->|"RESP / TLS 1.3"| BK
    PD -->|"S3 SigV4 / HTTP"| B4GW
    PD -->|"SQL / D1 v4"| BR
    DO -->|"DO Actor State"| BR

    BR <-->|"HRW Forward + WAL Frames (Ed25519 Peer mTLS)"| BR
    BR -->|"CAS Fencing & Op Log"| BP
    BR -->|"PITR .sqlite Snapshots (AWS-LC SigV4)"| B4GW
    B4GW <-->|"4+2 RS Shards (Ed25519 Peer mTLS)"| B4N
    B4GW -->|"Cluster Metadata"| BP
    BP <-->|"VSR+PAR & SWIM Mesh (Ed25519 Peer mTLS)"| BP

    LB -.->|"OTLP/HTTP"| Collector
    BK -.->|"OTLP/HTTP"| Collector
    BR -.->|"OTLP/HTTP"| Collector
    B4GW -.->|"OTLP/HTTP"| Collector
    BP -.->|"OTLP/HTTP"| Collector
```

</details>

## Components

| Layer | Project | Capabilities |
|---|---|---|
| **Edge Proxy** | [`bloodbal`](https://github.com/mcroydon/bloodbal) (`v0.4.6`) | Zero-allocation RFC 9112/9110 HTTP/1.1 & multiplexed HTTP/2 (`h2` ALPN + `h2c`, CVE-2023-44487 rapid-reset defense) reverse proxy with statically-linked AWS-LC TLS 1.3, O(1) token-bucket rate limiting, `trusted_proxies`, upstream pooling, active health checks, and non-blocking OpenTelemetry |
| **MicroVM Compute** | [`petard`](https://github.com/mcroydon/petard) (`v0.3.13`) | Sub-millisecond OS-less hardware microVMs (Apple Silicon HVF & Linux x86_64/ARM64 `/dev/kvm`) with `~9 µs` P50 dirty-page incremental snapshots, WASI Preview 1, Blood-to-Wasm, expanded Lua (incl. 0-cap sandbox with semantic `403`/`408`/`413`/`422`/`429` error statuses), native C, and capability-gated KV, R2, and SQLite bindings |
| **State / KV** | [`bloodkey`](https://github.com/mcroydon/bloodkey) (`v0.9.5`) | 100% Valkey 8.1 API parity (243/243 commands) with RESP2/RESP3, Streams, RDB/BKDB/AOF persistence, replication, Sentinel HA, Valkey Cluster, statically-linked AWS-LC TLS 1.3, non-blocking OpenTelemetry, and zero-copy embedded mode |
| **Object Store** | [`b4`](https://github.com/mcroydon/b4) (`v0.3.7`) | S3/R2-compatible object store with HTTP/2, AWS-LC SigV4 & TLS 1.3, multipart uploads, versioning, 4 MiB striped 4+2 Cauchy Reed-Solomon erasure coding, continuous BLAKE3 bit-rot scrubbing & self-healing, online node rebalancing, `bsqlite` B-tree metadata index, and Ed25519 Peer mTLS 1.3 |
| **Consensus** | [`bloodpact`](https://github.com/mcroydon/bloodpact) (`v0.3.6`) | Multi-shard Viewstamped Replication (VSR+PAR) and SWIM+Lifeguard consensus providing Jepsen Knossos + Elle verified linearizable KV/CAS & multi-key atomic transactions (`POST /v1/txn`), online shard migration, log compaction, non-blocking OpenTelemetry, `h2c`, and AWS-LC Ed25519 Peer mTLS 1.3 |
| **Serverless SQL** | [`bloodrow`](https://github.com/mcroydon/bloodrow) (`v0.3.8`) | Pure-Blood serverless SQLite 3 (`bsqlite`, 100% C `sqlite3` interoperable) with HTTP/2, AWS-LC TLS 1.3 & SigV4, prepared-statement LRU cache, `BLRF` WAL-frame replication, HRW forwarding over Ed25519 Peer mTLS, `bloodpact` CAS fencing, `b4` PITR snapshots, per-tenant quotas, `--readonly` replicas, and opt-in `--d1-compat` |
| **Observability** | [`bloodhound`](https://github.com/mcroydon/bloodhound) (`v0.1.7`) | Single-binary pure-Blood Datadog-style APM, metrics, logs, synthetics, and alerting server storing live cluster OTLP traces & Prometheus scrapes in `bsqlite` with HDR P50/P95/P99 latency, non-blocking `b4` cold archive snapshots + `restore`, Ed25519 Peer mTLS federation, redacted `--base-path /observability` UI, and `--top` TUI |
| **Web Frontend** | [`blood-web`](https://github.com/anomalyco/blood-web) | Live SSR HTML, zero-JS Tier 0 pages, zero-import `wasm32` interactive islands (shared `web/island/pages.blood`), and native `WorkerReq`/`WorkerAction` edge routing |
| **Load Generator** | [`bloodwrk`](https://github.com/mcroydon/bloodwrk) (`v0.3.4`) | Pure-Blood HTTP/1.1, HTTP/2 (`h2`/`h2c`), and AWS-LC TLS 1.3 load generator with fixed-memory HDR histograms, Coordinated Omission pacing, TOML scenarios, and CI regression gates |

## What Bloodmist Ships Out of the Box

- **Interactive Edge Console & Zero-Capability Lua MicroVM Playground (`web/island/console.blood`):** Hydrates server-rendered HTML with zero user-written JavaScript, featuring a live shared Durable Object counter (`counter/lobby`), an editable Lua playground executing user code inside a zero-capability Petard microVM (`50 ms` watchdog, `500K` step gas, `16 KB` output cap — with hostile infinite-loop & escape presets), and one-click telemetry/storage/consensus/D1 controls.
- **Durable Objects, RFC 6455 WebSockets & Server-Sent Events (`app/bloodmist/realtime.blood`):** Co-located persistent `bloodrow` SQLite 3 actor state (`/do/<class>/<id>`), atomic `/inc`, `/state`, `/broadcast`, WebSocket rooms (`/do/<class>/<id>/ws`, `/ws/echo` over `ws://` and `wss://`), and live SSE feeds (`/do/<class>/<id>/events`, `/v1/logs/stream`).
- **Developer Workflow, Triggers & Rate Limiting:** `bloodmist dev` (BLAKE3 file-hash hot-reload), `bloodmist init` / `deploy` / `logs` CLI, cron schedules (`@every`, `*/N * * * *`), `bloodkey` Stream Queue triggers (`POST /v1/queues/<q>/messages`), and atomic fixed-window edge rate limiting (`429` + `Retry-After`).
- **Hardened Public Demo & 2 GB KVM VPS Blueprint (`deploy/`):** `--demo-mode` public guardrails (read-only D1 replica, destructive admin/bucket blocks, 256 KiB body cap, rate limiting, `trusted_proxies` for Cloudflare Tunnel), 3-layer zero-egress `systemd` eBPF lockdown, non-root `deploy/compose.yml`, and `deploy/cloud-init-kvm.yml` for sub-$10/mo 2 vCPU / 2 GB RAM `/dev/kvm` hosts.

## Quickstart

```sh
# 1. Build all Blood-to-Wasm workers, the blood-web wasm32 island, the SSR site, and target/bloodmist
./scripts/build.sh

# 2a. Run the Direct Blood-to-Blood single binary (zero inter-tier sockets!) on http://127.0.0.1:8080
./target/bloodmist --config config/workers.toml --port 8080

# 2b. Production single-binary mode: multi-core microVM pool + durable KV/R2/SQL + D1 compat
./target/bloodmist --config config/workers.toml --port 8080 --workers 4 \
  --kv-data ./data/kv --r2-data ./data/r2 --sql-data ./data/sql --d1-compat

# 2c. Dev hot-reload, scaffold, live-deploy (zero curl), and inspect worker logs via the built-in CLI
./target/bloodmist init greeter --kind lua
./target/bloodmist dev --config config/workers.toml --port 8080
./target/bloodmist deploy greeter.lua --name greeter --route /greeter --kv --token "$BLOODMIST_ADMIN_TOKEN"
./target/bloodmist logs --limit 20

# 2d. Enable statically-linked AWS-LC TLS 1.3 + HTTP/2 (h2 ALPN) + OpenTelemetry OTLP/HTTP
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318/v1/traces \
  ./target/bloodmist --config config/workers.toml --port 8443 --tls-cert cert.pem --tls-key key.pem --d1-compat

# 2e. Run the full 15-process Ed25519 Peer mTLS 1.3 + HTTP/2 + bloodhound cluster (using prebuilt releases)
./deploy/cluster-up.sh --download-releases --demo-mode --smoke   # automated 27-check E2E smoke test
./deploy/cluster-up.sh --download-releases --demo-mode           # or keep live on http://127.0.0.1:18080/ & /observability
```

See [deploy/README.md](deploy/README.md) for zero-compiler **$5–$10/mo 2 GB `/dev/kvm` VPS provisioning** (`deploy/cloud-init-kvm.yml`), zero-egress `systemd` lockdown, Cloudflare Tunnel / Tailscale Funnel ingress, and hardened Docker/Podman deployment.

Then open **http://127.0.0.1:8080/** in your browser to use the live **`blood-web` interactive WebAssembly Edge Console**, or test every service via `curl`:

```sh
# Blood-web SSR homepage & Tier 0 architecture page (0 B JS, 0 B WASM)
curl -i http://127.0.0.1:8080/
curl http://127.0.0.1:8080/about/

# Zero-capability hardware-microVM Lua Playground & Blood-Wasm KV counter
curl -X POST -d 'print("hello from KVM: " .. (6 * 7))' http://127.0.0.1:8080/v1/apps/lua_playground/run
curl -X POST http://127.0.0.1:8080/api/counter
curl -X POST -d 'blood=https://blood-lang.org' http://127.0.0.1:8080/go

# Isolated Lua microservice (add ?storage=1 to exercise in-VM KV + R2 + SQLite hostcalls)
curl -X POST -d 'hello-mist' 'http://127.0.0.1:8080/api/lua?storage=1'

# Durable Objects + live Server-Sent Events (SSE)
curl -X POST http://127.0.0.1:8080/do/counter/lobby/inc
curl -N http://127.0.0.1:8080/do/counter/lobby/events

# HTTP/2 (h2c), AWS-LC TLS/Crypto stats, R2/SQL stats & Prometheus metrics
curl --http2-prior-knowledge http://127.0.0.1:8080/v1/tls/stats
curl http://127.0.0.1:8080/v1/r2/stats
curl http://127.0.0.1:8080/v1/sql/stats
curl http://127.0.0.1:8080/metrics

# Opt-in Cloudflare D1 v4 REST Compatibility API (when started with --d1-compat)
curl -X POST http://127.0.0.1:8080/client/v4/accounts/local/d1/database/demo/query \
  -H 'Content-Type: application/json' \
  -d '{"sql":"SELECT id, name, component, region FROM edge_items ORDER BY id","params":[]}'
```

## End-to-End Verification

```sh
# Direct Blood-to-Blood single-binary probe, security checks + Keep-Alive benchmark
python3 tools/direct_probe.py ./target/bloodmist

# Statically-linked AWS-LC TLS 1.3 & HTTP/2 (h2/h2c) ingress verification
python3 tools/tls_probe.py ./target/bloodmist

# Durable Objects, RFC 6455 WebSockets & Server-Sent Events probe
python3 tools/realtime_do_probe.py ./target/bloodmist

# Opt-in Cloudflare D1 v4 REST compatibility & Edge Console demo verification
python3 tools/d1_compat_probe.py ./target/bloodmist

# End-to-end OpenTelemetry W3C traceparent + OTLP/HTTP JSON export probe
python3 tools/otel_probe.py ./target/bloodmist

# Dev hot-reload & live deploy, cron/queue triggers & rate limiting, multi-core pool, durable KV/SHM/CLI DX & WASI/dirty-page snapshots
python3 tools/dev_deploy_probe.py ./target/bloodmist
python3 tools/triggers_ratelimit_probe.py ./target/bloodmist
python3 tools/multicore_probe.py ./target/bloodmist
python3 tools/prod_dx_probe.py ./target/bloodmist
python3 tools/wasi_dirty_probe.py ./target/bloodmist

# Full 15-process Ed25519 Peer mTLS 1.3 + HTTP/2 + bloodhound distributed cluster smoke test
./deploy/cluster-up.sh --download-releases --demo-mode --smoke
```

## Roadmap

See [ROADMAP.md](ROADMAP.md) — covering shipped **v0.5.22** (Direct Blood-to-Blood single binary & 15-process distributed cluster uniting `bloodbal`, `petard`, `bloodkey`, `b4`, `bloodrow`, `bloodpact`, `bloodhound`, and `blood-web` on Blood `0.0.28` with statically-linked AWS-LC TLS 1.3/Crypto, end-to-end HTTP/2, non-blocking OTLP across all tiers, semantic microVM error codes, `wait -n` cluster auto-recovery, Durable Objects/WS/SSE, WASI Preview 1, dirty-page snapshots, D1 compat, redacted two-layer `/observability` OTLP gRPC/Protobuf/JSON APM & time-series SVG charts, and 2 GB KVM VPS deployment).

## License

MIT — Copyright (c) 2026 Matt Croydon. Uses [`anomalyco/blood-web`](https://github.com/anomalyco/blood-web) (MIT).
