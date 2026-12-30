#!/usr/bin/env bash
# Download & SHA256-verify prebuilt GitHub Release binaries for all 6 Bloodmist distributed tiers:
#   bloodbal, bloodkey, petard, bloodpact, b4, bloodrow
#
# Eliminates the need to install the Blood compiler or compile 6 sibling repos on a VPS or CI runner.
#
# Usage:
#   ./deploy/download-releases.sh [OUT_DIR]
set -euo pipefail

OUT_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)/target/cluster-bins}"
mkdir -p "$OUT_DIR"

OS="$(uname -s)"
ARCH="$(uname -m)"
case "${OS}/${ARCH}" in
    Linux/x86_64)  TARGET="linux-x86_64" ;;
    Darwin/arm64)  TARGET="macos-arm64" ;;
    *)
        echo "error: unsupported release target ${OS}/${ARCH} (expected Linux/x86_64 or Darwin/arm64)" >&2
        exit 1
        ;;
esac

BLOODBAL_TAG="${BLOODBAL_TAG:-v0.4.3}"
BLOODKEY_TAG="${BLOODKEY_TAG:-v0.9.3}"
PETARD_TAG="${PETARD_TAG:-v0.3.12}"
BLOODPACT_TAG="${BLOODPACT_TAG:-v0.3.3}"
B4_TAG="${B4_TAG:-v0.3.4}"
BLOODROW_TAG="${BLOODROW_TAG:-v0.3.5}"

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

fetch_raw_bin() {
    local repo="$1" tag="$2" name="$3"
    local dst="${OUT_DIR}/${name}"
    local marker="${OUT_DIR}/.${name}.version"
    if [ -x "$dst" ] && [ -f "$marker" ] && [ "$(cat "$marker")" = "${tag}-${TARGET}" ]; then
        echo "  [cached] ${name} (${tag} ${TARGET})"
        return 0
    fi
    local base="https://github.com/mcroydon/${repo}/releases/download/${tag}"
    local asset="${name}-${TARGET}"
    local tmp
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    echo "  [fetch]  ${repo}@${tag} (${asset})..."
    curl -fsSL "${base}/${asset}" -o "${tmp}/${asset}"
    curl -fsSL "${base}/SHA256SUMS.txt" -o "${tmp}/SHA256SUMS.txt"
    local expected actual
    expected="$(awk -v f="$asset" '$2 == f || $2 == "*"f {print $1; exit}' "${tmp}/SHA256SUMS.txt")"
    if [ -z "$expected" ]; then
        echo "error: checksum entry for ${asset} not found in ${repo}@${tag} SHA256SUMS.txt" >&2
        return 1
    fi
    actual="$(sha256_file "${tmp}/${asset}")"
    if [ "$actual" != "$expected" ]; then
        echo "error: SHA256 mismatch for ${asset}: expected ${expected}, got ${actual}" >&2
        return 1
    fi
    mv "${tmp}/${asset}" "$dst"
    chmod +x "$dst"
    printf '%s' "${tag}-${TARGET}" > "$marker"
    echo "  [ok]     ${name} verified (${actual:0:12}...)"
}

fetch_tar_bin() {
    local repo="$1" tag="$2" name="$3"
    local dst="${OUT_DIR}/${name}"
    local marker="${OUT_DIR}/.${name}.version"
    if [ -x "$dst" ] && [ -f "$marker" ] && [ "$(cat "$marker")" = "${tag}-${TARGET}" ]; then
        echo "  [cached] ${name} (${tag} ${TARGET})"
        return 0
    fi
    local base="https://github.com/mcroydon/${repo}/releases/download/${tag}"
    local tarball="${name}-${tag}-${TARGET}.tar.gz"
    local tmp
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    echo "  [fetch]  ${repo}@${tag} (${tarball})..."
    curl -fsSL "${base}/${tarball}" -o "${tmp}/${tarball}"
    curl -fsSL "${base}/${tarball}.sha256" -o "${tmp}/${tarball}.sha256"
    local expected actual
    expected="$(awk '{print $1; exit}' "${tmp}/${tarball}.sha256")"
    actual="$(sha256_file "${tmp}/${tarball}")"
    if [ "$actual" != "$expected" ]; then
        echo "error: SHA256 mismatch for ${tarball}: expected ${expected}, got ${actual}" >&2
        return 1
    fi
    tar -xzf "${tmp}/${tarball}" -C "$tmp"
    if [ ! -f "${tmp}/${name}" ]; then
        echo "error: binary ${name} missing inside ${tarball}" >&2
        return 1
    fi
    mv "${tmp}/${name}" "$dst"
    chmod +x "$dst"
    printf '%s' "${tag}-${TARGET}" > "$marker"
    echo "  [ok]     ${name} verified (${actual:0:12}...)"
}

echo "==> Downloading & SHA256-verifying Bloodmist cluster release binaries (${TARGET}) into ${OUT_DIR}..."
fetch_raw_bin bloodbal  "$BLOODBAL_TAG"  bloodbal
fetch_raw_bin bloodkey  "$BLOODKEY_TAG"  bloodkey
fetch_raw_bin petard    "$PETARD_TAG"    petard
fetch_tar_bin bloodpact "$BLOODPACT_TAG" bloodpact
fetch_tar_bin b4        "$B4_TAG"        b4
fetch_tar_bin bloodrow  "$BLOODROW_TAG"  bloodrow

if [ "$OS" = "Darwin" ] && [ -x "${OUT_DIR}/petard" ]; then
    # Re-apply ad-hoc hypervisor entitlement on downloaded macOS binary if stripped by quarantine/copy
    if ! codesign -d --entitlements :- "${OUT_DIR}/petard" 2>/dev/null | grep -q "com.apple.security.hypervisor"; then
        ENT_TMP="$(mktemp)"
        cat > "$ENT_TMP" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.hypervisor</key><true/></dict></plist>
EOF
        codesign --sign - --entitlements "$ENT_TMP" --force "${OUT_DIR}/petard" >/dev/null 2>&1 || true
        rm -f "$ENT_TMP"
    fi
fi

echo "==> All 6 Bloodmist cluster binaries ready in ${OUT_DIR}."
