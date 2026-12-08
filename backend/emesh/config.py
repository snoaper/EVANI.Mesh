"""E.Mesh settings: folders, port and machine choices.

Only the standard library is used here, so setup can import it before any package is installed.

Every folder can be moved with one environment variable (or the same key in emesh.local.json):
  EMESH_MODELS_DIR    where the model weights live          (default: <repo>/models)
  EMESH_OUTPUTS_DIR   server logs and job index             (default: <repo>/outputs)
  EMESH_PROJECT_DIR   project for HTTP model outputs        (default: <repo>)
  EMESH_PORT          the local web server's port           (default: 8931)
  EMESH_PROJECT_ROOTS folders holding Evani projects, ';'-separated; the E.Mesh tab's
                      requests are picked up from projects inside them (default: the repo's parent)
  EMESH_BLENDER       blender.exe used for rigging, animation and FBX (default: <repo>/vendor/blender)
  EMESH_COLOUR_MATCH  0 to keep each texture exactly as the model baked it (default 1: the picture is painted
                      onto the parts of the model it shows, with its glow; see projection.py)
  EMESH_ANIM_LIBRARY  the animation library rigged characters can pick clips from (manifest.json and clips/;
                      default: <repo>/library/animations/meshy)
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LOCAL_CONFIG = REPO / "emesh.local.json"
DEFAULT_PORT = 8931

# The Windows build of TRELLIS.2 that setup fetches (MIT licence), pinned to a tested commit.
TRELLIS2_REPO = "https://github.com/IgorAherne/TRELLIS.2-stableprojectorz.git"
TRELLIS2_COMMIT = "e7252619396546b93bf1a3e1f9f0406218e195a6"
TRELLIS2_HF_REPO = "microsoft/TRELLIS.2-4B"

BLENDER_VERSION = "4.5.17"
BLENDER_URL = f"https://download.blender.org/release/Blender4.5/blender-{BLENDER_VERSION}-windows-x64.zip"


def read_local() -> dict:
    try:
        return json.loads(LOCAL_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_local(values: dict) -> None:
    data = read_local()
    data.update(values)
    LOCAL_CONFIG.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _setting(env: str, key: str, default):
    value = os.environ.get(env)
    if value:
        return value
    value = read_local().get(key)
    return value if value not in (None, "") else default


@dataclass
class Settings:
    models_dir: Path
    outputs_dir: Path
    port: int
    project_roots: list[Path]
    blender: Path
    vendor_dir: Path = REPO / "vendor"
    engine: str = "trellis2"
    quality_default: str = "standard"
    machine: dict = field(default_factory=dict)
    colour_match: bool = True
    anim_library: Path = REPO / "library" / "animations" / "meshy"
    project_dir: Path | None = None

    @property
    def trellis_dir(self) -> Path:
        return self.vendor_dir / "trellis2"

    @property
    def hf_home(self) -> Path:
        return self.models_dir / "hf"

    @property
    def extra_models_dir(self) -> Path:
        # The TRELLIS.2 build looks for MODELS/dinov3 and MODELS/RMBG-2.0 under its working folder.
        return self.models_dir / "MODELS"

    @property
    def jobs_dir(self) -> Path:
        return self.outputs_dir / "jobs"

    @property
    def inbox_dir(self) -> Path:
        return REPO / "inbox"


def project_roots(raw) -> list[Path]:
    """The folders whose subfolders are projects (each project keeps its tab files in <project>/.evani/tabs/emesh).

    EMESH_PROJECT_ROOTS is ';'-separated (Evani.App writes it that way: the parent folder of each of its projects, then
    any the owner set himself); emesh.local.json may hold the same text or a list. Blank entries and quotes around a
    path are dropped, and a folder named twice counts once (case does not matter on Windows)."""
    parts = [str(r) for r in raw] if isinstance(raw, list) else str(raw).split(";")
    out: list[Path] = []
    seen: set[str] = set()
    for part in parts:
        part = part.strip().strip('"').strip()
        if not part:
            continue
        key = os.path.normcase(os.path.normpath(part))
        if key not in seen:
            seen.add(key)
            out.append(Path(part))
    return out


def load() -> Settings:
    local = read_local()
    roots = project_roots(_setting("EMESH_PROJECT_ROOTS", "project_roots", str(REPO.parent)))
    return Settings(
        models_dir=Path(_setting("EMESH_MODELS_DIR", "models_dir", REPO / "models")).resolve(),
        outputs_dir=Path(_setting("EMESH_OUTPUTS_DIR", "outputs_dir", REPO / "outputs")).resolve(),
        port=int(_setting("EMESH_PORT", "port", DEFAULT_PORT)),
        project_roots=roots,
        blender=Path(_setting("EMESH_BLENDER", "blender", REPO / "vendor" / "blender" / "blender.exe")),
        engine=str(_setting("EMESH_ENGINE", "engine", "trellis2")),
        quality_default=str(local.get("quality_default", "standard")),
        machine=local.get("machine", {}),
        colour_match=str(_setting("EMESH_COLOUR_MATCH", "colour_match", "1")).strip().lower() not in ("0", "false", "no", "off"),
        anim_library=Path(_setting("EMESH_ANIM_LIBRARY", "anim_library", REPO / "library" / "animations" / "meshy")).resolve(),
        project_dir=Path(_setting("EMESH_PROJECT_DIR", "project_dir", REPO)).resolve(),
    )


def offline_env(settings: Settings) -> dict:
    """Environment for every model run: weights from the local folder only, no calls home."""
    return {
        "HF_HOME": str(settings.hf_home),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_DATASETS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
        "GRADIO_ANALYTICS_ENABLED": "False",
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
    }
