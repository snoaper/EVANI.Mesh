# E.Mesh on AMD graphics cards (the AMD path)

Status: **test**. Built and proven on an NVIDIA card through the very same portable code (numbers below); not yet run on
a real AMD card. `hardware_spec.json` says so (`gpu.amd.status: "test"`), so Evani.App can offer it with that said.

## Who gets it

Only a card on AMD's own Windows list for PyTorch on ROCm 7.2.1 (`gpu.amd.cards`, checked against AMD's compatibility
table for Radeon and Ryzen on Windows):

| Card | GPU |
|---|---|
| Radeon RX 9070, RX 9070 XT, AI PRO R9700 | gfx1201 |
| Radeon RX 9060 XT | gfx1200 |
| Radeon RX 7900 XTX, PRO W7900, PRO W7900 Dual Slot | gfx1100 |
| Radeon RX 7700 | gfx1101 |

- The name Windows reports is lower-cased, "amd", "(tm)", "(r)", "™", "®" and extra spaces are dropped, and it must then
  equal a listed name: an RX 7900 XT or RX 9070 GRE does not match (`gpu.amd_key`, `gpu.amd_listed`).
- The 8 GB floor stays. Every listed card has 8 GB or more, so WMI's capped 4 GB figure is enough for a listed card
  (it gets the smallest tier).
- An NVIDIA card big enough always wins (the NVIDIA path is unchanged). A listed AMD card wins over an NVIDIA card that
  is too small.
- The driver needs to be AMD Software: Adrenalin Edition 26.2.2 or newer (AMD's own requirement for this PyTorch). E.Mesh
  doesn't read AMD's driver version (Windows records it in another numbering): the requirements table shows it as
  "not checked" with those words, and setup's last check (a real PyTorch import that must see the card) catches an old one.
- `hardware.check()` gives `backend: "rocm"` and `python: "3.12"`; `gpu.choose()` gives `backend: "rocm"`; setup writes
  `"backend": "rocm"` into `emesh.local.json`, and everything after reads it from there.

`hardware_spec.json` keeps `gpu.make_vendor: "NVIDIA"` for older Evani.Apps (they simply don't offer making models on
AMD); newer ones read `gpu.make_vendors` and `gpu.amd`.

## What setup installs (and what it doesn't)

Everything is still pinned, hashed and binary-only (`SAFE_INSTALL`): nothing is built from source on the PC.

1. **Python 3.12** (AMD's PyTorch for Windows is built for it): `setup/hwcheck.py --python` prints the version and
   `emesh.cmd` and the launcher make the `.venv` with it; `setup.py` refuses any other.
2. **PyTorch for ROCm**: `setup/locks/torch-rocm.lock`, AMD's four wheels from
   `https://repo.radeon.com/rocm/windows/rocm-rel-7.2.1/` (torch 2.9.1, torchvision 0.24.1, rocm-sdk-core and
   rocm-sdk-libraries-custom 7.2.1), each by its direct address and SHA-256, installed with `--no-index`. No torchaudio,
   xformers or triton.
3. **AMD's rocm loader**: PyTorch for ROCm imports `rocm_sdk`, which AMD publishes only as a 16 KB source archive. Setup
   downloads it (pinned SHA-256 `ROCM_SDIST_SHA256`), and `setup/rocm_wheel.py` copies its four Python files, PKG-INFO
   and entry points out of the archive (nothing unpacked, its `setup.py` and tests never run) into a wheel packed the same
   way everywhere: names sorted, every date 1980-01-01, stored, RECORD last. That wheel must match `ROCM_WHEEL_SHA256`
   before it is installed like any other.
4. **The PyPI packages**: `setup/locks/requirements-rocm.lock` = `requirements.lock`'s set without triton-windows, plus
   fast-simplification 0.2.0 and xatlas 0.0.11 (both MIT), all for Python 3.12, same versions as the NVIDIA path.
5. **Of the TRELLIS.2 build's wheels only utils3d.** nvdiffrast, nvdiffrec_render, cumesh, flex_gemm and o_voxel's
   compiled wheel are never installed.
6. **Weights**: the same TRELLIS.2 and DINOv3 files; **BiRefNet** (ZhengPeng7, MIT) at a pinned Hugging Face commit in
   place of RMBG-2.0, which is never downloaded. `weights_manifest.json` has an `"amd"` section (BiRefNet's files and
   `"without_zips": ["RMBG-2.0"]`); `weights.entries(backend="rocm")` is that list, and every file is hashed after the
   download, before first use, and BiRefNet's code files before every load (it runs with `trust_remote_code`).
7. **The last check** (`VERIFY_ROCM`) puts the portable kernels in place, imports TRELLIS.2 and o_voxel, and needs
   `torch.version.hip` and a card PyTorch can use. Only then is `setup_done` written true.

## The portable kernels (`backend/emesh/portable/`)

TRELLIS.2 and its post-processing call four packages built for NVIDIA cards only. On the AMD path E.Mesh puts its own
stand-ins in `sys.modules` under the same names before TRELLIS.2 is imported (`portable.install()`), so TRELLIS.2's
pinned code and `o_voxel.postprocess.to_glb` run unchanged. Everything is plain PyTorch (any device) plus the two MIT CPU
libraries above. No HIP build, no community wheels.

| Native package | Stand-in | Why this way |
|---|---|---|
| nvdiffrast | `raster.py`: rasterize (clip space, depth test, chunked), interpolate, texture (linear); antialias is a pass-through | Only these calls are used (the UV bake in `to_glb` and `projection.py`); nvdiffrec_render is dropped (preview renders only) |
| flex_gemm | `sparse.py` + `hashgrid.py`: the submanifold neighbour map and grid_sample_3d | Its CUDA module is only hashmap/neighbour-map kernels, and EXPLICIT_GEMM was already the algorithm in use |
| o_voxel's `_C` | `voxel_c.py`: hashmap insert/lookup (sorted keys + searchsorted); o_voxel's Python source runs on top | Inference needs only those |
| cumesh (incl. cubvh) | `meshops.py` + `closest.py`: remesh_narrow_band_dc, clean-up, closest point (exact, grid-accelerated); simplify by fast-simplification, UV unwrap by xatlas | A HIP build of CuMesh would bring back cubvh's licence question and a build to maintain; the CPU libraries are MIT and good enough |

Attention: `ATTN_BACKEND=sdpa` and `SPARSE_ATTN_BACKEND=sdpa`. Every flow model E.Mesh uses has `attn_mode: "full"`
(sparse_structure_flow and structured_latent_flow); the decoders are convolution only. No windowed or swin attention.

**Weight streaming** (`streaming.py`, on by default on the AMD path; `EMESH_STREAM=1/0` overrides): the models are built
with their weights on PyTorch's `meta` device; each weight is read from its `.safetensors` file straight onto the card when
a stage moves the model there, and dropped (not copied to RAM) when the stage moves it back. About 8 GB less system
memory; the card still holds one stage at a time.

**Choosing the path**: `EMESH_KERNELS=portable` always, `EMESH_KERNELS=native` never, otherwise when `emesh.local.json`
says `backend: rocm` or PyTorch was built for ROCm. The switch is how it is tested on an NVIDIA card.

## Proven on an NVIDIA card (RTX 4060 Ti 8 GB, December 2026)

Kernel by kernel, against the native CUDA kernels:

- Rasteriser vs nvdiffrast: random perspective triangles 256x320: coverage and triangle ids 100% equal, barycentrics
  within 3.3e-6, depth 4e-6; edge-aligned grids bit-exact; 60k tiny UV triangles at 1024²: ids 99.997% equal,
  barycentric p99.9 1.2e-7 (the rest only on the picture border, which a UV bake never has).
- Sparse convolution neighbour maps and the voxel hashmap: identical; trilinear grid_sample within 2.4e-7.
- Closest point vs cuBVH: distances within 7e-8.
- Remesh at 512: the same vertex and face counts as cumesh (26 s against 0.1 s); simplify 5.5 s (0.9 s natively);
  UV unwrap 13.9 s (8.9 s).

Whole generations, the same picture and seed, the AMD-style path (`EMESH_KERNELS=portable`: portable kernels, BiRefNet,
streaming) against the normal path (pictures in `.evani/shots/emesh-amd/`):

| Quality | Time AMD-style / normal | Peak card memory | Surface distance (mean / p99 / max, % of size) | Silhouette overlap | Colour difference |
|---|---|---|---|---|---|
| Fast (512) | 92 s / 278 s | 2.9 / 2.7 GB | 0.078 / 0.19 / 0.32 | 99.8-100% | under 1/255 |
| Standard (1024 cascade) | 137 s / 230 s | 3.4 / 2.7 GB | 0.081 / 0.20 / 0.33 | 99.96-100% | under 0.3/255 |

(Times on a shared, busy PC; the normal path's included reading the weights into memory.) Starting from a picture with
a background, the two background removers cut the picture 2 pixels differently, which changes the sample as any
different picture would: the shapes still agree within 2.4% of the model's size, with silhouettes 93-95% the same.

## What only a real AMD card can prove

- That AMD's wheels install and import on Windows with the Adrenalin 26.2.2 driver, and `torch.cuda.is_available()`.
- Speed and memory on gfx1100/1101/1200/1201 (PyTorch's sdpa on ROCm, the chunked rasteriser, the sparse convolutions).
- Any ROCm-specific numerical difference (half precision, atomics in `index_add_`/`scatter`).
- How the card's name reads in the registry on those drivers (the match rule above).

## Moving a pin (the AMD path)

- **PyTorch for ROCm**: edit `setup/locks/torch-rocm.in` (AMD's addresses), then hash each file by streaming it from
  AMD's site without installing it (AMD publishes no hashes), and write `torch-rocm.lock` with one `--hash` per line.
- **The rocm loader**: download `rocm-<version>.tar.gz` from the same folder, check and set `ROCM_SDIST_SHA256`, run
  `python setup/rocm_wheel.py <archive> <empty folder>` twice and set `ROCM_WHEEL_SHA256` to the (identical) result.
- **PyPI packages**: edit `setup/locks/requirements-rocm.in`, then
  `uv pip compile setup\locks\requirements-rocm.in -o setup\locks\requirements-rocm.lock --generate-hashes --no-deps --python-version 3.12 --python-platform x86_64-pc-windows-msvc --index-url https://pypi.org/simple --no-header --only-binary :all:`
- **BiRefNet**: change `AMD_HF_REVISIONS` / `AMD_HF_FILES` in `pins.py`, then
  `.venv\Scripts\python.exe -I setup\make_weights_manifest.py --work <empty folder> --amd-only` (only the `"amd"` section
  changes).
- The NVIDIA locks (`torch.lock`, `requirements.lock`) are never touched by any of this (`tests/test_amd_path.py` checks
  them byte for byte).

## Testing it on an NVIDIA card

Put fast-simplification and xatlas on `PYTHONPATH` (they are not in the NVIDIA lock), a BiRefNet snapshot in the weights
folder, and run the worker with `EMESH_KERNELS=portable`. `tests/test_amd_path.py` covers the gate (fake AMD readings),
the locks, the repack and setup's order with faked installers.
