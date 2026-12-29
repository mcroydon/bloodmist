# Bloodmist Roadmap

**Bloodmist** is a self-hosted, Cloudflare Workers-style edge platform in 100% pure Blood — uniting `bloodbal`, `petard`, `bloodkey`, and `blood-web`.

## v0.1.0 — 4-Layer Pure-Blood Edge Stack ✅
- [x] Full 4-layer stack: `bloodbal` (HTTP/1.1 reverse proxy) → Unix domain socket → `petard` (`--workers 4` HVF/KVM microVM pool) → `bloodkey` (RESP2 KV with per-app namespace isolation)
- [x] Native `anomalyco/blood-web` zero-import Cloudflare Worker (`edge_router.wasm`) + SSR HTML + interactive `wasm32` Edge Console island (`console_island.wasm`) + Tier 0 zero-JS pages
- [x] Polyglot hardware-isolated microservices: Blood-to-Wasm JSON APIs (`api_counter`, `shortener` 201/302), isolated Lua microservice (`lua_echo`), and bare-metal native C microVM (`sha256`)
- [x] Automated 12-probe end-to-end verification suite (`tools/e2e_probe.py`)

## v0.2.0 / v0.2.1 — Direct Blood-to-Blood Single-Binary Host & Hardening ✅ (Current)
Eliminated the Unix-socket + HTTP-reparse hop between `bloodbal` ↔ `petard` and the TCP + RESP2 hop between `petard` ↔ `bloodkey`, then hardened and optimized the full stack:
- [x] **Single-binary Bloodmist host (`target/bloodmist`, ~684 KB):** imports `bloodbal` (`pkg/h1`), `petard v0.3.1` (`pkg/daemon` `DirectRuntime` + `pkg/hv`), and `bloodkey` (`pkg/store`) directly as pinned Blood packages in one binary — non-blocking `std.sys.Poll` (kqueue/epoll) concurrent HTTP/1.1 Keep-Alive reactor with zero-copy `send_vectored2` (`writev`) dispatching parsed requests straight into hardware HVF/KVM microVMs and in-process `bloodkey` `store.Store` (**`7,593 req/s`** native microVM / **`2,846 req/s`** Blood-to-Wasm + embedded `bloodkey` KV on Apple Silicon!)
- [x] **Embedded `bloodkey` telemetry (`GET /v1/kv/stats`):** live in-process Valkey `dbsize`, `keyspace_hits`, and `keyspace_misses` with zero RESP2/TCP overhead
- [x] **Security hardening & dynamic SSR origin (`v0.2.1`):** RFC 3986 `Host` sanitization, JSON escaping in `edge_router` & Lua workers, strict `shortener` slug validation, `X-Content-Type-Options: nosniff`, Slowloris 10 s header timeout, bounded socket write retries, and 6 adversarial security regression probes in `tools/direct_probe.py` (`19/19` passing)
- [ ] **Linux `/dev/kvm` in-process multi-VM pool:** create `N` independent hardware VMs (`KVM_CREATE_VM`) directly inside the single `bloodmist` process
- [ ] **macOS Apple Silicon HVF zero-copy shared-memory IPC:** lock-free `mmap` shared-memory ring buffer + kqueue/pipe wakeup when scaling across `N` child HVF worker processes on macOS (where `Hypervisor.framework` enforces one `hv_vm_create()` per OS process)

## v0.3.0 — Developer Experience, Event Triggers & Production Edge
- [ ] **`bloodmist dev`:** single-command hot-reload dev server rebuilding changed `.blood` workers, `blood-web` islands/SSG, and `.lua` scripts automatically
- [ ] **`bloodmist deploy` / live worker registry:** zero-downtime hot-swapping of workers via `POST /v1/apps`
- [ ] **Cron & `bloodkey` Stream triggers:** run workers on schedules or Redis/Valkey Stream events alongside HTTP requests
- [ ] **OpenTelemetry end-to-end tracing & metrics (`pkg/otel`):** Unified OTLP trace export with W3C `traceparent` stitching `bloodbal` ingress → `petard` microVM restore/run → `bloodkey` KV ops in a single distributed trace
- [ ] **TLS termination & edge rate-limiting:** direct `bloodkey`-backed rate-limiting inside `bloodbal` + HTTPS listener support
