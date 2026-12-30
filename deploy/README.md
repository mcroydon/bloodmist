# Bloodmist Distributed Deployment Blueprint

Run the full **multi-node Peer mTLS 1.3 distributed cluster** locally or deploy a **defense-in-depth, zero-egress hardened public demo** on a `/dev/kvm`-enabled Linux host.

## Topology (`deploy/cluster-up.sh`)

- **1× `bloodbal`** (`:8080` edge / `:8090` admin): path-routed HTTP/1.1 + multiplexed HTTP/2 (`h2` ALPN & `h2c`) reverse proxy (`/` → `petard`, `/r2/*` → `b4`, `/sql/*` + `/client/v4/*` → `bloodrow`, `/consensus/*` → `bloodpact`, `/metrics` + `/do/*` + `/ws/*` + `/v1/*` → Durable Objects/realtime sidecar) with `256 KiB` body cap, `trusted_proxies` (`X-Forwarded-Proto: https` preservation behind `cloudflared`), and `--demo-mode` rate limiting + destructive-route blocking
- **1× `petard`** (`--workers 4` on Linux / `2` on macOS): hardware-isolated HVF/KVM microVMs with `--kv-backend`, `--r2-backend`, `--sql-backend`, and zero-capability `lua_playground`
- **1× `bloodkey`**: Valkey-compatible KV & Streams store
- **3× `bloodpact`**: Multi-VSR + PAR consensus quorum over **AWS-LC Ed25519 Peer mTLS 1.3**
- **6× `b4 node` + 1× `b4 server`**: 4+2 Cauchy Reed-Solomon erasure-coded S3/R2 object store over **AWS-LC Ed25519 Peer mTLS 1.3** (`--meta-sqlite`, AWS-LC SigV4, HTTP/2)
- **2× `bloodrow`**: HRW-sharded serverless SQLite 3 with `bloodpact` CAS fencing, `b4` PITR snapshots, WAL-frame replication, HTTP/2, and `--d1-compat` (in `--demo-mode`, `br1` runs `--readonly` as the public SQL/D1 replica while `br0` stays internal for microVM writes)
- **1× `bloodmist` realtime sidecar**: Durable Objects (`/do/*`), RFC 6455 WebSockets (`/ws/*`), and SSE streams

## 1. Local Multi-Node Launch & End-to-End Smoke Test

```sh
# Automated end-to-end smoke check using SHA256-verified GitHub Release binaries
./deploy/cluster-up.sh --download-releases --demo-mode --smoke

# Use pre-downloaded offline binaries (zero network calls at runtime)
./deploy/cluster-up.sh --bin-dir target/cluster-bins --demo-mode

# Single-binary public demo with safety guardrails (256 KiB body cap, 120 RPM, 8 MiB SQL quota)
./target/bloodmist --config config/workers.toml --port 8080 --d1-compat --demo-mode
```

## 2. Hardened Public Demo on Hetzner Cloud (Recommended: 3 Nested Isolation Layers)

> **Important:** Petard requires real hardware virtualization (`/dev/kvm` on Linux x86_64/ARM64 or Apple Silicon HVF). Hetzner Cloud x86_64 (`CPX31` / `CX32`, ~€7–15/mo) and OVH/Hetzner bare metal expose `/dev/kvm`. Avoid AWS Lightsail, DigitalOcean Droplets, and Fly.io (no `/dev/kvm`).

[cloud-init-hetzner.yml](cloud-init-hetzner.yml) provisions **3 nested isolation boundaries**:
1. **Disposable Cloud KVM VPS** — key-only SSH (`ssh_pwauth: false`), zero secrets/tokens on host, UFW inbound deny (only SSH `22/tcp`, zero HTTP/HTTPS ports exposed).
2. **Hardened `systemd` eBPF Sandbox (`bloodmist-cluster.service`)** — `IPAddressDeny=any` + `IPAddressAllow=localhost` (zero outbound internet egress even under full compromise!), `ProtectSystem=strict`, `/opt/blood` owned `root:root` read-only, `CapabilityBoundingSet=` (zero Linux caps), `DevicePolicy=closed` (`/dev/kvm` only), `MemoryDenyWriteExecute=yes`, seccomp `@system-service` filter, `noexec,nosuid,nodev` 2 GiB `tmpfs` state, and nightly 04:00 UTC wipe (`bloodmist-reset.timer`).
3. **Hardware KVM MicroVMs (`petard v0.3.12`)** — 7-hypercall TCB, W^X/NX, 64 KB guard pages, 0-capability Lua Playground (`50 ms` watchdog, `500K` step gas).

A separate unprivileged **`bloodmist-tunnel.service`** (`cloudflared`) is the only process with outbound internet access:

```sh
# Provision on Hetzner Cloud (~60-90s to live!)
hcloud server create \
  --name bloodmist-demo \
  --type cpx31 \
  --image ubuntu-24.04 \
  --ssh-key your-key \
  --user-data-from-file deploy/cloud-init-hetzner.yml

# Grab the ephemeral trycloudflare.com URL from the tunnel logs:
ssh root@<VPS_IP> "journalctl -u bloodmist-tunnel.service -n 30 --no-pager | grep trycloudflare"

# Verify the systemd sandbox score & zero-egress lockdown:
ssh root@<VPS_IP> "systemd-analyze security bloodmist-cluster.service | tail -n 5"

# Optional: switch to your own named Cloudflare Tunnel domain:
ssh root@<VPS_IP> "echo 'TUNNEL_TOKEN=<your-token>' > /etc/bloodmist/tunnel.env && chmod 600 /etc/bloodmist/tunnel.env && systemctl restart bloodmist-tunnel.service"
```

## 3. Optional Container Deployment (Docker / Podman + `/dev/kvm`)

If you prefer running inside an unprivileged container on top of a `/dev/kvm` host, [Dockerfile](Dockerfile) + [compose.yml](compose.yml) enforce `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, `devices: ["/dev/kvm:/dev/kvm"]`, and an `internal: true` zero-egress Docker network paired with a `cloudflared` sidecar:

```sh
TUNNEL_TOKEN=<your-token> docker compose -f deploy/compose.yml up -d --build
```
