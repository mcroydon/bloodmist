# Bloodmist Distributed Deployment Blueprint

Run the full **14-process Peer mTLS 1.3 distributed cluster** locally or deploy an ephemeral, hardened public demo on a `/dev/kvm`-enabled Linux host.

## Topology (`deploy/cluster-up.sh`)

- **1× `bloodbal`** (`:8080` edge / `:8090` admin): path-routed front-door reverse proxy (`/` → `petard`, `/r2/*` → `b4`, `/sql/*` + `/client/v4/*` → `bloodrow`)
- **1× `petard`** (`--workers 4` over Unix socket): hardware-isolated HVF/KVM microVMs with `--kv-backend`, `--r2-backend`, and `--sql-backend`
- **1× `bloodkey`**: Valkey-compatible KV & Streams store
- **3× `bloodpact`**: Multi-VSR + PAR consensus quorum over **Peer mTLS 1.3**
- **6× `b4 node` + 1× `b4 server`**: 4+2 Cauchy Reed-Solomon erasure-coded S3/R2 object store over **Peer mTLS 1.3**
- **2× `bloodrow`**: HRW-sharded serverless SQLite 3 with `bloodpact` CAS fencing, `b4` PITR snapshots, WAL-frame replication, and `--d1-compat`

## 1. Local Multi-Node Launch & End-to-End Smoke Test

```sh
# Automated end-to-end smoke check using SHA256-verified GitHub Release binaries
# (starts all 14 processes, verifies bloodpact txn + b4 --meta-sqlite + KV + R2 + SQL + D1 + Lua + SHA-256, cleans up)
./deploy/cluster-up.sh --download-releases --smoke

# Or use locally built sibling binaries (../bloodbal, ../petard, ../bloodkey, ../b4, ../bloodpact, ../bloodrow)
./deploy/cluster-up.sh --smoke

# Or keep the live 14-process cluster running on http://127.0.0.1:18080/
./deploy/cluster-up.sh --download-releases
```

For single-binary public demos, pass `--demo-mode` to enforce safe public guardrails (256 KiB request body cap, 120 RPM default rate limit, 8 MiB SQLite DB quota, 2s SQL query timeout, and live deploy disabled unless `--admin-token` is set):

```sh
./target/bloodmist --config config/workers.toml --port 8080 --d1-compat --demo-mode
```

## 2. Live Public Demo on Hetzner Cloud (Nested KVM) or Bare Metal

> **Important:** Petard requires real hardware virtualization (`/dev/kvm` on Linux x86_64/ARM64 or Apple Silicon HVF). Avoid AWS Lightsail, DigitalOcean Droplets, and Fly.io (which do not expose `/dev/kvm`). Hetzner Cloud x86_64 (`CX32` / `CPX31`, ~€7–15/mo) and Hetzner Auction / OVH Eco bare metal expose `/dev/kvm` cleanly.

```sh
# Provision an Ubuntu 24.04 server with cloud-init (mounts 2 GiB tmpfs + nightly 04:00 UTC reset + UFW lockdown)
hcloud server create \
  --name bloodmist-demo \
  --type cpx31 \
  --image ubuntu-24.04 \
  --ssh-key your-key \
  --user-data-from-file deploy/cloud-init-hetzner.yml
```

Once provisioned, expose `127.0.0.1:8080` cleanly behind **Cloudflare Tunnel** (free DDoS + edge TLS + WAF) or **Tailscale Funnel** without opening port 80/443 on the host:

```sh
# Option A: Cloudflare Tunnel (quick ephemeral URL or named tunnel)
cloudflared tunnel --url http://127.0.0.1:8080

# Option B: Tailscale Funnel
tailscale funnel 8080
```
