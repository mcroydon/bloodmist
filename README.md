# bloodmist

**Aerosolized edge compute in 100% pure Blood** — a self-hosted, Cloudflare Workers-style mini-stack uniting four Blood projects with **zero Docker, zero guest Linux kernel, zero Node, and zero user-written JavaScript**:

```text
Browser / curl
  │  HTTP/1.1 (+ keep-alive, CVE-hardened parsing)
  ▼
bloodbal (127.0.0.1:8080)
  │  Unix domain socket (/tmp/bloodmist-petard.sock)
  ▼
petard daemon (--workers 4 hardware microVM pool: Apple Silicon HVF / Linux KVM)
  ├── /             -> edge_router.wasm  (blood-web zero-import Cloudflare Worker + SSR/WASM static site)
  ├── /api/counter  -> api_counter.wasm  (Blood-to-Wasm JSON API backed by bloodkey KV)
  ├── /go/*         -> shortener.wasm    (Blood-to-Wasm URL shortener: 201 Created -> 302 Found)
  ├── /api/lua      -> hello.lua         (Lua microVM with isolated bloodkey KV namespace)
  └── /api/sha256   -> sha256.bin        (Bare-metal native C microVM, ~30 µs warm snapshot)
  │  RESP2 over TCP (per-app `petard:<app>:` namespace isolation)
  ▼
bloodkey (127.0.0.1:6379)
```

## Components

| Layer | Project | Role |
|---|---|---|
| **Edge Proxy** | [`bloodbal`](https://github.com/mcroydon/bloodbal) | Front-door HTTP/1.1 reverse proxy forwarding over Unix domain sockets with active `/health` checks |
| **MicroVM Compute** | [`petard`](https://github.com/mcroydon/petard) | OS-less Apple Silicon HVF / Linux KVM nano-VMM running multi-process worker pools (`--workers 4`) |
| **State / KV** | [`bloodkey`](https://github.com/mcroydon/bloodkey) | High-throughput Valkey/Redis-compatible store with automatic per-worker namespace isolation |
| **Web Frontend & Edge Protocol** | [`blood-web`](https://github.com/anomalyco/blood-web) | SSR HTML, zero-JS Tier 0 pages, zero-import `wasm32` interactive islands, and native `WorkerReq`/`WorkerAction` edge routing |

## Quickstart

Ensure sibling repos (`bloodbal`, `petard`, `bloodkey`) are built next to `bloodmist` (or set `BLOODBAL_BIN`, `PETARD_BIN`, `BLOODKEY_BIN`):

```sh
# 1. Build all Blood-to-Wasm workers, the blood-web wasm32 island, and the SSR static site
./scripts/build.sh

# 2. Boot the entire 4-layer stack on http://127.0.0.1:8080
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
python3 tools/e2e_probe.py
```

## Roadmap

See [ROADMAP.md](ROADMAP.md) — including **v0.2.0 direct Blood-to-Blood embedding** (collapsing `bloodbal`, `petard`, and `bloodkey` into a single binary with zero Unix/TCP socket intermediaries, plus `mmap` shared-memory IPC for multi-process HVF workers on macOS).

## License

MIT — Copyright (c) 2026 Matt Croydon. Uses [`anomalyco/blood-web`](https://github.com/anomalyco/blood-web) (MIT).
