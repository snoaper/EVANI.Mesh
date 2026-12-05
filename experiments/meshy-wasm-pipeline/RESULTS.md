# Meshy → WASM pipeline: does it make a 100% identical copy?

The owner's pasted project (v1 and the later v0.2) was built and tested against the original `.glb` files.

**Short answer.** The **data** that goes into the `.wasm` is an exact copy of the model: every triangle
(position, normal, UV, skin joints/weights), every material value, every node, the skeleton and every
animation keyframe match the original bit for bit, and the textures are byte-identical. v0.2's meshopt
compression is lossless. What is **not** identical:

1. **The picture.** The viewer uses its own home-made lighting (a fake studio sky plus one light), so a model
   looks clearly darker than in a standard three.js view with a neutral environment (average brightness 93 vs
   138 on the robot). Shape and pose agree (98–99% outline overlap).
2. **Animation timing on some files.** Each animation channel loops on its own last keyframe, not on the clip's
   length. Real Meshy clips don't trigger it (all 423 library clips end every channel together), but a clip
   whose channels end at different times drifts (pose error up to 0.39 on a test copy).
3. **Models without tangents** (the robot, the ship) are cut into loose triangles: 3.7× the vertices, and the
   LODs then can't shrink at all (NEAR/MID/FAR = FULL). A `.wasm` file gets very large (ship: 292 MB in v1).
4. **Texture decoding** with the pasted `createImageBitmap` call changes some pixels of textures with
   transparency (ship: 156 of 20,000 sampled texels changed by up to 129/255).

`v1/` and `v02/` are the pasted code with only paste repairs and compile fixes. `v02-fixed/` adds fixes for
the bugs the tests proved, plus the audit points the owner forwarded. `as-pasted/` holds the code exactly as
extracted from the chat.

## Paste repairs (chat formatting damage, before any build)

| file | repair |
|---|---|
| main.rs (v1, v0.2) | lost generics: `Vec<Option>`→`Vec<Option<usize>>`; `Vec` → `Vec<usize>` (children, skin joints), `Vec<f32>` (timestamps, outputs); `NodeDef` `Option` ×3 → `Option<usize>` |
| main.rs (v0.2) | also `Vec`→`Vec<Vertex>`, `Box`→`Box<dyn std::error::Error>`, `size_of::()`→`size_of::<Vertex>()` |
| main.rs (v1, v0.2) | LOD file names lost their underscores to italics: `m{mesh}p{prim}{lod}` → `m{mesh}_p{prim}_{lod}` |
| index.html (v1, v0.2) | stats line lost its backticks (template string restored); missing `</script></body></html>` added (without it the browser never runs the script) |
| index.html (v0.2) | fallback material literal had empty values: `[1,1,1,1]`, `[0,0,0]`, wrap `[10497,10497]` ×4 filled in |
| build.sh (v0.2) | `# 1./2./3.` comment lines had lost their `#` |
| all | "Use code with caution." lines from the chat removed |

## Compile fixes (as built, one line each)

| # | version | error | fix |
|---|---|---|---|
| C1 | v1, v0.2 | `mat.emissive_strength()` not found | gltf feature `KHR_materials_emissive_strength` |
| C2 | v1, v0.2 | meshopt 0.7 needs `Vertex: Default` | `#[derive(Default)]` on the converter's `Vertex` |
| C3 | v1, v0.2 | `#![allow]` inner attribute not allowed inside `include!` | attribute moved onto `mod generated` in lib.rs |
| C4 | v0.2 | meshopt C++ needs clang for wasm32 | Visual Studio's bundled clang 22 + llvm-ar (`.cargo/config.toml`, PATH) — nothing installed |
| C5 | v0.2 | meshopt 0.7.0's own wasm `math.h` lacks floorf/ceilf/log2f/frexpf/ldexpf/... | `wasm_math_shim.h` maps them to clang builtins (CFLAGS) |
| C6 | v0.2 | `decode_vertex_buffer` / `decode_index_buffer` called with signatures meshopt 0.7 doesn't have | real API `(encoded, count) -> Vec<T>`; generated `Vertex` gets `Default` |

## Results

| | v1 | v0.2 | v0.2 fixed |
|---|---|---|---|
| robot `.wasm` | 107.1 MB | 31.7 MB | 20.3 MB |
| ship `.wasm` (61 MB glb) | 291.9 MB | 141.9 MB | 68.7 MB (42 MB = textures) |
| Meshy character `.wasm` | 2.5 MB | 1.58 MB | 1.54 MB |
| converter time (robot / ship) | 4.1 s / 1.7 s | 4.3 s / 3.4 s | 0.9 s / 1.4 s |
| `.wasm` build after conversion | 2–6 s | 2–3 s | 1.5–11 s |
| viewer load (robot, headless Chrome, RTX 4060 Ti) | — | 0.93 s | — |
| full-LOD decode in wasm (robot) | n/a | 105–270 ms (57 MB) | 61 ms (15 MB) |
| robot vertices (orig 160,475) | 594,169 | 594,169 | 160,475 |
| robot triangles identical to original | 198,067 / 198,067 | 198,067 / 198,067 | 198,067 / 198,067 |
| robot LOD triangles FULL/NEAR/MID/FAR | 198,067 ×4 | 198,067 ×4 | 198,067 / 39,607 / 31,119 / 30,961 |
| ship LOD triangles | 494,998 / 494,996 ×3 | same as v1 | 494,998 / 98,994 / 71,656 / 71,616 |
| Meshy character LODs (has tangents) | 20,000 / 4,000 / 1,200 / 362 | 20,000 / 4,000 / 1,200 / 356 | same as v0.2 |
| textures byte-identical (SHA-256) | 6/6 | 6/6 | 6/6 |
| materials, nodes, skin, keyframes | exact | exact | exact |
| posed skeleton vs glTF spec (real clips) | ≤ 8.5e-7 | ≤ 8.5e-7 | ≤ 8.5e-7 |
| drift test (channel cut to 0.5 s of 1.1 s) | error up to 0.39 | error up to 0.39 | ≤ 8e-7 |
| texture decode, ship alpha texture | 156/20,000 texels changed | same | 0 changed |
| outline overlap with three.js (robot) | 0.978–0.982 | 0.988–0.989 | 0.988–0.989 |
| brightness WASM vs three.js (robot) | 93 vs 138 | 93 vs 138 | 92 vs 138 |

## Bugs proven by tests (fixed in `v02-fixed/`)

- **B1 animation drift**: per-channel loop length → clip length; channels hold their last key (drift test above).
- **B2 tangent-less models split into loose triangles** → tangents accumulated per shared vertex; vertex
  count and topology stay as the source; LODs work (robot and ship tables above).
- **B6 decode errors ignored** (`let _`) → `decode_lod` returns a status, the page stops on failure.
- **B7 texture decode** → `createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' })`.

## Checked, not triggered by these models (fixed anyway where the audit asked)

- **B4 SCENE_AABB ignores node transforms/skinning**: true in code; the robot and Meshy character come out the
  same (Meshy compensates its 0.01 root scale inside the skeleton). Fixed build computes it in world space.
- **B8 black emissive fallback**: glTF says a missing emissive texture counts as white; none of the test models
  has emissiveFactor without a texture. Fixed.
- Audit: SRGB8_ALPHA8 textures + exact sRGB output, opaque/mask before blend with depthMask(false),
  leak-free FBO resize with RGBA8 fallback, one scene update per frame, joint matrices per skin,
  SCENE_ROOTS from the default scene, Vec-sized node/joint state. All in `v02-fixed/`.

## Not changed (owner's call)

- **Bloom catches lit highlights**: with emission switched off, v0.2's bloom still brightens 988 of 1,188
  pixels it touches (shoulder pads, headphone rims). Making it emissive-only needs a second render target
  and changes the look.
- **LockBorder vs None**: the robot has only 7 truly open edges; both options give the same counts. The
  limit was the triangle splitting (B2). Even welded, MID/FAR stop near 15.7% (texture seams and error caps),
  and simplifying by position only smears textures at MID/FAR (see `v02-fixed_lods.png`).
- **Lighting**: the viewer's home-made environment is the main reason pictures differ from three.js.

Pictures: `.evani/shots/meshy-wasm/robot/*_compare.png`, `*_lods.png`, `v02_bloom_*.png`, `ship/`.
Numbers: `results/*.json`. Tools: `tools/` (`check_data.py` independent GLB reader + checker,
`dump_wasm.mjs`, `shoot.mjs` headless harness, `compare_shots.py`, `make_drift_glb.py`, `lodprobe/`).
