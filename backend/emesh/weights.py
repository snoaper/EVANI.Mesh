"""Are E.Mesh's model weights all on this PC, and can a new install use the ones another E.Mesh already downloaded?

E.Mesh is one install for the whole of Evani.App, but a PC can still end up with a second copy (Evani.App's own
E.Mesh folder next to an older project folder that holds E.Mesh). The weights are about 18 GB, so a new install takes
up a complete set it finds instead of downloading it again: setup writes that folder as its models_dir and never
downloads into it or changes it (it is another install's; "models_shared" in emesh.local.json says so).

Standard library only (setup imports it before any package is installed). Nothing here writes or runs anything.
"""
from __future__ import annotations

import json
import re
import os
from pathlib import Path

from emesh import pins

TRELLIS2_HF_REPO = "microsoft/TRELLIS.2-4B"
EXTRA = ("dinov3", "RMBG-2.0")


def _snapshots(hub: Path, repo: str) -> list[Path]:
    """The cached snapshot of repo at its pinned commit (pins.HF_REVISIONS): a set downloaded at another commit, or a
    repo with no pin, does not count, so a new install never takes up weights other than the pinned ones."""
    rev = pins.HF_REVISIONS.get(repo)
    snap = hub / ("models--" + repo.replace("/", "--")) / "snapshots" / rev if rev else None
    return [snap] if snap and snap.is_dir() else []


def _has(hub: Path, repo: str, name: str) -> bool:
    return any((s / f"{name}.json").is_file() and (s / f"{name}.safetensors").is_file() for s in _snapshots(hub, repo))


def complete(models_dir: Path | str) -> bool:
    """Every file setup's weights step fetches is there: TRELLIS.2-4B (pipeline.json and each model it names, looked up
    the way setup's HF_SCRIPT does), dinov3 and RMBG-2.0, and RTMPose."""
    root = Path(models_dir)
    hub = root / "hf" / "hub"
    pipeline = None
    for snap in _snapshots(hub, TRELLIS2_HF_REPO):
        try:
            pipeline = json.loads((snap / "pipeline.json").read_text(encoding="utf-8"))
            break
        except (OSError, ValueError):
            continue
    if not isinstance(pipeline, dict):
        return False
    try:
        models = pipeline["args"]["models"]
    except (KeyError, TypeError):
        return False
    if not isinstance(models, dict) or not models:
        return False
    for path in models.values():
        found = False
        for full in (f"{TRELLIS2_HF_REPO}/{path}", str(path)):
            parts = full.split("/")
            if len(parts) < 3:
                continue
            if _has(hub, "/".join(parts[:2]), "/".join(parts[2:])):
                found = True
                break
        if not found:
            return False
    if not all((root / "MODELS" / name / "model.safetensors").is_file() for name in EXTRA):
        return False
    return any(root.joinpath("rtmpose").glob("**/end2end.onnx"))


def _models_dir_of(install: Path) -> Path:
    """Where an E.Mesh install keeps its weights: its emesh.local.json's models_dir, else its models folder."""
    try:
        local = json.loads((install / "emesh.local.json").read_text(encoding="utf-8"))
        if isinstance(local, dict) and isinstance(local.get("models_dir"), str) and local["models_dir"].strip():
            return Path(local["models_dir"])
    except (OSError, ValueError):
        pass
    return install / "models"


def is_install(folder: Path) -> bool:
    return (folder / "emesh.cmd").is_file() and (folder / "backend" / "emesh" / "launcher.py").is_file()


EMESH_NAME = re.compile(r"^(?:evani[ ._-]?mesh|e[ ._-]?mesh)$", re.IGNORECASE)


def candidates(roots: list[Path], extra: list[Path] | None = None) -> list[Path]:
    """Weights folders to look at, in order: EMESH_REUSE_MODELS_FROM (';'-separated weights folders or E.Mesh folders),
    then each E.Mesh install directly inside a project root (EMESH_PROJECT_ROOTS: Evani.App's project folders' parents).
    Only folders named like E.Mesh's own (EVANI.Mesh, E.Mesh, evani-mesh, ...) are looked into: every other project folder
    (and anything private beside them) is never opened."""
    out: list[Path] = []
    for p in extra or []:
        out.append(_models_dir_of(p) if is_install(p) else p)
    for root in roots:
        try:
            kids = sorted(c for c in root.iterdir() if EMESH_NAME.match(c.name) and c.is_dir())
        except OSError:
            continue
        out.extend(_models_dir_of(k) for k in kids if is_install(k))
    return out


def find_donor(own: Path, roots: list[Path], extra: list[Path] | None = None) -> Path | None:
    """A complete set of weights from another E.Mesh on this PC (never this install's own folder), or None."""
    key = lambda p: os.path.normcase(os.path.abspath(str(p)))  # noqa: E731
    mine = key(own)
    seen: set[str] = set()
    for cand in candidates(roots, extra):
        k = key(cand)
        if k == mine or k in seen:
            continue
        seen.add(k)
        if complete(cand):
            return Path(os.path.abspath(str(cand)))
    return None


def reuse_from_env() -> list[Path]:
    raw = os.environ.get("EMESH_REUSE_MODELS_FROM", "")
    return [Path(p.strip().strip('"')) for p in raw.split(";") if p.strip().strip('"')]
