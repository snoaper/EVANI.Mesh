#!/usr/bin/env bash
# Convert one model with one pipeline version, build its .wasm, dump what the .wasm serves and check it
# against the original. Prints converter time, build time and .wasm size.
# usage: tools/run_model.sh <v1|v02|v02-fixed> <model name (file in .evani/tmp/meshy-wasm/models, no .glb)> [pose samples json]
set -euo pipefail
ver="$1"; model="$2"; samples="${3:-[[99,0],[0,0.5],[0,1.7]]}"
root="$(cd "$(dirname "$0")/.." && pwd)"
T="$root/../../.evani/tmp/meshy-wasm"
export PATH="/c/Program Files/Microsoft Visual Studio/18/Community/VC/Tools/Llvm/x64/bin:$PATH"
case "$ver" in
  v1) conv="$root/v1/meshy2wasm/target/release/meshy2wasm.exe"; kind=v1 ;;
  v02) conv="$root/v02/meshy2wasm/target/release/meshy2wasm.exe"; kind=v02 ;;
  v02-fixed) conv="$root/v02/meshy2wasm/target-fixed/release/meshy2wasm.exe"; kind=v02 ;;
esac
cd "$root/$ver"
rm -rf wasm_asset/src/generated
s0=$(date +%s.%N)
"$conv" "$T/models/$model.glb" ./wasm_asset/src/generated > /dev/null
s1=$(date +%s.%N)
node "C:/Users/ChrisPearson/AppData/Roaming/Evani.App/tools/run-low.mjs" cargo build --manifest-path wasm_asset/Cargo.toml --target wasm32-unknown-unknown --release -j 4 2>&1 | grep -E "^error|Finished" || true
s2=$(date +%s.%N)
w="$T/wasm/${ver}_${model}.wasm"
cp wasm_asset/target/wasm32-unknown-unknown/release/wasm_asset.wasm "$w"
gen_mb=$(du -sm wasm_asset/src/generated | cut -f1)
node --max-old-space-size=6144 "$root/tools/dump_wasm.mjs" "$w" "$T/dump/${model}_${ver}" "$samples" 0 > /dev/null
py "$root/tools/check_data.py" "$T/models/$model.glb" "$T/dump/${model}_${ver}" wasm_asset/src/generated "$kind" "$root/results/${model}_${ver}_data.json" > /dev/null
py -c "import sys; a=list(map(float, sys.argv[3:6])); print('== %s %s: convert %.1fs, wasm build %.1fs, wasm %s bytes, generated folder %s MB' % (sys.argv[1], sys.argv[2], a[1]-a[0], a[2]-a[1], sys.argv[6], sys.argv[7]))" \
  "$ver" "$model" "$s0" "$s1" "$s2" "$(stat -c %s "$w")" "$gen_mb"
py "$root/tools/summary.py" "$root/results/${model}_${ver}_data.json"
