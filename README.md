# bloodmist

**Aerosolized edge compute in 100% pure Blood** — a self-hosted, Cloudflare Workers-style mini-stack uniting four Blood projects with **zero Docker, zero guest Linux kernel, zero Node, and zero user-written JavaScript**.

![Bloodmist Live Edge Console](docs/screenshot.png)

Supports **two deployment modes**:
1. **Direct Blood-to-Blood Single Binary (`./target/bloodmist` — ZERO inter-tier sockets!):** Embeds `bloodbal` (`v0.4.0` `pkg/h1`), native pure-Blood TLS 1.3 (`pkg/tls`), `petard` (`v0.3.2` `DirectRuntime` HVF/KVM), `bloodkey` (`v0.9.1` `pkg/store`), `b4` (`v0.2.0` `pkg/engine`), and `bloodrow` (`v0.2.0` `rowstore` pure-Blood SQLite 3) directly in one process on **Blood `0.0.26`** over a non-blocking `std.sys.Poll` Keep-Alive reactor with zero-copy `send_vectored2` (`writev`), Slowloris header timeout, and stalled TLS handshake timeout protection (**`111 µs/req` / `9,039 req/s`** native microVM, **`340 µs/req` / `2,941 req/s`** Blood-to-Wasm + embedded `bloodkey` KV on Apple Silicon!).
2. **Multi-Process Distributed Topology (`./scripts/up.sh`):** Full `bloodbal v0.4.0` (HTTP/1.1 or native TLS 1.3 via `TLS_CERT`/`TLS_KEY`) → Unix domain socket → `petard --workers 4` multi-process HVF/KVM pool → standalone `bloodkey` server (**48 concurrent mixed requests in `52.3 ms`** across 4 HVF workers) for multi-core / multi-node scaling.

```text
Direct Blood-to-Blood Mode (target/bloodmist — 1 binary, 0 Unix/TCP intermediaries):
Browser / curl (HTTP/1.1 Keep-Alive or native pure-Blood TLS 1.3 via pkg/tls)
  ▼
bloodmist (std.sys.Poll non-blocking reactor)
  ├── TLS 1.3:  pkg/tls          (zero-FFI pure-Blood TLS 1.3, authoritative X-Forwarded-Proto, /v1/tls/stats)
  ├── Ingress:  bloodbal/pkg/h1  (zero-alloc, CVE-hardened RFC 9112/9110 parser)
  ├── Compute:  petard DirectRuntime (Apple Silicon HVF / Linux KVM microVM snapshot)
  │               ├── /             -> edge_router.wasm  (blood-web Worker + SSR/WASM site)
  │               ├── /api/counter  -> api_counter.wasm  (Blood-to-Wasm JSON API)
  │               ├── /go/*         -> shortener.wasm    (Blood-to-Wasm 201 -> 302)
  │               ├── /api/lua      -> hello.lua         (Lua microVM, isolated KV)
  │               └── /api/sha256   -> sha256.bin        (Bare-metal native C microVM)
  ├── State:    bloodkey/pkg/store  (in-process Valkey store, petard:<app>: isolation)
  ├── Objects:  b4/pkg/engine       (in-process S3/R2 object store at /r2/* & /v1/r2/stats)
  └── SQL:      bloodrow/rowstore   (in-process pure-Blood SQLite 3 at /sql/databases/* & /v1/sql/stats)
```

## Components

| Layer | Project | Role |
|---|---|---|
| **Edge Proxy** | [`bloodbal`](https://github.com/mcroydon/bloodbal) | Front-door HTTP/1.1 reverse proxy forwarding over Unix domain sockets with active `/health` checks |
| **MicroVM Compute** | [`petard`](https://github.com/mcroydon/petard) | OS-less Apple Silicon HVF / Linux KVM nano-VMM running multi-process worker pools (`--workers 4`) |
| **State / KV** | [`bloodkey`](https://github.com/mcroydon/bloodkey) | High-throughput Valkey/Redis-compatible store with automatic per-worker namespace isolation |
| **Object Store** | [`b4`](https://github.com/mcroydon/b4) | Pure-Blood S3/R2 object store (embedded zero-socket or scaled out to `4+2` Reed-Solomon daemons) |
| **Serverless SQL** | [`bloodrow`](https://github.com/mcroydon/bloodrow) | Pure-Blood zero-FFI SQLite 3 engine (embedded zero-socket or scaled out via `bloodpact` + `b4`) |
| **Web Frontend & Edge Protocol** | [`blood-web`](https://github.com/anomalyco/blood-web) | SSR HTML, zero-JS Tier 0 pages, zero-import `wasm32` interactive islands, and native `WorkerReq`/`WorkerAction` edge routing |

## Quickstart

Ensure sibling repos (`bloodbal`, `petard`, `bloodkey`) are built next to `bloodmist` (or set `BLOODBAL_BIN`, `PETARD_BIN`, `BLOODKEY_BIN`):

```sh
# 1. Build all Blood-to-Wasm workers, the blood-web wasm32 island, the SSR site, and target/bloodmist
./scripts/build.sh

# 2a. Run the Direct Blood-to-Blood single binary (zero Unix/TCP sockets!) on http://127.0.0.1:8080
./target/bloodmist --config config/workers.toml --port 8080

# 2b. Or enable native pure-Blood TLS 1.3 directly on https://127.0.0.1:8443
./target/bloodmist --config config/workers.toml --port 8443 --tls-cert cert.pem --tls-key key.pem

# 2c. Or run the multi-process 4-worker topology (optionally with TLS_CERT=... TLS_KEY=...)
./scripts/up.sh
```

Then open **http://127.0.0.1:8080/** in your browser to use the live **`blood-web` interactive WebAssembly Edge Console**, or test every service via `curl`:

```sh
# Blood-web SSR homepage (with strict CSP from edge_router.wasm)
curl -i http://127.0.0.1:8080/

# Tier 0 architecture page (0 B JS, 0 B WASM)
curl http://127.0.0.1:8080/about/

# blood-web edge worker JSON & 302 redirect
curl http://127.0.0.1:8080/edge/ping
curl -i http://127.0.0.1:8080/docs

# Blood-to-Wasm JSON counter backed by live bloodkey KV
curl -X POST http://127.0.0.1:8080/api/counter

# Blood-to-Wasm URL shortener (201 Created -> 302 Found)
curl -X POST -d 'blood=https://blood-lang.org' http://127.0.0.1:8080/go
curl -i http://127.0.0.1:8080/go/blood

# Isolated Lua JSON microservice
curl -X POST -d 'hello-mist' 'http://127.0.0.1:8080/api/lua?env=dev'

# Bare-metal native SHA-256 microVM
curl -X POST -d 'bloodmist-edge-stack' http://127.0.0.1:8080/api/sha256

# Live Petard cluster telemetry & app registry
curl http://127.0.0.1:8080/v1/apps
curl http://127.0.0.1:8080/v1/metrics
```

## End-to-End Verification

```sh
# Direct Blood-to-Blood single-binary probe, security checks + Keep-Alive benchmark (21 probes)
python3 tools/direct_probe.py

# Native pure-Blood TLS 1.3 ingress verification (verified CA, SSR https:// origin, KV/R2/SQL, security)
python3 tools/tls_probe.py

# Multi-process 4-worker topology probe (bloodbal -> unix -> petard -> bloodkey, 12 probes)
python3 tools/e2e_probe.py
```

## Roadmap

See [ROADMAP.md](ROADMAP.md) — covering shipped **v0.5.0** (Direct Blood-to-Blood single binary uniting `bloodbal`, native TLS 1.3 `pkg/tls`, `petard`, `bloodkey`, `b4`, and `bloodrow`) and upcoming `bloodmist dev`, worker host bindings for R2/SQL, OpenTelemetry, and distributed topology parity.

## License

MIT — Copyright (c) 2026 Matt Croydon. Uses [`anomalyco/blood-web`](https://github.com/anomalyco/blood-web) (MIT).
