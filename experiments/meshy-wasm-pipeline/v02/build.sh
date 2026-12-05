#!/usr/bin/env bash
set -euo pipefail
rustup target add wasm32-unknown-unknown

# 1. Convert Meshy.ai GLB -> compressed meshopt buffers + full-spec Rust module

cargo run --manifest-path meshy2wasm/Cargo.toml --release -- ./meshy_model.glb ./wasm_asset/src/generated

# 2. Build standalone optimized .wasm binary

cargo build --manifest-path wasm_asset/Cargo.toml --target wasm32-unknown-unknown --release

# 3. Deploy to web/ and launch local server

cp ./wasm_asset/target/wasm32-unknown-unknown/release/wasm_asset.wasm ./web/wasm_asset.wasm
python3 -m http.server 8080 --directory ./web
