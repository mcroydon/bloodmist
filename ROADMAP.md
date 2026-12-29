# Bloodmist Roadmap

**Bloodmist** is a self-hosted, Cloudflare Workers-style edge platform in 100% pure Blood — uniting `bloodbal`, `petard`, `bloodkey`, and `blood-web`.

## v0.1.0 — 4-Layer Pure-Blood Edge Stack ✅ (Current)
- [x] Full 4-layer stack: `bloodbal` (HTTP/1.1 reverse proxy) → Unix domain socket → `petard` (`--workers 4` HVF/KVM microVM pool) → `bloodkey` (RESP2 KV with per-app namespace isolation)
- [x] Native `anomalyco/blood-web` zero-import Cloudflare Worker (`edge_router.wasm`) + SSR HTML + interactive `wasm32` Edge Console island (`console_island.wasm`) + Tier 0 zero-JS pages
- [x] Polyglot hardware-isolated microservices: Blood-to-Wasm JSON APIs (`api_counter`, `shortener` 201/302), isolated Lua microservice (`lua_echo`), and bare-metal native C microVM (`sha256`)
- [x] Automated 12-probe end-to-end verification suite (`tools/e2e_probe.py`)

## v0.2.0 — Direct Blood-to-Blood Single-Binary Host (Zero Inter-Tier Sockets!) ✅ (Current)
Eliminated the Unix-socket + HTTP-reparse hop between `bloodbal` ↔ `petard` and the TCP + RESP2 hop between `petard` ↔ `bloodkey`:
- [x] **Single-binary Bloodmist host (`target/bloodmist`, ~670 KB):** imports `bloodbal` (`pkg/h1`), `petard` (`pkg/daemon` `DirectRuntime` + `pkg/hv`), and `bloodkey` (`pkg/store`) directly as pinned Blood packages in one binary — non-blocking `std.sys.Poll` (kqueue/epoll) concurrent HTTP/1.1 Keep-Alive reactor dispatching parsed requests straight into hardware HVF/KVM microVMs and in-process `bloodkey` `store.Store` (`7,128 req/s` native microVM / `1,041 req/s` Blood-to-Wasm + embedded `bloodkey` KV on Apple Silicon!)
- [x] **Embedded `bloodkey` telemetry (`GET /v1/kv/stats`):** live in-process Valkey `dbsize`, `keyspace_hits`, and `keyspace_misses` with zero RESP2/TCP overhead
- [ ] **Linux `/dev/kvm` in-process multi-VM pool:** create `N` independent hardware VMs (`KVM_CREATE_VM`) directly inside the single `bloodmist` process
- [ ] **macOS Apple Silicon HVF zero-copy shared-memory IPC:** lock-free `mmap` shared-memory ring buffer + kqueue/pipe wakeup when scaling across `N` child HVF worker processes on macOS (where `Hypervisor.framework` enforces one `hv_vm_create()` per OS process)

## v0.3.0 — Developer Experience, Event Triggers & Production Edge
- [ ] **`bloodmist dev`:** single-command hot-reload dev server rebuilding changed `.blood` workers, `blood-web` islands/SSG, and `.lua` scripts automatically
- [ ] **`bloodmist deploy` / live worker registry:** zero-downtime hot-swapping of workers via `POST /v1/apps`
- [ ] **Cron & `bloodkey` Stream triggers:** run workers on schedules or Redis/Valkey Stream events alongside HTTP requests
- [ ] **OpenTelemetry end-to-end tracing & metrics (`pkg/otel`):** Unified OTLP trace export with W3C `traceparent` stitching `bloodbal` ingress → `petard` microVM restore/run → `bloodkey` KV ops in a single distributed trace
- [ ] **TLS termination & edge rate-limiting:** direct `bloodkey`-backed rate-limiting inside `bloodbal` + HTTPS listener support
