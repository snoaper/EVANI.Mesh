"""Install the optional, content-pinned TRELLIS.2 CLI, GGUF weights, or pose model.

The Codex plugin and its viewer run independently of this module. Only the local
CLI can install software. No web request, GLB or image can select an executable.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config
from .config import NO_WINDOW, PINS

MiB = 1 << 20


def log(text: str):
    print(text, file=sys.stderr, flush=True)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified(path: Path, spec: dict) -> bool:
    return path.is_file() and (not spec.get("size") or path.stat().st_size == spec["size"]) and digest(path) == spec["sha256"]


def fetch(url: str, dest: Path, spec: dict) -> Path:
    """Resume interrupted downloads. Promote only files matching the pinned SHA-256."""
    if not url.startswith("https://"):
        raise ValueError("A download must use HTTPS.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if verified(dest, spec):
        log(f"Verified {dest.name}")
        return dest
    if dest.exists():
        raise ValueError(f"{dest} does not match the pinned release. Move it aside before retrying.")
    part = dest.with_suffix(dest.suffix + ".part")
    size = spec.get("size", 0)
    for attempt in range(4):
        have = part.stat().st_size if part.is_file() else 0
        if have and size and have >= size:
            if verified(part, spec):
                break
            part.unlink()
            have = 0
        headers = {"User-Agent": "EvaniMesh/1.1", "Accept-Encoding": "identity"}
        if have:
            headers["Range"] = f"bytes={have}-"
        log(f"Downloading {dest.name} ({have // MiB} of {size // MiB or '?'} MiB)")
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=120) as response:
                if not response.url.startswith("https://"):
                    raise ValueError("Refusing a non-HTTPS redirect.")
                resume = response.status == 206 and have > 0
                if resume and not response.headers.get("Content-Range", "").startswith(f"bytes {have}-"):
                    raise ValueError("Mismatched server range while resuming.")
                limit = size or 128 * MiB
                with part.open("ab" if resume else "wb") as target:
                    while chunk := response.read(2 * MiB):
                        if target.tell() + len(chunk) > limit:
                            raise ValueError(f"{dest.name} exceeds its pinned size.")
                        target.write(chunk)
            if not verified(part, spec):
                if size and part.stat().st_size < size:
                    raise OSError("Transfer interrupted.")
                part.unlink()
                raise ValueError(f"SHA-256 mismatch for {dest.name}. No file installed.")
            break
        except (OSError, urllib.error.URLError) as exc:
            if attempt == 3:
                raise RuntimeError(f"Could not finish {dest.name}: {exc}. Run setup again to resume.") from exc
            time.sleep(2 ** attempt)
    os.replace(part, dest)
    return dest


def gpu_names() -> list[str]:
    """Informational only. Successful inference is the device check."""
    def output(args):
        try:
            result = subprocess.run(args, timeout=6, capture_output=True, text=True, errors="replace",
                                    creationflags=NO_WINDOW)
            return result.stdout.strip() if result.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    if sys.platform == "darwin":
        return [output(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.machine()]
    names = output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]).splitlines()
    if sys.platform == "win32":
        names += output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                         "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"]).splitlines()
    else:
        names += [s for s in output(["lspci"]).splitlines() if any(k in s for k in ("VGA", "3D controller", "Display controller"))]
    return list(dict.fromkeys(n.strip() for n in names if n.strip()))


def choose_backend(target: str, names: list[str], requested: str = "auto") -> str:
    if target == "macos-arm64":
        if requested not in ("auto", "metal"):
            raise ValueError("Use Metal on Apple silicon.")
        return "metal"
    if target not in ("windows-x64", "linux-x64"):
        raise ValueError("Unsupported platform.")
    if requested == "auto":
        return "cuda" if any("nvidia" in n.lower() for n in names) else "vulkan"
    if requested not in ("cuda", "cuda12", "vulkan", "rocm"):
        raise ValueError("Use cuda, cuda12, vulkan or rocm on Windows and Linux.")
    return requested


def runtime_name(target: str, backend: str) -> str:
    ext = "zip" if target == "windows-x64" else "tar.gz"
    return f"trellis-{backend}-{target}.{ext}"


def install_archive(archive: Path, destination: Path) -> None:
    """Only flat DLLs/CLI binaries are used on Windows. Linux also needs .so symlinks."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename
                if "/" in name or "\\" in name or ":" in name or not (name.endswith(".dll") or name == "trellis-cli.exe"):
                    continue
                with z.open(info) as inp, (destination / name).open("xb") as out:
                    shutil.copyfileobj(inp, out)
    else:
        with tarfile.open(archive, "r:gz") as t:
            t.extractall(destination, filter="data")
        (destination / "trellis-cli").chmod(0o755)


def metal_commands(source: Path, build: Path) -> list[list[str]]:
    return [
        ["cmake", "-S", str(source), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
         "-DCMAKE_OSX_ARCHITECTURES=arm64", "-DGGML_METAL=ON", "-DGGML_METAL_EMBED_LIBRARY=ON",
         "-DBUILD_SHARED_LIBS=OFF", "-DGGML_OPENMP=OFF", "-DTRELLIS_WEBP=OFF"],
        ["cmake", "--build", str(build), "--target", "trellis-cli", "--parallel", "4", "--config", "Release"],
    ]


def build_metal(cache: Path, destination: Path) -> None:
    if not shutil.which("cmake") or not shutil.which("clang++"):
        raise RuntimeError("The Metal build needs CMake and Apple Command Line Tools for Xcode.")
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        tmp = Path(tmp)
        for repo, rev in (("trellis.cpp", PINS["source_commit"]), ("ggml", PINS["ggml_commit"])):
            archive = fetch(f"https://codeload.github.com/pwilkin/{repo}/tar.gz/{rev}",
                            cache / f"{repo}-{rev}.tar.gz", PINS["sources"][repo])
            with tarfile.open(archive, "r:gz") as t:
                t.extractall(tmp, filter="data")
        source = tmp / ("trellis.cpp-" + PINS["source_commit"])
        shutil.copytree(tmp / ("ggml-" + PINS["ggml_commit"]), source / "thirdparty/ggml", dirs_exist_ok=True)
        for cmd in metal_commands(source, tmp / "build"):
            subprocess.run(cmd, check=True, stdout=sys.stderr)
        shutil.copy2(tmp / "build/trellis-cli", destination / "trellis-cli")


def smoke_cli(binary: Path) -> None:
    result = subprocess.run([str(binary), "--help"], cwd=binary.parent, timeout=60, capture_output=True, creationflags=NO_WINDOW)
    help_text = result.stderr + result.stdout
    if b"--require-gpu" not in help_text or b"--webp" not in help_text:
        raise RuntimeError(f"The TRELLIS CLI could not start (exit {result.returncode}). Check runtime libraries and drivers.")


def install_runtime(backend: str, target: str) -> Path:
    home = config.data_home()
    runtime = home / "runtimes" / PINS["release"] / f"{backend}-{target}"
    name = "trellis-cli.exe" if target == "windows-x64" else "trellis-cli"
    if runtime.exists():
        check_runtime(runtime / name)
        return runtime / name
    runtime.parent.mkdir(parents=True, exist_ok=True)
    cache = home / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime.parent) as temp:
        dest = Path(temp) / "runtime"
        dest.mkdir()
        if backend == "metal":
            build_metal(cache, dest)
        else:
            filename = runtime_name(target, backend)
            url = f'https://github.com/{PINS["repository"]}/releases/download/{PINS["release"]}/{filename}'
            archive = fetch(url, cache / f'{PINS["release"]}-{filename}', PINS["runtimes"][filename])
            install_archive(archive, dest)
        smoke_cli(dest / name)
        config.save_json(dest / "checksums.json", {p.name: digest(p) for p in dest.iterdir() if p.is_file()})
        dest.rename(runtime)
    return runtime / name


def check_runtime(binary: Path):
    hashes = config.read_json(binary.parent / "checksums.json")
    if binary.name not in hashes or any(Path(name).name != name or not verified(binary.parent / name, {"sha256": sha})
                                        for name, sha in hashes.items()):
        raise RuntimeError("Runtime integrity check failed. Move the runtime folder aside and rerun setup.")
    smoke_cli(binary)


def install_pose():
    spec = PINS["pose"]
    home = config.data_home()
    target = home / "models/rtmpose/end2end.onnx"
    if verified(target, {"sha256": spec["model_sha256"]}):
        return target
    archive = fetch(spec["url"], home / "downloads/rtmpose.zip", spec)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        name, = [s for s in zf.namelist() if s.endswith("/end2end.onnx")]
        temp = target.with_suffix(".part")
        with zf.open(name) as inp, temp.open("wb") as out:
            shutil.copyfileobj(inp, out)
        if digest(temp) != spec["model_sha256"]:
            raise ValueError("RTMPose checksum mismatch.")
        os.replace(temp, target)
    return target


def plan(backend="auto", precision="q8"):
    target = config.host_target()
    names = gpu_names()
    backend = choose_backend(target, names, backend)
    artifacts = list(PINS["sources"].values()) if backend == "metal" else [PINS["runtimes"][runtime_name(target, backend)]]
    return {"target": target, "gpus": names, "backend": backend, "precision": precision,
            "release": PINS["release"], "runtime_bytes": sum(x["size"] for x in artifacts),
            "weight_bytes": sum(spec["size"] for spec in config.weight_specs(precision).values()),
            "weights": "https://huggingface.co/" + PINS["weights_repo"],
            "terms": "https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md"}


def setup(backend="auto", precision="q8", runtime_only=False):
    choice = plan(backend, precision)
    log(json.dumps(choice, indent=2))
    home = config.data_home()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    weights = home / "models" / precision
    specs = config.weight_specs(precision)
    needed = sum(spec["size"] for name, spec in specs.items() if not (weights / name).exists())
    if not runtime_only and shutil.disk_usage(home).free < needed + 3 * 1024**3:
        raise RuntimeError("Make space for the remaining weights and 3 GiB of working files.")
    cli = install_runtime(choice["backend"], choice["target"])
    if runtime_only:
        return {"runtime": str(cli), "weights_installed": False}
    prefix = "" if precision == "f16" else precision + "/"
    base = f'https://huggingface.co/{PINS["weights_repo"]}/resolve/{PINS["weights_commit"]}/'
    for name, spec in specs.items():
        fetch(base + prefix + name, weights / name, spec)
    config.configure(runtime=str(cli), engine="gguf", weights=str(weights), precision=precision,
                     backend=choice["backend"])
    return {"runtime": str(cli), "weights_installed": True, **choice}


def verify_setup():
    settings = config.load()
    if not settings.runtime:
        raise ValueError("Run setup first.")
    check_runtime(settings.runtime)
    for name, spec in config.weight_specs(settings.precision).items():
        if not verified(settings.weights / name, spec):
            raise ValueError(f"Invalid GGUF weight: {name}")
    return {"verified": True, "backend": settings.backend, "precision": settings.precision}
