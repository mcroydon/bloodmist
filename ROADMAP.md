# Bloodmist Roadmap

**Bloodmist** is a self-hosted, Cloudflare-in-a-box edge platform in 100% pure Blood — uniting `bloodbal`, `petard`, `bloodkey`, `b4`, `bloodpact`, `bloodrow`, and `blood-web`.

## v0.1.0 – v0.4.x — 4-Layer Edge Stack, Direct Single Binary & Embedded Storage ✅
- [x] Full 4-layer distributed stack (`scripts/up.sh`): `bloodbal` → Unix socket → `petard` (`--workers 4`) → `bloodkey`
- [x] Single-binary Direct Blood-to-Blood host (`target/bloodmist`): embeds `bloodbal` (`pkg/h1`), `petard` (`DirectRuntime`), `bloodkey` (`pkg/store`), `b4` (`pkg/engine`), and `bloodrow` (`rowstore`) in one process with zero inter-tier sockets
- [x] Native `anomalyco/blood-web` zero-import Cloudflare Worker (`edge_router.wasm`) + SSR HTML + interactive `wasm32` Edge Console island (`console_island.wasm`) + Tier 0 zero-JS pages
- [x] Polyglot hardware-isolated microservices: Blood-to-Wasm (`api_counter`, `shortener`), Lua (`lua_echo`), and bare-metal native C (`sha256`)

## v0.5.0 – v0.5.4 — Native TLS 1.3, In-VM Storage Bindings, OTEL & D1 Compat ✅ (Current: v0.5.4)
- [x] **Native pure-Blood TLS 1.3 termination (`v0.5.0`):** zero-FFI `pkg/tls` termination (`--tls-cert`/`--tls-key`/`--tls-handshake-timeout-ms`, authoritative `X-Forwarded-Proto`, `/v1/tls/stats`, `tools/tls_probe.py`)
- [x] **Direct Wasm/Lua Worker host bindings for `b4` R2 & `bloodrow` SQL (`v0.5.1`):** zero-socket `r2_get/put/del` & `sql_query` hypercalls inside `petard` microVMs (`petard v0.3.3`)
- [x] **Interactive Edge Console UI parity & Prometheus `/metrics` (`v0.5.1`):** live R2, SQL, TLS, and D1 controls in `web/island/console.blood`, `/metrics` exposition, `scripts/up.sh` parity (`b4`/`bloodrow`/`bloodpact`), and dual-OS GitHub Actions CI + Release workflows
- [x] **End-to-end OpenTelemetry (`v0.5.2`):** pure-Blood `pkg/otel` W3C `traceparent` + OTLP/HTTP JSON export (`OTEL_EXPORTER_OTLP_ENDPOINT`) + `tools/otel_probe.py`
- [x] **Opt-in Cloudflare D1 v4 REST compatibility & Dual Architecture Diagrams (`v0.5.4`):** `--d1-compat` (embedded `bloodrow v0.3.1`), pre-seeded `demo` DB, live Edge Console D1 `/query` & `/raw` demo buttons, `tools/d1_compat_probe.py`, and compact single-binary + distributed architecture diagrams (`docs/architecture.svg` & raw Mermaid)

## v0.5.5 — Developer Experience, Triggers & Rate Limiting ✅ (Current: v0.5.5)
- [x] **`bloodmist dev` & live deploy (`POST /v1/apps`, `DELETE /v1/apps/<name>`, `POST /v1/reload`):** BLAKE3 file-hash hot-reload dev watcher + fail-closed/Bearer-authenticated zero-downtime live HTTP deploy API (`tools/dev_deploy_probe.py`, `6/6`)
- [x] **Cron & `bloodkey` Stream Queue triggers:** schedule-driven microVM execution (`crons = ["@every ...", "*/N * * * *"]`) and in-process `bloodkey` Streams (`POST /v1/queues/<q>/messages` → `XADD` → microVM consumer dispatch → `XDEL`) + `/v1/triggers/stats`
- [x] **Edge rate limiting:** embedded `bloodkey`-backed atomic fixed-window rate limits (`--rate-limit-rps`, `--rate-limit-rpm`, per-app `rate_limit_rpm`, `429 Too Many Requests` + `Retry-After` + `X-RateLimit-*`, `tools/triggers_ratelimit_probe.py`, `6/6`)

## Next Horizons — Multi-Core Single-Binary Scale & Distributed Durability
- [ ] **Linux `/dev/kvm` in-process N-VM pool:** create `N` independent hardware VMs (`KVM_CREATE_VM`) concurrently inside single-binary `bloodmist`
- [ ] **macOS Apple Silicon HVF zero-copy shared-memory IPC:** lock-free `mmap` shared-memory ring buffer + kqueue/pipe wakeup across `N` child HVF worker processes on macOS
- [ ] **Linux ARM64 `/dev/kvm` support** (via `petard`) for AWS Graviton, Ampere, and ARM64 edge nodes
- [ ] **Large-object `b4` striping & `bloodrow` WAL-frame streaming integration** as upstream storage daemons land streaming multi-stripe RS and WAL-frame replication
