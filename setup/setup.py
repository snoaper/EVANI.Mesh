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
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from emesh import config, gpu, hardware, pins, weights  # noqa: E402

CANT_RUN = 3  # exit code when the PC falls short of hardware_spec.json (nothing installed)

TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
PYPI_INDEX = "https://pypi.org/simple"
# Every Python package at an exact version with its SHA-256s, installed with --require-hashes and --only-binary :all:
# (SAFE_INSTALL: a file whose hash is not listed is refused before it is installed, and nothing is built from source).
# torch.lock: PyTorch 2.8.0 for CUDA 12.8 and xformers from TORCH_INDEX; requirements.lock: the TRELLIS.2 build's own pinned list plus what E.Mesh adds (pytest, onnxruntime), from PyPI.
LOCKS = REPO / "setup" / "locks"
TORCH_LOCK = LOCKS / "torch.lock"
PACKAGES_LOCK = LOCKS / "requirements.lock"
# The AMD path (a card on AMD's list, hardware_spec.json gpu.amd; backend "rocm"), Python 3.12: torch-rocm.lock is
# PyTorch for ROCm from AMD's own repository (direct addresses with their hashes, no index), requirements-rocm.lock the
# PyPI packages without the NVIDIA-only ones, plus AMD's rocm loader repacked by rocm_wheel.py (docs/amd.md).
ROCM_TORCH_LOCK = LOCKS / "torch-rocm.lock"
ROCM_PACKAGES_LOCK = LOCKS / "requirements-rocm.lock"
# Of the TRELLIS.2 build's own wheels the AMD path installs only these (the rest are NVIDIA-only; E.Mesh's portable
# kernels stand in for them, and o_voxel's Python source is read from the TRELLIS.2 code).
ROCM_TRELLIS2_WHEELS = ("utils3d-0.0.2-py3-none-any.whl",)

# Downloads and their SHA-256s: backend/emesh/pins.py.
RTMPOSE_URL = pins.RTMPOSE_URL
EXTRA_MODELS = pins.EXTRA_MODELS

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


def find_uv() -> str | None:
    """E.Mesh's pinned uv (emesh.cmd and the launcher pass it as EMESH_UV; vendor/uv/uv.exe), used only when its
    SHA-256 is the pinned one; else a uv on PATH; else None (pip then)."""
    for cand in (os.environ.get("EMESH_UV"), str(config.REPO / "vendor" / "uv" / "uv.exe")):
        if cand and Path(cand).is_file():
            try:
                pins.check_file(cand, pins.UV_EXE_SHA256, "uv.exe")
                return cand
            except pins.HashMismatch as e:
                say(f"Not using {cand}: {e}")
    return shutil.which("uv")


# Every package install carries these, whatever it installs (pip_install adds them itself; callers can't leave them out):
# --require-hashes: a file whose SHA-256 the requirements file doesn't list is refused before it is installed.
# --only-binary :all: ready-made wheels only. Nothing is ever built from source: a source build downloads and runs build
#   tools (setuptools, meson, maturin...) that nothing checks. A package with no wheel for this PC fails the install.
# --no-deps: each requirements file is complete by itself.
SAFE_INSTALL = ("--require-hashes", "--only-binary", ":all:", "--no-deps")
TARGET_PYTHON = sys.executable  # the Python the packages go into (this .venv's own; the tests point it elsewhere)
# uv's and pip's words when a pinned package has no ready-made file it may use.
NO_WHEEL_SIGNS = ("has no usable wheels", "no matching distribution found", "could not find a version that satisfies")


class NoWheel(SystemExit):
    """A package has no ready-made file (wheel) for this PC at its pinned version; nothing was built."""


def install_command(args: list[str]) -> list[str]:
    """The full command for one install of a requirements file (args: -r <file> and where the files come from)."""
    uv = find_uv()
    base = ([uv, "pip", "install", "--python", TARGET_PYTHON] if uv else
            [TARGET_PYTHON, "-m", "pip", "install", "--retries", "10", "--timeout", "60"])
    return [*base, *SAFE_INSTALL, *args]


def no_wheel_message(output: str) -> str | None:
    """A plain message when the installer's output says a package had no wheel it may use, else None."""
    low = output.lower()
    if not any(s in low for s in NO_WHEEL_SIGNS):
        return None
    m = (re.search(r"because (\S+?)==(\S+) has no usable wheels", output, re.IGNORECASE)
         or re.search(r"no matching distribution found for (\S+?)==(\S+)", output, re.IGNORECASE))
    which = f"{m.group(1)} {m.group(2)}" if m else "a pinned package"
    return (f"[setup] Refused: {which} has no ready-made file (wheel) for this PC, and E.Mesh never builds a package "
            "from source (a build would run download tools nothing checks). Nothing was built, and that package was "
            "not installed. Check the internet connection and run setup again; if it says this again, E.Mesh needs an "
            "update for this PC.")


def pip_install(args: list[str]) -> None:
    """Installs a requirements file (args must hold -r <file>), always hashed and binary-only (SAFE_INSTALL). The
    output is shown as it comes; a missing wheel stops setup at once with a plain message (it is not tried again)."""
    if "-r" not in args:
        raise ValueError("pip_install installs requirements files only (each file listed with its hash)")
    cmd = install_command(args)
    say("$ " + " ".join(str(c) for c in cmd))
    for attempt in range(3):
        proc = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        tail: list[str] = []
        for line in proc.stdout:
            print(line, end="", flush=True)
            tail = (tail + [line])[-400:]
        if proc.wait() == 0:
            return
        refused = no_wheel_message("".join(tail))
        if refused:
            raise NoWheel(refused)
        say(f"failed (attempt {attempt + 1}/3), exit code {proc.returncode}")
        time.sleep(5)
    raise SystemExit(f"[setup] Step failed: {' '.join(str(c) for c in cmd)}")


def install_lock(lock: Path, index: str) -> None:
    """Installs every package of a hashed lock file from index (torch.lock first; requirements.lock holds the rest)."""
    pip_install(["-r", str(lock), "--index-url", index])


def install_wheels(wheels: dict[Path, str], reinstall: bool = True) -> None:
    """Installs local wheel files (path -> the pinned SHA-256), under the same flags as everything else: a temporary
    requirements file names each as `name @ file:///...` with its hash, and no index is asked (--no-index)."""
    with tempfile.TemporaryDirectory(prefix="emesh-wheels-") as tmp:
        req = Path(tmp) / "wheels.txt"
        req.write_text("".join(f"{p.name.split('-')[0].replace('_', '-')} @ {p.resolve().as_uri()} "
                               f"--hash=sha256:{sha}\n" for p, sha in wheels.items()), encoding="utf-8")
        again = (["--reinstall"] if find_uv() else ["--force-reinstall"]) if reinstall else []
        pip_install([*again, "--no-index", "-r", str(req)])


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
        "backend": choice.backend,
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
    if choice is not None and choice.backend == "rocm":
        step_packages_rocm(settings)
        return
    say("Installing PyTorch 2.8.0 for CUDA 12.8 and xformers (about 3.4 GB), each file checked against its hash...")
    install_lock(TORCH_LOCK, TORCH_INDEX)
    say("Installing the pinned packages, each file checked against its hash...")
    install_lock(PACKAGES_LOCK, PYPI_INDEX)
    todo = {}
    for whl in trellis_wheels(settings):
        name = whl.name.split("-")[0].replace("_", "-")
        if installed(name) and installed(name) in whl.name:
            continue
        todo[whl] = pins.TRELLIS2_WHEELS[whl.name]
    if todo:
        install_wheels(todo)


def step_packages_rocm(settings: config.Settings) -> None:
    """The AMD path's packages: PyTorch for ROCm from AMD's repository (no index: only the four addresses in the lock),
    AMD's rocm loader repacked into a wheel and checked against its pin, the PyPI packages, and of the TRELLIS.2 build's
    wheels only the ones that aren't NVIDIA-only. Every file hashed, binary-only, as on the NVIDIA path."""
    say("Installing PyTorch 2.9.1 for AMD graphics cards (ROCm 7.2.1, about 2 GB from AMD's site), each file checked "
        "against its hash...")
    pip_install(["-r", str(ROCM_TORCH_LOCK), "--no-index"])
    install_wheels({rocm_loader_wheel(settings): pins.ROCM_WHEEL_SHA256})
    say("Installing the pinned packages, each file checked against its hash...")
    install_lock(ROCM_PACKAGES_LOCK, PYPI_INDEX)
    todo = {}
    for whl in trellis_wheels(settings):
        if whl.name not in ROCM_TRELLIS2_WHEELS:
            continue
        name = whl.name.split("-")[0].replace("_", "-")
        if installed(name) and installed(name) in whl.name:
            continue
        todo[whl] = pins.TRELLIS2_WHEELS[whl.name]
    if todo:
        install_wheels(todo)


def rocm_loader_wheel(settings: config.Settings) -> Path:
    """AMD's rocm package as a wheel: its source archive downloaded and checked (pins.ROCM_SDIST_SHA256), its Python files
    repacked without running anything (rocm_wheel.py), the wheel checked against pins.ROCM_WHEEL_SHA256."""
    if str(REPO / "setup") not in sys.path:
        sys.path.insert(0, str(REPO / "setup"))
    import rocm_wheel
    work = settings.vendor_dir / "rocm-loader"
    shutil.rmtree(work, ignore_errors=True)
    sdist = fetch_checked([pins.ROCM_SDIST_URL], work / "download" / "rocm-7.2.1.tar.gz", pins.ROCM_SDIST_SHA256,
                          "AMD's rocm package")
    whl = rocm_wheel.build(sdist, work / "wheel")
    try:
        pins.check_file(whl, pins.ROCM_WHEEL_SHA256, whl.name)
    except pins.HashMismatch as e:
        raise SystemExit(f"[setup] {e}") from None
    return whl


def trellis_wheels(settings: config.Settings) -> list[Path]:
    """The TRELLIS.2 build's own wheels, each checked against its pinned SHA-256 before any is installed.
    A wheel that is missing, extra or changed stops setup."""
    found = {p.name: p for p in (settings.trellis_dir / "whl").glob("*.whl")
             if not p.name.lower().startswith(("pillow", "flash_attn"))}
    if set(found) != set(pins.TRELLIS2_WHEELS):
        raise SystemExit(f"[setup] The TRELLIS.2 wheels are not the pinned set (found {sorted(found)}); "
                         "nothing was installed.")
    for name, sha in pins.TRELLIS2_WHEELS.items():
        try:
            pins.check_file(found[name], sha, name)
        except pins.HashMismatch as e:
            raise SystemExit(f"[setup] {e}") from None
    return [found[n] for n in sorted(found)]


def fetch_checked(urls: list[str], dest: Path, sha256: str, what: str) -> Path:
    """Downloads one of urls to dest; only a file with the pinned SHA-256 arrives there (pins.fetch). Setup stops with a
    plain message when no address gives it, before anything is unpacked."""
    try:
        return pins.fetch_any(urls, dest, sha256, say)
    except pins.HashMismatch as e:
        raise SystemExit(f"[setup] Refused {what}: {e}") from None
    except OSError as e:
        raise SystemExit(f"[setup] Could not download {what}: {e}") from None


def unzip(zip_path: Path, dest: Path) -> None:
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)


def step_extra_models(settings: config.Settings) -> None:
    root = settings.extra_models_dir
    root.mkdir(parents=True, exist_ok=True)
    skip = pins.AMD_WITHOUT_ZIPS if weights.active_backend() == "rocm" else ()
    for name, pin in EXTRA_MODELS.items():
        if name in skip:  # the AMD path never downloads RMBG-2.0 (CC BY-NC 4.0): BiRefNet (MIT) stands in for it
            continue
        if weights.zip_complete(settings.models_dir, name):
            say(f"{name} already downloaded.")
            continue
        zip_path = fetch_checked(pin["urls"], root / f"{name}.zip", pin["sha256"], f"{name}.zip")
        unzip(zip_path, root)
        zip_path.unlink()
        if not (root / name / "model.safetensors").exists():
            raise SystemExit(f"[setup] {name}.zip did not hold {name}/model.safetensors")


# Downloads TRELLIS.2-4B and each model its pipeline.json names, every one at its pinned Hugging Face commit
# (pins.HF_REVISIONS, passed as JSON); a repo with no pin is never downloaded from. Then each repo's "main" in the local
# cache is set to that commit, so the server (which loads offline, by "main") uses exactly the pinned files.
HF_SCRIPT = r"""
import hashlib, json, os, sys
from pathlib import Path
from huggingface_hub import constants, hf_hub_download
from huggingface_hub.utils import EntryNotFoundError
main, revisions, pipeline_sha = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
used = set()
def get(repo, name):
    if repo not in revisions:
        raise SystemExit(f"refused: {repo} has no pinned revision")
    used.add(repo)
    return hf_hub_download(repo, name, revision=revisions[repo])
pipeline = get(main, "pipeline.json")
with open(pipeline, "rb") as f:
    got = hashlib.sha256(f.read()).hexdigest()
if got != pipeline_sha:  # read next, so checked first (everything else is checked once all is downloaded)
    os.remove(pipeline)
    raise SystemExit(f"Refused {main}/pipeline.json: it is not the pinned file (SHA-256 {got[:12]}...); it has been deleted.")
cfg = json.load(open(pipeline))
for key, path in cfg["args"]["models"].items():
    for full in (f"{main}/{path}", path):
        parts = full.split("/")
        repo, name = "/".join(parts[:2]), "/".join(parts[2:])
        if repo not in revisions:
            continue
        try:
            for ext in (".json", ".safetensors"):
                p = get(repo, name + ext)
            print("ok", key, repo, name, revisions[repo][:12], flush=True)
            break
        except EntryNotFoundError:
            continue
    else:
        raise SystemExit(f"missing model {key}: {path} (or its repo has no pinned revision)")
for repo in sorted(used):
    ref = Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--")) / "refs" / "main"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text(revisions[repo])
"""


# The AMD path's own model (BiRefNet): exactly the files pins.AMD_HF_FILES names, at pins.AMD_HF_REVISIONS. Nothing is
# loaded here; check_weights hashes every one (birefnet.py included) before anything runs it.
AMD_HF_SCRIPT = r"""
import json, sys
from huggingface_hub import hf_hub_download
for repo, (revision, names) in json.loads(sys.argv[1]).items():
    for name in names:
        hf_hub_download(repo, name, revision=revision)
        print("ok", repo, name, revision[:12], flush=True)
"""


def step_weights(settings: config.Settings) -> None:
    settings.hf_home.mkdir(parents=True, exist_ok=True)
    say(f"Downloading TRELLIS.2-4B weights into {settings.models_dir} (about 14 GB on first run)...")
    pipeline_sha = weights.manifest()["hf"][config.TRELLIS2_HF_REPO]["files"]["pipeline.json"]["sha256"]
    run([sys.executable, "-c", HF_SCRIPT, config.TRELLIS2_HF_REPO, json.dumps(pins.HF_REVISIONS), pipeline_sha],
        env={"HF_HOME": str(settings.hf_home), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "HF_HUB_DISABLE_TELEMETRY": "1"})
    if weights.active_backend() == "rocm":
        say("Downloading BiRefNet (MIT, about 450 MB), the AMD path's background remover...")
        files = {repo: [rev, list(pins.AMD_HF_FILES[repo])] for repo, rev in pins.AMD_HF_REVISIONS.items()}
        run([sys.executable, "-c", AMD_HF_SCRIPT, json.dumps(files)],
            env={"HF_HOME": str(settings.hf_home), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
                 "HF_HUB_DISABLE_TELEMETRY": "1"})
    step_extra_models(settings)
    step_pose_model(settings)
    check_weights(settings)


def check_weights(settings: config.Settings) -> None:
    """Every weights and model file just downloaded (and the ones already there) is checked against its SHA-256 in
    weights_manifest.json before anything uses it. A mismatch deletes that file and stops setup with "Refused"."""
    say("Checking every model file against its pinned SHA-256...")
    try:
        n = weights.check_downloaded(settings.models_dir, say)
    except weights.WeightsRefused as e:
        raise SystemExit(f"[setup] {e}") from None
    say(f"All {len(weights.entries())} model files are the pinned ones ({n} hashed now, the rest already checked).")


def reuse_weights(settings: config.Settings) -> bool:
    """True when the weights step has nothing to download: this install took up, into its own weights folder, a set
    another E.Mesh on this PC already downloaded (about 16 GB saved), after checking every file against
    weights_manifest.json (weights.reuse). A donor that doesn't check out is skipped and never changed.

    Which donors: with EMESH_MODELS_DIR set (Evani.App's own install), only the folders EMESH_REUSE_MODELS_FROM names;
    otherwise also E.Mesh installs inside the project roots."""
    extra = weights.reuse_from_env()
    local = config.read_local()
    if local.get("models_shared"):
        # An older setup pointed this install at another install's folder. It gets its own folder back, and that
        # folder is checked file by file like any other donor.
        former = Path(local.get("models_dir") or settings.models_dir)
        config.write_local({"models_dir": "", "models_shared": False})
        if not os.environ.get("EMESH_MODELS_DIR"):
            settings.models_dir = (config.REPO / "models").resolve()
        extra = [former, *extra]
    if weights.complete(settings.models_dir):
        return False  # this install's own complete set: the usual step (it fetches nothing new)
    roots = [] if os.environ.get("EMESH_MODELS_DIR") else settings.project_roots
    if not extra and not roots:
        return False
    return weights.reuse(settings.models_dir, roots, extra, say) is not None


def step_pose_model(settings: config.Settings) -> None:
    dest = settings.models_dir / "rtmpose"
    if weights.zip_complete(settings.models_dir, "rtmpose"):
        say("RTMPose already downloaded.")
        return
    dest.mkdir(parents=True, exist_ok=True)
    say("Downloading RTMPose-m (50 MB) for finding joints when rigging...")
    zip_path = fetch_checked([RTMPOSE_URL], dest / "rtmpose-m.zip", pins.RTMPOSE_SHA256, "the RTMPose download")
    unzip(zip_path, dest)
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
    if zip_path.exists():
        try:  # a zip left by an earlier run is used only when it is the pinned one
            pins.check_file(zip_path, pins.BLENDER_SHA256, zip_path.name)
        except pins.HashMismatch:
            zip_path.unlink()
    if not zip_path.exists():
        say(f"Downloading portable Blender {config.BLENDER_VERSION} (about 400 MB) for rigging, animation and FBX...")
        fetch_checked([config.BLENDER_URL], zip_path, pins.BLENDER_SHA256, "the Blender download")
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


# The AMD path's check: E.Mesh's portable kernels go in place first (nvdiffrast, flex_gemm, cumesh and o_voxel's compiled
# half are not installed there), then the same imports.
VERIFY_ROCM = r"""
import os, sys, importlib, warnings
warnings.simplefilter("ignore")
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
failed = False
from emesh import portable
portable.install(os.path.join(sys.argv[1], "o-voxel"))
import torch
print(f"PyTorch {torch.__version__}, HIP {torch.version.hip}, card: {torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none'}")
for mod in ("trellis2.pipelines.trellis2_image_to_3d", "o_voxel.postprocess", "fast_simplification", "xatlas", "fastapi",
            "uvicorn", "trimesh"):
    try:
        importlib.import_module(mod)
        print("[OK]", mod)
    except Exception as e:
        print("[ERROR]", mod, type(e).__name__, e)
        failed = True
sys.exit(1 if failed or not torch.cuda.is_available() or not torch.version.hip else 0)
"""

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
    if weights.active_backend() == "rocm":
        r = subprocess.run([sys.executable, "-c", VERIFY_ROCM, str(settings.trellis_dir), str(REPO / "backend")],
                           creationflags=NO_WINDOW, env={**os.environ, "OPENCV_IO_ENABLE_OPENEXR": "1"})
        return r.returncode == 0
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
    if verdict.backend == "rocm":
        if sys.version_info[:2] != (3, 12):
            raise SystemExit(f"[setup] Needs Python 3.12 (AMD's PyTorch for Windows is built for it); this is "
                             f"{sys.version.split()[0]}.")
    elif sys.version_info[:2] != (3, 11):
        raise SystemExit(f"[setup] Needs Python 3.11 (the TRELLIS.2 wheels are built for it); this is {sys.version.split()[0]}.")

    choice = step_gpu()
    if args.check:
        return
    # Not finished until the last check below passes: a run stopped part-way (say after a model file was downloaded but
    # before it was checked) must not leave an earlier run's "finished" behind for the server to trust (review m8).
    config.write_local({"setup_done": False})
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
