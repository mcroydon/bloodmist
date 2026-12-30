# bloodmist

**Cloudflare-in-a-box in pure Blood**: a single-binary edge host unifying TLS 1.3 HTTP routing, sub-ms microVM workers, KV, S3/R2 object storage, and SQLite with **zero sockets between layers**, zero Docker, zero guest Linux kernel, zero Node, and zero user-written JavaScript.

![Bloodmist Live Edge Console](docs/screenshot.png)

Every component in the stack is written in pure Blood (`0.0.26`) with zero `unsafe`, zero lint findings, native pure-Blood TLS 1.3 (`pkg/tls`), and end-to-end OpenTelemetry (`pkg/otel` W3C `traceparent` + OTLP/HTTP JSON export). The architecture scales cleanly in both directions:

1. **Scale Down — Single-Binary Direct Mode (`./target/bloodmist`):** Embeds `bloodbal` (`pkg/h1`), native TLS 1.3 (`pkg/tls`), OpenTelemetry (`pkg/otel`), `petard` (`DirectRuntime` HVF/KVM), `bloodkey` (`pkg/store`), `b4` (`pkg/engine`), and `bloodrow` (`rowstore` pure-Blood SQLite 3, plus optional `--d1-compat`) in **one process with zero inter-tier sockets**.
2. **Scale Up — Distributed Multi-Node Cluster (`./scripts/up.sh` or multi-host):** Splits each tier into independently scalable daemons communicating over **Peer mTLS 1.3**, backed by `bloodpact` VSR+PAR consensus, `b4` 4+2 Cauchy Reed-Solomon erasure coding with self-healing, `bloodrow` HRW write forwarding + PITR snapshots, and `bloodkey` replication + Sentinel HA.

## Architecture

![Bloodmist Single-Binary Direct vs Distributed Cluster Architecture](docs/architecture.svg)

<details>
<summary>Raw Mermaid Architecture Diagrams (Single-Binary & Distributed Modes)</summary>

### Mode 1: Single-Binary Direct Blood-to-Blood Mode (Zero Inter-Tier Sockets)

```mermaid
flowchart TB
    Client["Browser / curl / D1 Client<br/>HTTP/1.1 Keep-Alive or TLS 1.3"]
    Otel["OpenTelemetry Collector<br/>OTLP/HTTP JSON & Prometheus /metrics"]

    subgraph BM["bloodmist Single Binary (std.sys.Poll non-blocking reactor)"]
        TLS["pkg/tls<br/>Native Pure-Blood TLS 1.3"]
        H1["bloodbal / pkg/h1<br/>Zero-Alloc RFC 9112/9110 Parser"]
        OT["pkg/otel<br/>W3C traceparent + Span Batcher"]

        subgraph Compute["petard DirectRuntime (HVF / KVM Sub-ms MicroVM Snapshot)"]
            W1["edge_router.wasm<br/>blood-web SSR + Wasm Island"]
            W2["api_counter.wasm & shortener.wasm<br/>Blood-to-Wasm Workers"]
            W3["hello.lua<br/>Lua MicroVM (KV/R2/SQL bindings)"]
            W4["sha256.bin<br/>Bare-Metal Native MicroVM"]
        end

        subgraph Embedded["In-Process Storage (Direct Function Calls, 0 Sockets)"]
            KV["bloodkey / pkg/store<br/>Valkey KV (petard:&lt;app&gt;: isolation)"]
            R2["b4 / pkg/engine<br/>S3/R2 Object Store (/r2/*)"]
            SQL["bloodrow / rowstore<br/>Pure-Blood SQLite 3 (/sql/* & optional --d1-compat)"]
        end
    end

    Client --> TLS --> H1
    H1 --> OT
    OT -.->|"OTLP/HTTP JSON"| Otel
    H1 --> Compute
    H1 --> R2
    H1 --> SQL
    Compute -->|"In-VM hostcalls (0 sockets)"| KV
    Compute -->|"In-VM hostcalls (0 sockets)"| R2
    Compute -->|"In-VM hostcalls (0 sockets)"| SQL
```

### Mode 2: Fully Distributed Multi-Node Cluster Mode (Peer mTLS 1.3 + HA)

```mermaid
flowchart TB
    Clients["Clients / Browsers / S3 & D1 SDKs<br/>HTTPS (TLS 1.3) & RESP3/TLS"]
    Collector["OpenTelemetry Collector & Prometheus<br/>End-to-End W3C traceparent"]

    subgraph Edge["Edge Ingress & Compute Tier"]
        LB["bloodbal Edge Proxies<br/>Native TLS 1.3 + Active Health Checks"]
        PD["petard Daemon Pools (--workers N)<br/>Multi-Process HVF / KVM MicroVMs"]
    end

    subgraph Data["Distributed State, Storage & SQL Tier"]
        BK["bloodkey Primary + Replicas<br/>Valkey KV + Sentinel HA (TLS 1.3)"]
        BR["bloodrow SQLite Nodes (HRW Sharded)<br/>Native /v1/* + Optional --d1-compat"]
        B4GW["b4 S3/R2 Gateways<br/>SigV4 + 4+2 Cauchy RS + Self-Healing"]
        B4N["b4 Storage Daemons (6+ Nodes)<br/>BLAKE3-Verified RS Shards"]
        BP["bloodpact Quorum (3-5 Nodes)<br/>Multi-VSR+PAR Consensus + SWIM"]
    end

    Clients --> LB
    LB -->|"Unix / TCP + traceparent"| PD
    PD -->|"RESP / TLS 1.3"| BK
    PD -->|"S3 SigV4 / HTTPS"| B4GW
    PD -->|"HTTP / D1 v4 / TLS 1.3"| BR

    BR <-->|"HRW Write Forwarding (Peer mTLS 1.3)"| BR
    BR -->|"CAS Fencing & Op Log"| BP
    BR -->|"PITR .sqlite Snapshots (SigV4)"| B4GW
    B4GW <-->|"4+2 RS Shards (Peer mTLS 1.3)"| B4N
    B4GW -->|"Cluster Metadata"| BP
    BP <-->|"VSR+PAR & SWIM Mesh (Peer mTLS 1.3)"| BP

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
| **Edge Proxy** | [`bloodbal`](https://github.com/mcroydon/bloodbal) | Zero-allocation, RFC 9112/9110-hardened HTTP/1.1 reverse proxy and load balancer with native TLS 1.3 termination, upstream pooling, health checks, and W3C `traceparent` propagation |
| **MicroVM Compute** | [`petard`](https://github.com/mcroydon/petard) | Sub-millisecond hardware-isolated microVM sandbox (Apple Silicon HVF & Linux KVM) running untrusted Blood, Wasm, and Lua workers with capability-gated direct KV, R2, and SQLite bindings |
| **State / KV** | [`bloodkey`](https://github.com/mcroydon/bloodkey) | Valkey/Redis-compatible in-memory data store with RESP2/RESP3, RDB/AOF persistence, replication, Sentinel HA, native TLS 1.3, OpenTelemetry, and zero-copy embedded mode |
| **Object Store** | [`b4`](https://github.com/mcroydon/b4) | S3/R2-compatible object store with SigV4 auth, multipart uploads, versioning, branchless 4+2 Cauchy Reed-Solomon erasure coding with BLAKE3 bit-rot detection & self-healing, TLS 1.3, and Peer mTLS 1.3 |
| **Consensus** | [`bloodpact`](https://github.com/mcroydon/bloodpact) | Multi-shard Viewstamped Replication (VSR+PAR) and SWIM+Lifeguard consensus engine providing Jepsen-verified linearizable KV/CAS coordination, snapshot compaction, OpenTelemetry, and Peer mTLS 1.3 |
| **Serverless SQL** | [`bloodrow`](https://github.com/mcroydon/bloodrow) | Pure-Blood serverless SQLite 3 engine (100% C `sqlite3` interoperable via `bsqlite`) with pooled handles, hardened SQL/tenant ACLs, atomic batches, HRW write forwarding over Peer mTLS 1.3, `bloodpact` CAS fencing, `b4` PITR snapshots, and opt-in `--d1-compat` |
| **Web Frontend** | [`blood-web`](https://github.com/anomalyco/blood-web) | SSR HTML, zero-JS Tier 0 pages, zero-import `wasm32` interactive islands, and native `WorkerReq`/`WorkerAction` edge routing |

## Quickstart

```sh
# 1. Build all Blood-to-Wasm workers, the blood-web wasm32 island, the SSR site, and target/bloodmist
./scripts/build.sh

# 2a. Run the Direct Blood-to-Blood single binary (zero inter-tier sockets!) on http://127.0.0.1:8080
./target/bloodmist --config config/workers.toml --port 8080

# 2b. Production single-binary mode: multi-core microVM pool + durable KV/R2/SQL + D1 compat
./target/bloodmist --config config/workers.toml --port 8080 --workers 4 \
  --kv-data ./data/kv --r2-data ./data/r2 --sql-data ./data/sql --d1-compat

# 2c. Scaffold, live-deploy (zero curl), and inspect worker logs via the built-in CLI
./target/bloodmist init greeter --kind lua
./target/bloodmist deploy greeter.lua --name greeter --route /greeter --kv --token "$BLOODMIST_ADMIN_TOKEN"
./target/bloodmist logs --limit 20

# 2d. Enable native pure-Blood TLS 1.3 (+ optional D1 compat & OpenTelemetry OTLP/HTTP)
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318/v1/traces \
  ./target/bloodmist --config config/workers.toml --port 8443 --tls-cert cert.pem --tls-key key.pem --d1-compat

# 2e. Or run the full 14-process Peer mTLS 1.3 distributed cluster (see deploy/README.md for Hetzner cloud-init)
./deploy/cluster-up.sh --smoke   # automated end-to-end cluster check
./deploy/cluster-up.sh           # or keep live on http://127.0.0.1:18080/
```

Then open **http://127.0.0.1:8080/** in your browser to use the live **`blood-web` interactive WebAssembly Edge Console** (including the live **POST D1 /query** and **POST D1 /raw** demo buttons), or test every service via `curl`:

```sh
# Blood-web SSR homepage & Tier 0 architecture page (0 B JS, 0 B WASM)
curl -i http://127.0.0.1:8080/
curl http://127.0.0.1:8080/about/

# Blood-to-Wasm JSON counter backed by embedded bloodkey KV & URL shortener
curl -X POST http://127.0.0.1:8080/api/counter
curl -X POST -d 'blood=https://blood-lang.org' http://127.0.0.1:8080/go

# Isolated Lua microservice (add ?storage=1 to exercise in-VM R2 + SQLite hostcalls)
curl -X POST -d 'hello-mist' 'http://127.0.0.1:8080/api/lua?storage=1'

# Embedded b4 R2 Object Store & bloodrow SQLite 3 stats + Prometheus metrics
curl http://127.0.0.1:8080/v1/r2/stats
curl http://127.0.0.1:8080/v1/sql/stats
curl http://127.0.0.1:8080/metrics

# Opt-in Cloudflare D1 v4 REST Compatibility API (when started with --d1-compat)
curl -X POST http://127.0.0.1:8080/client/v4/accounts/local/d1/database/demo/query \
  -H 'Content-Type: application/json' \
  -d '{"sql":"SELECT id, name, component, region FROM edge_items ORDER BY id","params":[]}'

curl -X POST http://127.0.0.1:8080/client/v4/accounts/local/d1/database/demo/raw \
  -H 'Content-Type: application/json' \
  -d '{"sql":"SELECT id, name, component FROM edge_items ORDER BY id","params":[]}'
```

## End-to-End Verification

```sh
# Direct Blood-to-Blood single-binary probe, security checks + Keep-Alive benchmark (23 probes)
python3 tools/direct_probe.py ./target/bloodmist

# Native pure-Blood TLS 1.3 ingress verification (11 probes)
python3 tools/tls_probe.py ./target/bloodmist

# Opt-in Cloudflare D1 v4 REST compatibility & Edge Console demo verification (5 probes)
python3 tools/d1_compat_probe.py ./target/bloodmist

# End-to-end OpenTelemetry W3C traceparent + OTLP/HTTP JSON export probe (2 probes)
python3 tools/otel_probe.py ./target/bloodmist

# Dev hot-reload & live deploy, cron/queue triggers & rate limiting, multi-core pool, and durable KV/SHM/CLI DX
python3 tools/dev_deploy_probe.py ./target/bloodmist
python3 tools/triggers_ratelimit_probe.py ./target/bloodmist
python3 tools/multicore_probe.py ./target/bloodmist
python3 tools/prod_dx_probe.py ./target/bloodmist
python3 tools/wasi_dirty_probe.py ./target/bloodmist
```

## Roadmap

See [ROADMAP.md](ROADMAP.md) — covering shipped **v0.5.x** (Direct Blood-to-Blood single binary uniting `bloodbal`, native TLS 1.3 `pkg/tls`, `petard` in-VM KV/R2/SQL bindings, `bloodkey`, `b4`, `bloodrow`, opt-in `--d1-compat`, OpenTelemetry, Prometheus `/metrics`, and distributed cluster parity).

## License

MIT — Copyright (c) 2026 Matt Croydon. Uses [`anomalyco/blood-web`](https://github.com/anomalyco/blood-web) (MIT).
