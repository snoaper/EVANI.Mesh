#!/usr/bin/env bash
set -euo pipefail

# 1. Ensure WASM target is installed
rustup target add wasm32-unknown-unknown

# 2. Convert Meshy.ai GLB -> deterministic Rust module + raw buffers
cargo run --manifest-path meshy2wasm/Cargo.toml --release -- ./meshy_model.glb ./wasm_asset/src/generated

# 3. Compile standalone .wasm binary
cargo build --manifest-path wasm_asset/Cargo.toml --target wasm32-unknown-unknown --release

# 4. Copy .wasm next to index.html and start local web server
cp ./wasm_asset/target/wasm32-unknown-unknown/release/wasm_asset.wasm ./web/wasm_asset.wasm
python3 -m http.server 8080 --directory ./web
