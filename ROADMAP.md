# Bloodmist Roadmap

**Bloodmist** is a self-hosted, Cloudflare Workers-style edge platform in 100% pure Blood — uniting `bloodbal`, `petard`, `bloodkey`, and `blood-web`.

## v0.1.0 — 4-Layer Pure-Blood Edge Stack ✅ (Current)
- [x] Full 4-layer stack: `bloodbal` (HTTP/1.1 reverse proxy) → Unix domain socket → `petard` (`--workers 4` HVF/KVM microVM pool) → `bloodkey` (RESP2 KV with per-app namespace isolation)
- [x] Native `anomalyco/blood-web` zero-import Cloudflare Worker (`edge_router.wasm`) + SSR HTML + interactive `wasm32` Edge Console island (`console_island.wasm`) + Tier 0 zero-JS pages
- [x] Polyglot hardware-isolated microservices: Blood-to-Wasm JSON APIs (`api_counter`, `shortener` 201/302), isolated Lua microservice (`lua_echo`), and bare-metal native C microVM (`sha256`)
- [x] Automated 12-probe end-to-end verification suite (`tools/e2e_probe.py`)

## v0.2.0 — Direct Blood-to-Blood Embedding (Zero Inter-Tier Sockets!)
Eliminate the Unix-socket + HTTP-reparse hop between `bloodbal` ↔ `petard` and the TCP + RESP2 hop between `petard` ↔ `bloodkey`:
- [ ] **Single-binary Bloodmist host:** import `bloodbal` (`pkg/h1` + `pkg/proxy`), `petard` (`pkg/petard` + `pkg/daemon`), and `bloodkey` (`pkg/store`) directly as Blood packages in one binary — dispatching parsed HTTP requests straight into `petard` via in-memory Blood structs (zero HTTP re-serialization) and invoking `bloodkey`'s KV/cache directly via a Blood service/effect (zero RESP2/TCP overhead)
- [ ] **Linux `/dev/kvm` in-process multi-VM pool:** create `N` independent hardware VMs (`KVM_CREATE_VM`) directly inside the single `bloodmist` process
- [ ] **macOS Apple Silicon HVF zero-copy shared-memory IPC:** because macOS `Hypervisor.framework` enforces one `hv_vm_create()` per OS process, replace HTTP-over-Unix-socket between the `bloodbal` front door and child HVF worker processes with a lock-free `mmap` shared-memory ring buffer + kqueue/pipe wakeup (preserving double OS + hardware isolation with zero HTTP re-parsing)

## v0.3.0 — Developer Experience, Event Triggers & Production Edge
- [ ] **`bloodmist dev`:** single-command hot-reload dev server rebuilding changed `.blood` workers, `blood-web` islands/SSG, and `.lua` scripts automatically
- [ ] **`bloodmist deploy` / live worker registry:** zero-downtime hot-swapping of workers via `POST /v1/apps`
- [ ] **Cron & `bloodkey` Stream triggers:** run workers on schedules or Redis/Valkey Stream events alongside HTTP requests
- [ ] **TLS termination & edge rate-limiting:** direct `bloodkey`-backed rate-limiting inside `bloodbal` + HTTPS listener support
