# Bloodmist Roadmap

**Bloodmist** is a self-hosted, Cloudflare-in-a-box edge platform in 100% pure Blood — uniting `bloodbal`, `petard`, `bloodkey`, `b4`, `bloodpact`, `bloodrow`, `bloodhound`, and `blood-web`.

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

## v0.5.6 — Multi-Core MicroVM Pool, Lock-Free SHM IPC & Storage Hardening ✅ (Current: v0.5.6)
- [x] **Multi-core single-binary scaling (`--workers N`, `app/bloodmist/shm_pool.blood`):**
  - Linux `/dev/kvm`: in-process N-VM hardware pool via `petard v0.3.5` `DirectRuntime.load_pool` (`KVM_CREATE_VM` × N) + full Linux ARM64 `/dev/kvm` support
  - macOS Apple Silicon HVF: lock-free C11 atomic `mmap` shared-memory ring IPC (`hv.ShmChannel`) across `N` child `bloodmist --worker-shm` processes with non-blocking reactor dispatch, `/v1/pool/stats`, and `tools/multicore_probe.py`
- [x] **Storage & database hardening (`b4 v0.3.1` + `bloodrow v0.3.2`):** bounded 4 MiB RS striping & proactive bit-rot scrubber (`POST /v1/r2/scrub`, `/v1/r2/stats`, `/metrics`), plus `bloodrow` `BLRF` WAL-frame replication, automatic `bloodpact` op-log compaction, and per-tenant `--sql-max-db-bytes` / `--sql-query-timeout-ms` quotas (`/v1/sql/stats`, `413` on quota exceeded)

## v0.5.7 — Production Single-Binary Durability, Bidirectional SHM Storage RPC & CLI DX ✅ (Current: v0.5.7)
- [x] **Embedded `bloodkey` KV disk persistence (`--kv-data`, `app/bloodmist/kv_persist.blood`):** Wired `bloodkey/pkg/persist` atomic `BKDB0001` snapshots (`POST /v1/kv/save`, `/v1/kv/stats`, `/metrics`) so KV, R2, and SQL are all crash-durable across restarts
- [x] **Bidirectional `ShmChannel` storage RPC (`app/bloodmist/shm_pool.blood`):** Stateful KV/R2/SQL microVM workers on macOS HVF `--workers N` invoke coordinator-hosted `bloodkey`, `b4`, and `bloodrow` over lock-free `mmap` SHM with linearizable state (`shm_storage_rpcs_total`)
- [x] **Developer CLI & Live Logs (`app/bloodmist/cli.blood`):** `bloodmist init`, `bloodmist deploy` (zero-`curl` direct HTTP deploy), and `bloodmist logs` backed by a 256-entry `GET /v1/logs` ring buffer
- [x] **Live hardware microVM probe suite in CI (`.github/workflows/ci.yml`):** Automated execution of all 8 probe suites (`62+` probes incl. `tools/prod_dx_probe.py`) on KVM/HVF CI runners

## v0.5.8 — WASI Preview 1, Expanded Lua Stdlib & Dirty-Page Incremental Snapshots ✅ (Current: v0.5.8)
- [x] **WASI Preview 1 (`petard v0.3.7`):** Unmodified `wasi_snapshot_preview1` `.wasm` workers (`fd_write`, `fd_read`, `clock_time_get`, `random_get`, `environ_*`, `args_*`, `proc_exit`) run inside hardware microVMs with HTTP body → stdin, HTTP metadata → CGI/WASI env vars, and `bloodmist deploy --random`
- [x] **Expanded Lua stdlib (`petard v0.3.7`):** Tables (`{ ... }`, `t.k`, `t[k]`, `#t`), `string.*`, `table.*`, `math.*`, native `json.encode`/`json.decode`, `random_hex`, and `break` (updated `bloodmist init` template)
- [x] **Dirty-page incremental snapshot restore (`petard v0.3.7`):** Linux `KVM_GET_DIRTY_LOG` + Apple Silicon HVF stage-2 write-protect dirty bitmaps with coalesced `hv_vm_protect`, exposed via `/health`, `/v1/pool/stats`, and Prometheus `/metrics` (`tools/wasi_dirty_probe.py`)

## v0.5.9 — Edge Console UI Catch-Up, Distributed Parity & Live Demo Blueprint ✅ (Current: v0.5.9)
- [x] **Edge Console UI catch-up ([web/island/console.blood](web/island/console.blood) & [web/site/main.blood](web/site/main.blood)):** Surfaced `--workers` pool & dirty-page snapshot stats (`/v1/pool/stats`), KV persistence (`/v1/kv/stats`), live `b4` R2 scrubber (`POST /v1/r2/scrub`), cron/queue/rate-limit telemetry (`/v1/triggers/stats`), live execution log ring (`/v1/logs`), and in-VM KV+R2+SQL Lua demo (`POST /api/lua?storage=1`) in the zero-import `wasm32` browser island
- [x] **Full distributed storage parity (`petard v0.3.9`):** Wired `--r2-backend` and `--sql-backend` (with keep-alive `Content-Length` framing) into standalone `petard daemon` and `scripts/up.sh`
- [x] **14-process Peer mTLS 1.3 cluster & Hetzner cloud-init blueprint (`deploy/`):** Added `deploy/gen-mtls-certs.sh`, `deploy/cluster-up.sh` (with `--smoke` verification across `3× bloodpact v0.3.1` + `6× b4 v0.3.2 4+2 RS` + `b4 gw` + `2× bloodrow v0.3.3` + `bloodkey` + `petard v0.3.9` + `bloodbal`), `deploy/cloud-init-hetzner.yml` (bounded `tmpfs` + nightly `systemd` reset + Cloudflare/Tailscale ingress), and `deploy/README.md`
- [x] **Elastic distributed storage & OLTP statement caching (`b4 v0.3.2`, `bloodpact v0.3.1`, `bloodrow v0.3.3`):** Pinned `b4` online node add/decommission/rebalance (`rebalance_runs_total`/`rebalance_shards_moved` in `/v1/r2/stats`), `bloodpact` online whole-shard migration & Peer mTLS 1.3 dial-deadlock fix, and `bloodrow` per-handle `bsqlite.Statement` LRU cache (`stmt_cache_hits`/`stmt_cache_misses` in `/v1/sql/stats`)

## v0.5.10 — Durable Objects, RFC 6455 WebSockets & Server-Sent Events (SSE) ✅ (Current: v0.5.10)
- [x] **Pure-Blood RFC 6455 WebSockets (`app/bloodmist/realtime.blood`):** Zero-`unsafe` RFC 3174 SHA-1 + `Sec-WebSocket-Accept` handshake, strict client-mask enforcement, payload DoS caps, Ping/Pong/Close, and `/ws/echo` + `/do/<class>/<id>/ws` over both HTTP and native TLS 1.3 (`wss://`)
- [x] **Server-Sent Events (`text/event-stream`):** Live log tailing (`GET /v1/logs/stream?since=N`) and per-actor Durable Object subscriptions (`GET /do/<class>/<id>/events`)
- [x] **Named single-writer Durable Objects (`/do/<class>/<id>`):** Co-located persistent `bloodrow` SQLite 3 actor state (`do_state` + `do_events`), atomic `/inc`, `/state`, `/broadcast`, `DELETE`, real-time WebSocket + SSE room fan-out, `/v1/do/stats` + Prometheus `/metrics`, Edge Console controls, and `tools/realtime_do_probe.py`

## v0.5.11 — Security Audit Pinning, Public Demo Guardrails & Turnkey Release-Binary Cluster CI ✅ (Current: v0.5.11)
- [x] **Hardened compute & indexed storage pinning:** Pinned `petard v0.3.10` (SHM TOCTOU, GPA overflow, Wasm/WASI/Lua bounds audit, `SECURITY.md`, 11-probe red-team suite) and `b4 v0.3.3` (`bsqlite` B-tree metadata index `--meta-sqlite` + 12-part `s3-tests` conformance)
- [x] **Public demo guardrails (`--demo-mode`):** Bounds HTTP body size to 256 KiB, enables default 120 RPM rate limiting, 8 MiB per-DB SQLite quota, 2s SQL query timeout, and disables unauthenticated live deploy
- [x] **Turnkey SHA256-verified release-binary VPS deploy & CI cluster smoke (`deploy/download-releases.sh`, `deploy/cluster-up.sh --download-releases`, `deploy/cloud-init-hetzner.yml`):** Fetches and SHA256-verifies prebuilt GitHub Release binaries for all 6 backend tiers (`bloodbal`, `bloodkey`, `petard`, `bloodpact`, `b4`, `bloodrow`) and runs the full **14-process Peer mTLS 1.3 distributed cluster smoke test** (including `bloodpact POST /v1/txn` & `b4 --meta-sqlite`) on every CI run

## v0.5.12 — Public Demo Flagship Polish & Distributed Console Parity ✅ (Current: v0.5.12)
- [x] **Interactive Hardware-MicroVM Lua Playground (`lua_playground`, `web/island/console.blood`):** Editable zero-JS `blood-web` wasm32 playground executing user Lua directly in a zero-capability Petard HVF/KVM microVM (`50 ms` watchdog, `16 KB` output cap, `4 KiB` script cap, `60 RPM`), with one-click presets including live hostile infinite-loop & capability-escape demos
- [x] **Live Shared Durable Object Counter & 100% Distributed Console Parity:** Auto-syncing shared `counter/lobby` Durable Object bar + unified `/r2/_b4/health`, `/r2/_b4/scrub`, `/sql/health`, `/consensus/health`, `/do/*`, and `/v1/*` routing across both single-binary and distributed `deploy/cluster-up.sh` (with pre-seeded `vm-bucket` & `demo` D1 DB + `bloodbal` 256 KiB body cap & `--demo-mode` rate limiting)

## v0.5.13 – v0.5.19 — Hardened Isolation, AWS-LC Cryptography, HTTP/2, 2 GB KVM Blueprint & Live `bloodhound` Observability ✅ (Current: v0.5.19)
- [x] **Hardened deployment lockdown (`v0.5.13`):** Non-root `bloodmist` service user, strict `systemd` hardening (`ProtectSystem=strict`, `PrivateDevices`, `NoNewPrivileges`, `MemoryMax`), seccomp/drop-caps, and `deploy/cloud-init-hetzner.yml` lockdown
- [x] **Statically-linked AWS-LC TLS 1.3 & Cryptography (`v0.5.14`–`v0.5.15`):** Migrated all TLS 1.3 (`tls.awslc.Live`) and secret-key cryptography (`crypto.awslc.Live` — AWS SigV4 HMAC-SHA256 in `b4`/`bloodrow`, Ed25519 Peer mTLS signing/verification across `bloodpact`/`b4`/`bloodrow`) off unaudited pure-Blood secret-key crypto with zero dynamic `libssl`/`libcrypto` links; upgraded `deploy/gen-mtls-certs.sh` to **Ed25519**
- [x] **Non-bolt-on HTTP/2 across the stack (`v0.5.15`):** Decoupled multiplexed HTTP/2 (`h2` ALPN over AWS-LC TLS 1.3 + `h2c` prior knowledge, streaming flow control, CVE-2023-44487 rapid-reset protection) in `bloodbal v0.4.5`, `bloodwrk v0.3.4`, `bloodpact v0.3.5`, `b4 v0.3.6`, `bloodrow v0.3.7`, and `bloodmist v0.5.15` direct ingress
- [x] **Pre-demo route hardening & unified SSR (`v0.5.16`):** Public `--demo-mode` blocks destructive admin/storage paths (`/r2/_b4/decommission`, `/r2/_b4/nodes`, `/r2/vm-bucket`, `/consensus/v1/*`, `/sql/databases`), routes public D1/SQL to a `--readonly` `bloodrow` replica (`br1`), preserves `X-Forwarded-Proto: https` behind `cloudflared` via `trusted_proxies`, routes `/metrics`, fixes `/v1/databases/demo/snapshots`, pins `cloud-init-hetzner.yml`, and unifies `bloodmist_site` + `edge_router` SSR HTML into `web/island/pages.blood`
- [x] **2 GB / $5–$10/mo KVM VPS blueprint & prebuilt web bundle (`v0.5.17`):** Publishes `bloodmist-web-bundle.tar.gz` (`target/dist` + all `.wasm` workers) on GitHub Releases, adds `deploy/download-releases.sh --with-bloodmist` (zero Blood compiler or LTO on the VPS), adds generic `deploy/cloud-init-kvm.yml`, and tunes `deploy/compose.yml`/`Dockerfile`/`systemd` (`PETARD_WORKERS=2`, `512M` `tmpfs`, `MemoryMax=1536M`) for low-cost `/dev/kvm` hosts
- [x] **Live `bloodhound v0.1.3` observability plane (`v0.5.18`):** Wired `bloodhound` as the 15th distributed cluster process (`deploy/download-releases.sh`, `deploy/cluster-up.sh`), collecting live OTLP/HTTP traces (`OTEL_EXPORTER_OTLP_ENDPOINT`) from `bloodbal`, `bloodpact`, `b4`, `bloodrow`, `bloodkey`, and `bloodmist` realtime sidecar, scraping Prometheus `/metrics`, running synthetic monitors across every tier, archiving cold SQLite snapshots to `b4`, and serving the live read-only observability UI at `/observability` (linked directly from the Edge Console navbar) with `--demo-mode` write/admin route blocking
- [x] **Observability time-series SVG charts & reverse-proxy hardening (`v0.5.19`):** Pinned `bloodhound v0.1.4` (time-range picker `15m / 1h / 6h / 24h`, `/api/timeseries` HDR + Prometheus SVG line/area charts, non-blocking `Poll` `write_all_fd` preventing proxy response truncation, fixed `$$` JS interpolation bug & span attribute inspector, and `<- Console` back-link)

## Backlog
- [ ] **Phase 2: HTTP/3 & QUIC (`pkg/quic` / `pkg/http/h3`)** — on hold pending static AWS-LC `pkg/quic` archives; `bloodbal`'s decoupled `ConnSlot`/`H2Exchange` architecture is already designed to add an `H3Exchange` sibling without rewrites
