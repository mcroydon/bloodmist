#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

BLOOD_BIN="${BLOOD_BIN:-$(command -v blood || echo "$HOME/.blood/bin/blood")}"

# Auto-detect wasm32-capable Clang & wasm-ld on macOS (Homebrew LLVM + rust-lld fallback) or Linux
if [ "$(uname -s)" = "Darwin" ]; then
    if [ -x /opt/homebrew/opt/llvm/bin/clang ]; then
        export PATH="/opt/homebrew/opt/llvm/bin:$PATH"
        export CC="/opt/homebrew/opt/llvm/bin/clang"
    fi
    if ! command -v wasm-ld >/dev/null 2>&1; then
        RUST_LLD="$(find "$HOME/.rustup/toolchains" -name rust-lld 2>/dev/null | head -n 1 || true)"
        if [ -n "$RUST_LLD" ]; then
            mkdir -p /tmp/bloodmist-wasm-ld
            ln -sf "$RUST_LLD" /tmp/bloodmist-wasm-ld/wasm-ld
            export PATH="/tmp/bloodmist-wasm-ld:$PATH"
        fi
    fi
fi

mkdir -p target

echo "==> Locking & checking Bloodmist workspace..."
"$BLOOD_BIN" pkg lock
"$BLOOD_BIN" check --all-errors
"$BLOOD_BIN" lint

echo "==> Compiling blood-web interactive wasm32 island & browser sandbox engine..."
BLOOD_CPU=-mno-simd128 "$BLOOD_BIN" build console_island.root -o target/console_island.wasm --emit cdylib --target wasm32-unknown-unknown --opt z
BLOOD_CPU=-mno-simd128 "$BLOOD_BIN" build bloodmist_browser.bm_root -o target/bloodmist_browser.wasm --emit cdylib --target wasm32-unknown-unknown --opt z

echo "==> Building blood-web static assets & generating edge_router asset manifest -> target/dist/..."
"$BLOOD_BIN" build bloodmist_site.main -o target/site-builder
./target/site-builder target/dist

echo "==> Compiling Blood-to-Wasm backend workers (pure Wasm 1.0 MVP)..."
BLOOD_CPU=-mno-simd128 "$BLOOD_BIN" build edge_router.root -o target/edge_router.wasm --emit cdylib --target wasm32-unknown-unknown --opt z
BLOOD_CPU=-mno-simd128 "$BLOOD_BIN" build api_counter.handle -o target/api_counter.wasm --emit cdylib --target wasm32-unknown-unknown --opt z
BLOOD_CPU=-mno-simd128 "$BLOOD_BIN" build shortener.handle -o target/shortener.wasm --emit cdylib --target wasm32-unknown-unknown --opt z

echo "==> Building single-binary Direct Blood-to-Blood host -> target/bloodmist..."
"$BLOOD_BIN" build bloodmist.main --opt 3 --lto thin -o target/bloodmist
if [ "$(uname -s)" = "Darwin" ]; then
    codesign --sign - --entitlements scripts/entitlements.plist --force target/bloodmist
fi

echo "==> Built artifacts:"
ls -lh target/bloodmist target/*.wasm
