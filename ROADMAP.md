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

## v0.3.0 – v0.5.0 — Full Cloudflare-in-a-Box Storage & Native TLS 1.3 ✅ (Current: v0.5.0)
- [x] **Embedded `b4` S3/R2 object store (`v0.3.0`):** zero-socket `/r2/*` CRUD and `/v1/r2/stats`
- [x] **Embedded `bloodrow` pure-Blood SQLite 3 (`v0.4.0` / `v0.4.1`):** zero-socket `/sql/databases/*` CRUD, migrations, `.sqlite` export, and `/v1/sql/stats` upgraded to `bloodrow v0.2.0`
- [x] **Native pure-Blood TLS 1.3 termination (`v0.5.0`):** zero-FFI `pkg/tls` termination in direct single-binary mode (`--tls-cert` / `--tls-key` / `--tls-handshake-timeout-ms`, authoritative `X-Forwarded-Proto: https`, `/v1/tls/stats`, `tools/tls_probe.py`) + `TLS_CERT` / `TLS_KEY` support in `scripts/up.sh` via `bloodbal v0.4.0`

## v0.6.0 — Developer Experience, Worker Storage Bindings & Observability
- [ ] **GitHub Actions CI & Release workflows:** automated build, lint, and probe verification across Linux and macOS
- [ ] **Direct Wasm/Lua Worker host bindings for `b4` R2 & `bloodrow` SQL:** expose in-process object & SQL hypercalls inside `petard` microVMs (not only HTTP `/r2/*` and `/sql/databases/*` endpoints)
- [ ] **Interactive Edge Console UI parity:** add live `b4` R2, `bloodrow` SQL, and TLS status panels to `web/island/console.blood` and `edge_router`
- [ ] **Multi-process `scripts/up.sh` parity:** wire `b4`, `bloodrow`, and optional `bloodpact` cluster nodes into distributed mode alongside `bloodbal` + `petard` + `bloodkey`
- [ ] **`bloodmist dev` & live deploy:** single-command hot-reload dev server rebuilding changed `.blood` workers, `blood-web` islands/SSG, and `.lua` scripts automatically + zero-downtime `POST /v1/apps`
- [ ] **Cron & `bloodkey` Stream triggers:** run workers on schedules or Redis/Valkey Stream events alongside HTTP requests
- [ ] **OpenTelemetry end-to-end tracing & metrics (`pkg/otel`):** Unified OTLP trace export with W3C `traceparent` stitching `bloodbal` ingress → `petard` microVM restore/run → `bloodkey` / `b4` / `bloodrow` ops in a single distributed trace
- [ ] **Edge rate-limiting:** direct `bloodkey`-backed rate-limiting inside `bloodbal` / `bloodmist`
