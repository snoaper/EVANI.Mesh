"""Every file E.Mesh's setup fetches from the internet, pinned: one exact address (or mirrors of the same file) and the
SHA-256 it must have. A download is checked while it streams to a ".part" file and is only renamed into place (and
only then unpacked, installed or run) when its hash matches; a mismatch deletes it and stops with a plain message.

The Python packages are pinned the same way in setup/locks/*.lock (installed with --require-hashes), the TRELLIS.2 code
by its git commit (config.TRELLIS2_COMMIT) and the TRELLIS.2 weights by their Hugging Face commit (HF_REVISIONS).
How to move a pin: docs/server-control.md, "Moving a pin".

Standard library only: setup and the launcher import it before any package is installed.
"""
from __future__ import annotations

import hashlib
import time
import urllib.request
from pathlib import Path

# uv (Astral, MIT/Apache-2.0): makes the .venv and brings Python 3.11. emesh.cmd fetches the same release through
# setup/get-uv.ps1, which carries the same three values (tests/test_pins.py checks they agree).
UV_VERSION = "0.11.23"
UV_URL = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/uv-x86_64-pc-windows-msvc.zip"
UV_ZIP_SHA256 = "02ad29f07e674d68726ba3bb1ff25b335d83515756e2b1a194bb56c3cc30e07c"
UV_EXE_SHA256 = "2a406d26f0f696d47314e5940006d99a3c450890383a0463ca776f3e47bbcf22"   # uv.exe inside that zip

# dinov3 and RMBG-2.0, packed by the TRELLIS.2 Windows build. The GitHub and SourceForge copies are the same bytes.
# RMBG-2.0 is loaded with trust_remote_code=True (its birefnet.py runs), so its hash is what makes that safe.
EXTRA_MODELS = {
    "dinov3": {
        "sha256": "1b6d24ef5f5e70435160eb7ac318426cf7a6ba20d3f159d17b0dd168fc7de672",
        "urls": [
            "https://github.com/IgorAherne/TRELLIS.2-stableprojectorz/releases/download/extra-models/dinov3.zip",
            "https://sourceforge.net/projects/trellis-2-stableprojectorz/files/extra-models/dinov3.zip/download",
        ],
    },
    "RMBG-2.0": {
        "sha256": "0d39c4e2b2e6a5ce3ef644ee7fed0df7c4c93da275903305ca8a88c63413a147",
        "urls": [
            "https://github.com/IgorAherne/TRELLIS.2-stableprojectorz/releases/download/extra-models/RMBG-2.0.zip",
            "https://sourceforge.net/projects/trellis-2-stableprojectorz/files/extra-models/RMBG-2.0.zip/download",
        ],
    },
}

# RTMPose-m (OpenMMLab, Apache-2.0): finds the body joints for rigging, on the CPU.
RTMPOSE_URL = ("https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/"
               "rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504.zip")
RTMPOSE_SHA256 = "f7fbb6c5c11a1bb70f3d445e4ddec5d144ea89ad5649c081ef976f9b24a0b741"

# Portable Blender (GPL): the same value as blender.org's own blender-4.5.17.sha256.
BLENDER_SHA256 = "282b9bfc14065d6341c0d70d83992f80bde09d99e0099bff260c94bbec93803d"

# The Hugging Face commit of every weights repo TRELLIS.2-4B's pipeline.json names. Setup downloads these and no other.
HF_REVISIONS = {
    "microsoft/TRELLIS.2-4B": "af44b45f2e35a493886929c6d786e563ec68364d",
    "microsoft/TRELLIS-image-large": "25e0d31ffbebe4b5a97464dd851910efc3002d96",
}

# The AMD path's own model (setup's step_amd_models, weights_manifest.json "amd"): BiRefNet by ZhengPeng7 (MIT), the
# background remover TRELLIS.2's code was written for, in place of RMBG-2.0 (CC BY-NC 4.0), which the AMD path never
# downloads. Its birefnet.py runs with trust_remote_code, so like RMBG-2.0's it is hashed before every load.
AMD_HF_REVISIONS = {
    "ZhengPeng7/BiRefNet": "e2bf8e4460fc8fa32bba5ea4d94b3233d367b0e4",
}
AMD_HF_FILES = {
    "ZhengPeng7/BiRefNet": ("BiRefNet_config.py", "README.md", "birefnet.py", "config.json", "model.safetensors"),
}
AMD_WITHOUT_ZIPS = ("RMBG-2.0",)

# The AMD path's PyTorch comes from AMD's own repository (setup/locks/torch-rocm.lock holds the wheels and their hashes).
# AMD publishes its small "rocm" loader package only as a source archive: setup downloads it (checked against
# ROCM_SDIST_SHA256), repacks its four Python files into a wheel without running anything (setup/rocm_wheel.py, the same
# bytes on every PC) and installs that only when it matches ROCM_WHEEL_SHA256.
ROCM_BASE = "https://repo.radeon.com/rocm/windows/rocm-rel-7.2.1/"
ROCM_SDIST_URL = ROCM_BASE + "rocm-7.2.1.tar.gz"
ROCM_SDIST_SHA256 = "9084902eaa69213a00a90784ad89e6e5fe73c702df0cc6cc3a70d777c7a6142b"
ROCM_WHEEL_SHA256 = "a086600de941821484721c9ccbb3e52882803f428bbd4b28a36ca0671c1539d6"

# The TRELLIS.2 build's own wheels (vendor/trellis2/whl, from the pinned git commit): checked before each install.
TRELLIS2_WHEELS = {
    "cumesh-0.0.1-cp311-cp311-win_amd64.whl": "fcd7a526cbdb07973b959dce7f97821897c74e174d85e0b24923bbbd7d026f33",
    "flex_gemm-0.0.1-cp311-cp311-win_amd64.whl": "a0652f64e3e17e5dd8b58d459222b894b962dd417bf46103da95d524fc5d3b66",
    "nvdiffrast-0.4.0+spellcast3d.1-cp311-cp311-win_amd64.whl":
        "054a5aa5818c99574ff371659d7b7a7ae915555c0eb6d8af5dd81faf5134ec61",
    "nvdiffrec_render-0.0.0-cp311-cp311-win_amd64.whl": "4d61d81b612c261c37ad755396d95fcc624ee0efe0f0a2e81649119b4c593bb9",
    "o_voxel-0.0.1-cp311-cp311-win_amd64.whl": "f185a6e0e5948a3d2f0b539aeb119a0653d9a1dcb26cfefd74a8d522b074c23e",
    "utils3d-0.0.2-py3-none-any.whl": "4d1aa5f2020c7f351b6f49521afe97c46bab869d6e1137035b06bc3315cb1213",
}


class HashMismatch(Exception):
    """A download or file is not the pinned one. Nothing from it has been used."""


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_file(path: Path | str, sha256: str, what: str) -> None:
    """Raises HashMismatch unless the file at path has the pinned SHA-256."""
    got = sha256_file(path)
    if got != sha256.lower():
        raise HashMismatch(f"{what} is not the file E.Mesh expects (SHA-256 {got}, expected {sha256}), "
                           f"so it was not used.")


def _say(text: str) -> None:
    print(f"[setup] {text}", flush=True)


def fetch(url: str, dest: Path, sha256: str, say=_say) -> Path:
    """Downloads url to dest, hashing as it streams. Only a file with the pinned SHA-256 reaches dest; anything else is
    deleted and raises HashMismatch (network errors raise OSError). The caller unpacks or runs dest only after this."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "E.Mesh-setup"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done, last = 0, time.time()
            while True:
                block = r.read(1 << 20)
                if not block:
                    break
                f.write(block)
                h.update(block)
                done += len(block)
                if time.time() - last > 5:
                    last = time.time()
                    pct = f" ({done * 100 // total}%)" if total else ""
                    say(f"  {dest.name}: {done >> 20} MB{pct}")
        got = h.hexdigest()
        if got != sha256.lower():
            raise HashMismatch(f"The download of {dest.name} from {url} is not the file E.Mesh expects "
                               f"(SHA-256 {got}, expected {sha256}). It was deleted and nothing from it was used.")
        tmp.replace(dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def fetch_any(urls: list[str], dest: Path, sha256: str, say=_say) -> Path:
    """fetch from the first mirror that gives the pinned file. Every mirror is checked the same way."""
    errors = []
    for url in urls:
        try:
            say(f"Downloading {dest.name} from {url}")
            return fetch(url, dest, sha256, say)
        except (HashMismatch, OSError) as e:
            say(f"  not used: {e}")
            errors.append(e)
    if any(isinstance(e, HashMismatch) for e in errors):
        raise HashMismatch(f"No download of {dest.name} had the expected SHA-256 {sha256}; nothing was unpacked.")
    raise OSError(f"Could not download {dest.name}: {errors[-1] if errors else 'no address'}")
