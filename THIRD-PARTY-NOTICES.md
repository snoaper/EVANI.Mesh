# Third-party notices

E.Mesh's own code is licensed under the MIT License (see `LICENSE`). This file lists every third-party part
that E.Mesh downloads, vendors or bundles. None of these parts is covered by E.Mesh's licence: each keeps its own.

Sources of this list: `backend/emesh/pins.py` (every file setup downloads, pinned by SHA-256),
`backend/emesh/config.py` (the TRELLIS.2 commit, Blender), `setup/setup.py`, `setup/locks/*.lock` (every Python
package, installed with `--require-hashes`) and the licence report `.vibedeck/research/2026-12-09-e-mesh-third-party-licences-commercial-use-and-com.md`.
This is a plain reading of the licence files, not legal advice. Check each licence again before relying on it.

## Read this first: parts that are NOT for commercial use

**Until these are replaced, E.Mesh as installed is for non-commercial use only.** The installed set includes three parts
that may not be used commercially. Do not offer E.Mesh as installed as a paid product or service, and do not use its
output commercially, without the permission described in the right-hand column.

| Part | Where it comes from | Licence | What it forbids | How to clear it |
|---|---|---|---|---|
| **nvdiffrast** (NVIDIA) | Inside the TRELLIS.2 Windows build's wheel `nvdiffrast-0.4.0+spellcast3d.1-cp311-cp311-win_amd64.whl` (`TRELLIS2_WHEELS` in `pins.py`). E.Mesh's own `backend/emesh/projection.py` also imports it. | NVIDIA Source Code License | Section 3.3: the work "may be used or intended for use non-commercially", meaning "for research or evaluation purposes only". Only NVIDIA and its affiliates may use it commercially. Redistribution only under the same licence with its notices kept. | Replace it (a plain PyTorch/SciPy bake, or PyTorch3D, BSD-3), or get a commercial licence from NVIDIA Research Licensing. Source: https://github.com/NVlabs/nvdiffrast |
| **nvdiffrec** (NVIDIA) | The wheel `nvdiffrec_render-0.0.0-cp311-cp311-win_amd64.whl` (only preview renders use it) | NVIDIA Source Code License (same wording) | Same as above: research or evaluation only | Drop the wheel (test without it), or get an NVIDIA licence. Source: https://github.com/NVlabs/nvdiffrec |
| **RMBG-2.0** (BRIA AI) | `RMBG-2.0.zip` from the TRELLIS.2 Windows build's release, `EXTRA_MODELS` in `pins.py`. Cuts the background out of the input picture. It is loaded with `trust_remote_code`, so its hash pin is what makes that safe. | CC BY-NC 4.0 | Non-commercial use only; attribution required. | Swap to BiRefNet (MIT, https://huggingface.co/ZhengPeng7/BiRefNet), or get a BRIA licence. Source: https://huggingface.co/briaai/RMBG-2.0 |
| **Meshy animation clips** | Made by the owner on his own Meshy account (`library/animations/meshy/`, 423 two-legged clips so far). Kept out of git. | Meshy Terms of Service (section 3.1, as read in translation) | Usable only as part of the owner's own outputs. Not to be redistributed or handed to customers. Free-plan output is CC BY 4.0 and owned by Meshy. | Replace with CC0 clips (Quaternius Universal Animation Library 1 and 2, https://quaternius.com/packs/universalanimationlibrary.html) or E.Mesh's own generated gaits. |

## Parts with conditions (commercial use allowed)

### DINOv3 (Meta): DINOv3 License
- What: the vision model that reads the picture for TRELLIS.2. Downloaded as `dinov3.zip` from the TRELLIS.2 Windows build's release (or its SourceForge mirror), `EXTRA_MODELS` in `pins.py`. It is a third-party mirror, not Meta's own download.
- Licence: Meta's DINOv3 License (custom), https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md
- Conditions:
  - **Ship the agreement.** Give a copy of the DINOv3 License with anything you distribute that contains DINOv3. A copy of the licence text must go with it (the copy that comes in `dinov3.zip` or Meta's `LICENSE.md` at the link above).
  - **Follow the acceptable-use rules.** No use for ITAR, military or warfare, nuclear, espionage or weapons.
  - Follow trade-control law. No reverse engineering.
  - Meta may end the licence if you breach it; you must then delete the files.
  - California law applies.
- The licence has no non-commercial limit and no user-count clause.

### Blender 4.5.17 (GPL-3.0-or-later)
- What: downloaded as the portable zip from https://download.blender.org/release/Blender4.5/ (address in `config.py`, SHA-256 in `pins.py`), into `vendor/blender`. It runs headless as a separate program for rigging, skinning, animation and FBX export.
- Licence: GPL-3.0-or-later, https://www.blender.org/about/license/
- Conditions: the files Blender makes are the user's own. If you ship Blender itself, you must follow the GPL (licence text, source offer). The Blender scripts in `backend/emesh/blender/` run inside Blender and must stay GPL-compatible. MIT is compatible with GPL-3.0.

### Python packages with copyleft licences (installed on the user's PC; E.Mesh does not ship them)
- **plyfile 1.1.3**: GPL-3.0-or-later.
- **easydict 1.13**: LGPL-3.0.
- Condition: they are installed from PyPI onto the user's PC by `setup/locks/requirements.lock` and used by TRELLIS.2's own code, not by E.Mesh's. Bundling them into an installer or image would bring GPL/LGPL duties (licence text, source offer, relinking for LGPL).

### imageio-ffmpeg 0.6.0
- BSD-2-Clause wrapper that carries an ffmpeg program (its own licence terms, LGPL/GPL by build). Fine while E.Mesh does not ship it. Drop it if you bundle.

### CUDA libraries inside PyTorch
- The `torch`, `torchvision` and `torchaudio` 2.8.0+cu128 wheels (from https://download.pytorch.org/whl/cu128) carry NVIDIA CUDA runtime libraries under NVIDIA's own terms, https://docs.nvidia.com/cuda/eula/. Not re-read for this list. Redistribution rules apply if you ship them.

### RTMPose-m and its training data
- Code and ONNX file: Apache-2.0 (OpenMMLab mmpose), https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose. Downloaded from `download.openmmlab.com` (address and hash `RTMPOSE_URL` and `RTMPOSE_SHA256` in `pins.py`). Keep the Apache-2.0 notice.
- The terms of the pose datasets behind the weights were not confirmed (low risk).

## Parts under permissive licences

Keep each part's copyright and licence notice when you redistribute it.

| Part | What E.Mesh uses it for | Licence | Link |
|---|---|---|---|
| TRELLIS.2-4B weights (Microsoft) | Picture to 3D shape and PBR texture. Pinned Hugging Face commit in `HF_REVISIONS`. | MIT | https://huggingface.co/microsoft/TRELLIS.2-4B |
| TRELLIS-image-large weights (Microsoft) | Sparse-structure decoder. Pinned Hugging Face commit in `HF_REVISIONS`. | MIT | https://huggingface.co/microsoft/TRELLIS-image-large |
| TRELLIS.2 Windows build (IgorAherne / StableProjectorz), at the git commit `TRELLIS2_COMMIT` in `config.py` | Windows build of TRELLIS.2, low-memory mode. Fetched into `vendor/trellis2` (its own `LICENSE` is kept there). Copyright (c) Microsoft Corporation for the upstream code. | MIT | https://github.com/IgorAherne/TRELLIS.2-stableprojectorz |
| Wheels from that build: cumesh, flex_gemm, o_voxel, utils3d | Mesh clean-up, sparse kernels, voxel post-processing | MIT | same build |
| uv 0.11.23 (Astral) | Makes the `.venv` and brings Python 3.11 (`UV_URL` in `pins.py`, `setup/get-uv.ps1`) | MIT or Apache-2.0 | https://github.com/astral-sh/uv |
| Python 3.11 (fetched by uv) | The runtime | PSF License | https://docs.python.org/3/license.html |
| torch, torchvision, torchaudio | Model runtime | BSD-3-Clause (plus the CUDA note above) | https://pytorch.org |
| xformers 0.0.32.post2 | Attention kernels | BSD-3-Clause | https://github.com/facebookresearch/xformers |
| triton-windows 3.4.0.post21 | GPU kernels | MIT | https://github.com/woct0rdho/triton-windows |
| CoACD (Sarah Weiii) | Optional source of convex pieces in `backend/emesh/codegen/parts.py`. Not installed by setup; used only if present. | MIT | https://github.com/SarahWeiii/CoACD. **Its licence text is kept in `backend/emesh/codegen/LICENSE-COACD.txt`.** |
| three.js 0.187 | The 3D viewer, bundled into `web/dist/emesh.js` | MIT | https://threejs.org. **Its full MIT notice is in `web/dist/LICENSE-THREE.txt`** (esbuild's own extract is `web/dist/emesh.js.LEGAL.txt`). |
| esbuild 0.28.2 | Builds the viewer bundle. Build tool only; not shipped. | MIT | https://github.com/evanw/esbuild |

## Other Python packages (pinned in `setup/locks/requirements.lock`)

setup installs about 90 further packages from PyPI, each pinned with SHA-256 hashes in `setup/locks/requirements.lock`
(inputs in `setup/locks/requirements.in`), among them gradio, fastapi, starlette, uvicorn, transformers, huggingface-hub,
safetensors, timm, kornia, numpy, scipy, pandas, pillow, opencv-python-headless, onnxruntime, trimesh, networkx, pydantic,
requests and pytest. They are downloaded by the user's own setup run, not shipped in this repository. They are
permissively licensed (MIT, BSD, Apache-2.0, PSF, MPL) apart from the copyleft ones listed above. Not every one was
opened individually; the ones that could be copyleft were. Run `pip-licenses` in the `.venv` for the exact list.

Not installed: spconv, flash-attn, kaolin, open3d (the flash_attn wheel is filtered out). Hunyuan3D is not used.

## What E.Mesh itself ships

MIT License, Copyright (c) 2026 Chris Pearson (snoaper). See `LICENSE`. Setup fetches the parts above from their own
sources; this repository does not contain their code, apart from the three.js bundle and the CoACD licence text
noted above.
