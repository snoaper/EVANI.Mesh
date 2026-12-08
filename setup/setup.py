"""E.Mesh setup: checks the graphics card, fills the Python environment and downloads the model weights.

Run it through `emesh setup` (emesh.cmd), which makes the .venv first. Every step is skipped when it is
already done, so running it again only finishes what is missing.

  emesh setup                     everything
  emesh setup --check             only the graphics card check and the model choice
  emesh setup --skip-weights      packages only (no model download)
  emesh setup --skip-blender      no Blender (rigging, animation and FBX then stay off)
  emesh setup --models-dir D:\\x  keep the weights in another folder (saved in emesh.local.json)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from emesh import config, gpu, hardware, weights  # noqa: E402

CANT_RUN = 3  # exit code when the PC falls short of hardware_spec.json (nothing installed)

TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
TORCH_PACKAGES = ["torch==2.8.0+cu128", "torchvision==0.23.0+cu128", "torchaudio==2.8.0+cu128"]
XFORMERS = "xformers==0.0.32.post2"
# What E.Mesh itself adds to the TRELLIS.2 build's own pinned list.
EMESH_PACKAGES = ["pytest==8.4.2", "pytest-timeout==2.4.0", "onnxruntime==1.32.0"]

# RTMPose-m (OpenMMLab, Apache-2.0): finds the body joints for rigging, on the CPU.
RTMPOSE_URL = ("https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/"
               "rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504.zip")

EXTRA_MODELS = {
    "dinov3": [
        "https://github.com/IgorAherne/TRELLIS.2-stableprojectorz/releases/download/extra-models/dinov3.zip",
        "https://sourceforge.net/projects/trellis-2-stableprojectorz/files/extra-models/dinov3.zip/download",
    ],
    "RMBG-2.0": [
        "https://github.com/IgorAherne/TRELLIS.2-stableprojectorz/releases/download/extra-models/RMBG-2.0.zip",
        "https://sourceforge.net/projects/trellis-2-stableprojectorz/files/extra-models/RMBG-2.0.zip/download",
    ],
}

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def mark(step: int) -> None:
    """A step marker for the launcher's install progress (launcher.INSTALL_STEPS: 1 check ... 7 verify)."""
    print(f"@@step {step}", flush=True)


def say(text: str) -> None:
    print(f"[setup] {text}", flush=True)


def run(cmd: list[str], env: dict | None = None, cwd: Path | None = None) -> None:
    say("$ " + " ".join(str(c) for c in cmd))
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    for attempt in range(3):
        result = subprocess.run([str(c) for c in cmd], env=full_env, cwd=cwd, creationflags=NO_WINDOW)
        if result.returncode == 0:
            return
        say(f"failed (attempt {attempt + 1}/3), exit code {result.returncode}")
        time.sleep(5)
    raise SystemExit(f"[setup] Step failed: {' '.join(str(c) for c in cmd)}")


def pip_install(args: list[str]) -> None:
    uv = shutil.which("uv")
    if uv:
        run([uv, "pip", "install", "--python", sys.executable, *args])
    else:
        run([sys.executable, "-m", "pip", "install", "--retries", "10", "--timeout", "60", *args])


def installed(package: str) -> str | None:
    code = f"import importlib.metadata as m; print(m.version('{package}'))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, creationflags=NO_WINDOW)
    return r.stdout.strip() if r.returncode == 0 else None


# ---------------------------------------------------------------- steps

def step_gpu() -> gpu.EngineChoice:
    cards = gpu.detect()
    for c in cards:
        say(f"Graphics card: {c.name}, {c.vram_total_mb} MB ({c.vram_used_mb} MB in use now), driver {c.driver}")
    choice = gpu.choose(cards)
    say(f"Model choice: {choice.engine} ({choice.reason})")
    config.write_local({
        "engine": choice.engine,
        "quality_default": choice.quality_default,
        "machine": {"cards": [c.__dict__ for c in cards], "choice": choice.as_dict(), "checked_at": time.time()},
    })
    return choice


def step_trellis_code(settings: config.Settings) -> None:
    target = settings.trellis_dir
    if (target / ".git").exists():
        head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        if head == config.TRELLIS2_COMMIT:
            say("TRELLIS.2 code already in place.")
            return
        run(["git", "-C", str(target), "fetch", "--depth", "1", "origin", config.TRELLIS2_COMMIT])
        run(["git", "-C", str(target), "checkout", "--force", config.TRELLIS2_COMMIT])
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "init", "-q", str(target)])
    run(["git", "-C", str(target), "remote", "add", "origin", config.TRELLIS2_REPO])
    run(["git", "-C", str(target), "fetch", "--depth", "1", "origin", config.TRELLIS2_COMMIT])
    run(["git", "-C", str(target), "checkout", "--force", "FETCH_HEAD"])


def step_packages(settings: config.Settings, choice: gpu.EngineChoice) -> None:
    if (installed("torch") or "").startswith("2.8.0"):
        say("PyTorch 2.8.0 already installed.")
    else:
        say("Installing PyTorch 2.8.0 for CUDA 12.8 (about 3.4 GB)...")
        pip_install([*TORCH_PACKAGES, "--no-deps", "--index-url", TORCH_INDEX])
    lock = settings.trellis_dir / "requirements-lock.txt"
    say("Installing the pinned packages of the TRELLIS.2 build...")
    pip_install(["-r", str(lock)])
    pip_install(EMESH_PACKAGES)
    if not installed("xformers"):
        pip_install([XFORMERS, "--no-deps", "--index-url", TORCH_INDEX])
    wheels = sorted((settings.trellis_dir / "whl").glob("*.whl"))
    for whl in wheels:
        if whl.name.lower().startswith(("pillow", "flash_attn")):
            continue
        name = whl.name.split("-")[0].replace("_", "-")
        if installed(name) and installed(name) in whl.name:
            continue
        pip_install(["--reinstall", "--no-deps", str(whl)] if shutil.which("uv") else ["--force-reinstall", "--no-deps", str(whl)])


def download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "E.Mesh-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        while True:
            block = r.read(1 << 20)
            if not block:
                break
            f.write(block)
            done += len(block)
            if time.time() - last > 5:
                last = time.time()
                pct = f" ({done * 100 // total}%)" if total else ""
                say(f"  {dest.name}: {done >> 20} MB{pct}")
    tmp.replace(dest)


def step_extra_models(settings: config.Settings) -> None:
    root = settings.extra_models_dir
    root.mkdir(parents=True, exist_ok=True)
    for name, urls in EXTRA_MODELS.items():
        if (root / name / "model.safetensors").exists():
            say(f"{name} already downloaded.")
            continue
        zip_path = root / f"{name}.zip"
        for url in urls:
            try:
                say(f"Downloading {name} from {url}")
                download(url, zip_path)
                break
            except Exception as e:  # noqa: BLE001 - try the next mirror
                say(f"  failed: {e}")
        else:
            raise SystemExit(f"[setup] Could not download {name}")
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(root)
        zip_path.unlink()
        if not (root / name / "model.safetensors").exists():
            raise SystemExit(f"[setup] {name}.zip did not hold {name}/model.safetensors")


HF_SCRIPT = r"""
import json, sys
from huggingface_hub import hf_hub_download
from huggingface_hub.utils import EntryNotFoundError
main = sys.argv[1]
cfg = json.load(open(hf_hub_download(main, "pipeline.json")))
for key, path in cfg["args"]["models"].items():
    for full in (f"{main}/{path}", path):
        parts = full.split("/")
        repo, name = "/".join(parts[:2]), "/".join(parts[2:])
        try:
            for ext in (".json", ".safetensors"):
                p = hf_hub_download(repo, name + ext)
            print("ok", key, repo, name, flush=True)
            break
        except EntryNotFoundError:
            continue
    else:
        raise SystemExit(f"missing model {key}: {path}")
"""


def step_weights(settings: config.Settings) -> None:
    settings.hf_home.mkdir(parents=True, exist_ok=True)
    say(f"Downloading TRELLIS.2-4B weights into {settings.models_dir} (about 14 GB on first run)...")
    run([sys.executable, "-c", HF_SCRIPT, config.TRELLIS2_HF_REPO],
        env={"HF_HOME": str(settings.hf_home), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "HF_HUB_DISABLE_TELEMETRY": "1"})
    step_extra_models(settings)
    step_pose_model(settings)


def reuse_weights(settings: config.Settings) -> bool:
    """True when the weights step has nothing to download: this install takes up a complete set another E.Mesh on this
    PC already downloaded (about 18 GB saved), or already uses one. A shared folder is never downloaded into or changed."""
    local = config.read_local()
    if local.get("models_shared"):
        if weights.complete(settings.models_dir):
            say(f"Using the model weights already on this PC: {settings.models_dir}")
            return True
        # The other install's set is no longer whole: never download into it; this install gets its own folder back.
        config.write_local({"models_dir": "", "models_shared": False})
        settings.models_dir = (config.REPO / "models").resolve()
    if os.environ.get("EMESH_MODELS_DIR") or weights.complete(settings.models_dir):
        return False  # the owner's own folder, or this install's own complete set: the usual step (it fetches nothing new)
    donor = weights.find_donor(settings.models_dir, settings.project_roots, weights.reuse_from_env())
    if not donor:
        return False
    config.write_local({"models_dir": str(donor), "models_shared": True})
    say(f"Found E.Mesh's model weights already on this PC, so nothing is downloaded: {donor}")
    return True


def step_pose_model(settings: config.Settings) -> None:
    dest = settings.models_dir / "rtmpose"
    if list(dest.glob("**/end2end.onnx")):
        say("RTMPose already downloaded.")
        return
    dest.mkdir(parents=True, exist_ok=True)
    zip_path = dest / "rtmpose-m.zip"
    say("Downloading RTMPose-m (50 MB) for finding joints when rigging...")
    download(RTMPOSE_URL, zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)
    zip_path.unlink()
    if not list(dest.glob("**/end2end.onnx")):
        raise SystemExit("[setup] the RTMPose download held no end2end.onnx")


def step_blender(settings: config.Settings) -> None:
    if settings.blender.exists():
        say(f"Blender found: {settings.blender}")
        return
    dest = settings.vendor_dir / "blender"
    zip_path = settings.vendor_dir / f"blender-{config.BLENDER_VERSION}.zip"
    settings.vendor_dir.mkdir(parents=True, exist_ok=True)
    if not zip_path.exists():
        say(f"Downloading portable Blender {config.BLENDER_VERSION} (about 400 MB) for rigging, animation and FBX...")
        download(config.BLENDER_URL, zip_path)
    tmp = settings.vendor_dir / "blender-unzip"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp)
    inner = next(p for p in tmp.iterdir() if p.is_dir())
    shutil.rmtree(dest, ignore_errors=True)
    inner.rename(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    zip_path.unlink()
    say(f"Blender ready: {dest / 'blender.exe'}")


VERIFY = r"""
import os, sys, importlib, warnings
warnings.simplefilter("ignore")
sys.path.insert(0, sys.argv[1])
failed = False
import torch
print(f"PyTorch {torch.__version__}, CUDA {torch.version.cuda}, card: {torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none'}")
for mod in ("trellis2.pipelines.trellis2_image_to_3d", "o_voxel.postprocess", "fastapi", "uvicorn", "trimesh"):
    try:
        importlib.import_module(mod)
        print("[OK]", mod)
    except Exception as e:
        print("[ERROR]", mod, type(e).__name__, e)
        failed = True
sys.exit(1 if failed or not torch.cuda.is_available() else 0)
"""


def step_verify(settings: config.Settings) -> bool:
    r = subprocess.run([sys.executable, "-c", VERIFY, str(settings.trellis_dir)], creationflags=NO_WINDOW,
                       env={**os.environ, "OPENCV_IO_ENABLE_OPENEXR": "1"})
    return r.returncode == 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only check the graphics card and pick the model")
    ap.add_argument("--skip-weights", action="store_true")
    ap.add_argument("--skip-blender", action="store_true")
    ap.add_argument("--models-dir", help="folder for the model weights (saved in emesh.local.json)")
    args = ap.parse_args()

    # First of all: can this PC run E.Mesh at all? If not, stop before writing, installing or downloading anything.
    verdict = hardware.check(hardware.read(Path(args.models_dir) if args.models_dir else config.load().models_dir))
    say(verdict.message())
    if not verdict.ok:
        sys.exit(CANT_RUN)

    if args.models_dir:
        config.write_local({"models_dir": str(Path(args.models_dir).resolve())})
    if sys.version_info[:2] != (3, 11):
        raise SystemExit(f"[setup] Needs Python 3.11 (the TRELLIS.2 wheels are built for it); this is {sys.version.split()[0]}.")

    choice = step_gpu()
    if args.check:
        return
    if choice.engine == "none":
        raise SystemExit("[setup] " + choice.reason)
    settings = config.load()
    say(f"Model weights folder: {settings.models_dir}")
    mark(3)
    step_trellis_code(settings)
    mark(4)
    step_packages(settings, choice)
    if not args.skip_weights:
        mark(5)
        if not reuse_weights(settings):
            step_weights(settings)
    if not args.skip_blender:
        mark(6)
        step_blender(settings)
    mark(7)
    ok = step_verify(settings)
    config.write_local({"setup_done": ok, "setup_at": time.time()})
    say("Setup finished." if ok else "Setup finished, but the check above found a problem.")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
