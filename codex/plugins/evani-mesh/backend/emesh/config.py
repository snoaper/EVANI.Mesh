"""Per-user storage, independent of the checkout and Codex plugin cache."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
PINS = json.loads(Path(__file__).with_name("downloads.json").read_text("utf-8"))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def data_home() -> Path:
    if override := os.environ.get("EVANI_MESH_HOME"):
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Evani Mesh"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Evani Mesh"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "evani-mesh"


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.write("\n")
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def configure(**values) -> None:
    target = data_home() / "settings.json"
    save_json(target, {**read_json(target), **values})


def native_python(root: Path) -> Path:
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def native_worker(root: Path) -> Path:
    return root / "backend/emesh/engines/trellis2_worker.py"


def native_models(root: Path) -> Path:
    raw = read_json(root / "emesh.local.json").get("models_dir") or "models"
    return (root / raw).resolve()


def use_existing(folder: str) -> None:
    root = Path(folder).expanduser().resolve()
    for path in (native_worker(root), native_python(root), root / "vendor/trellis2/trellis2",
                 native_models(root) / "hf", root / "emesh.local.json"):
        if not path.exists():
            raise ValueError(f"Incomplete EVANI.Mesh installation. Missing {path}")
    if not read_json(root / "emesh.local.json").get("setup_done"):
        raise ValueError("Finish setting up EVANI.Mesh first.")
    configure(existing=str(root), engine="existing")


def find_blender(existing: Path | None, prefs: dict) -> Path:
    explicit = os.environ.get("EVANI_MESH_BLENDER") or prefs.get("blender")
    if explicit:
        return Path(explicit).expanduser().resolve()
    paths = []
    if existing:
        paths.append(existing / "vendor/blender/blender.exe")
    if sys.platform == "win32":
        parent = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        paths.extend(sorted(parent.glob("Blender 4.5*/blender.exe"), reverse=True))
        paths.extend(sorted(parent.glob("Blender */blender.exe"), reverse=True))
    elif sys.platform == "darwin":
        paths.extend(Path(d) / "Blender.app/Contents/MacOS/Blender" for d in ("/Applications", Path.home() / "Applications"))
    binary = shutil.which("blender")
    if binary:
        paths.append(Path(binary))
    return next((p for p in paths if p.is_file()), data_home() / "blender" / "blender")


@dataclass(frozen=True)
class Settings:
    home: Path
    blender: Path
    models_dir: Path
    anim_library: Path
    existing: Path | None
    engine: str
    runtime: Path | None
    backend: str
    weights: Path
    precision: str
    gpu_index: int
    port: int

    @property
    def outputs_dir(self):
        return self.home

    @property
    def jobs_dir(self):
        return self.home / "jobs"

    @property
    def job_log(self):
        return self.home / "logs"

    @property
    def native_ready(self) -> bool:
        return bool(self.existing and native_worker(self.existing).is_file()
                    and native_python(self.existing).is_file() and native_models(self.existing).is_dir())

    @property
    def gguf_ready(self) -> bool:
        return bool(self.runtime and self.runtime.is_file() and
                    all((self.weights / name).is_file() and (self.weights / name).stat().st_size == spec["size"]
                        for name, spec in weight_specs(self.precision).items()))

    def available(self) -> dict[str, str]:
        result = {}
        if self.gguf_ready:
            result["gguf"] = self.backend.upper() if self.backend != "metal" else "Metal"
        if self.native_ready:
            data = read_json(self.existing / "emesh.local.json")
            result["existing"] = "ROCm" if data.get("backend") == "rocm" else "CUDA"
        return result


def weight_specs(precision: str) -> dict:
    prefix = "" if precision == "f16" else precision
    result = {k.rsplit("/", 1)[-1]: v for k, v in PINS["weights"].items()
              if k.rpartition("/")[0] == prefix}
    if len(result) != 10:
        raise ValueError("Choose q4, q8 or f16 for the weight precision.")
    return result


def load() -> Settings:
    home = data_home()
    p = read_json(home / "settings.json")
    root = Path(p["existing"]) if p.get("existing") else None
    runtime = p.get("runtime")
    models = home / "models"
    if root and (native_models(root) / "rtmpose").is_dir() and not (models / "rtmpose").is_dir():
        models = native_models(root)
    precision = p.get("precision", "q8")
    index = int(os.environ.get("EVANI_MESH_GPU", p.get("gpu_index", 0)))
    if index < 0:
        raise ValueError("EVANI_MESH_GPU must be zero or a positive GPU index.")
    library=home/"animations"
    if root and not (library/"manifest.json").is_file():
        bundled=root/"library"/"animations"/"meshy"
        if (bundled/"manifest.json").is_file():
            library=bundled
    return Settings(home=home, blender=find_blender(root, p), models_dir=models,
                    anim_library=Path(p.get("library") or library),
                    existing=root, engine=p.get("engine", "gguf"),
                    runtime=Path(runtime) if runtime else None,
                    weights=Path(p.get("weights") or home / "models" / precision),
                    backend=p.get("backend", ""), precision=precision, gpu_index=index,
                    port=int(os.environ.get("EVANI_MESH_PORT", 8933)))


def host_target(system=None, machine=None) -> str:
    platform_name = system or sys.platform
    arch = (machine or platform.machine()).lower()
    if platform_name == "darwin" and arch in ("arm64", "aarch64"):
        return "macos-arm64"
    if platform_name in ("win32", "linux") and arch in ("x86_64", "amd64"):
        return "windows-x64" if platform_name == "win32" else "linux-x64"
    raise ValueError("GPU setup supports Windows or Linux x64 and native Apple silicon macOS.")
