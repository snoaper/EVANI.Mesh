"""A new E.Mesh install takes up the model weights another E.Mesh on this PC already downloaded (backend/emesh/weights.py,
setup.py reuse_weights), and never downloads into or changes that other install's folder.

Everything is made in the test's own folder (fake weights: tiny files in the Hugging Face cache layout); the owner's own
emesh.local.json and models are never read or written.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from emesh import config, pins, weights

REPO = Path(__file__).resolve().parents[1]
MODELS = {
    "sparse_structure_decoder": "microsoft/TRELLIS-image-large/ckpts/ss_dec",
    "shape_flow": "ckpts/shape_flow",
}


def make_weights(models: Path, skip: str | None = None, revisions: dict | None = None) -> Path:
    revs = revisions or pins.HF_REVISIONS
    hub = models / "hf" / "hub"
    main = hub / "models--microsoft--TRELLIS.2-4B" / "snapshots" / revs["microsoft/TRELLIS.2-4B"]
    main.mkdir(parents=True)
    (main / "pipeline.json").write_text(json.dumps({"args": {"models": MODELS}}), encoding="utf-8")
    for name in ("ckpts/shape_flow",):
        for ext in (".json", ".safetensors"):
            if f"{name}{ext}" != skip:
                (main / f"{name}{ext}").parent.mkdir(parents=True, exist_ok=True)
                (main / f"{name}{ext}").write_text("x")
    large = hub / "models--microsoft--TRELLIS-image-large" / "snapshots" / revs["microsoft/TRELLIS-image-large"] / "ckpts"
    large.mkdir(parents=True)
    for ext in (".json", ".safetensors"):
        (large / f"ss_dec{ext}").write_text("x")
    for extra in weights.EXTRA:
        (models / "MODELS" / extra).mkdir(parents=True)
        (models / "MODELS" / extra / "model.safetensors").write_text("x")
    pose = models / "rtmpose" / "v1" / "onnx"
    pose.mkdir(parents=True)
    (pose / "end2end.onnx").write_text("x")
    return models


def make_install(folder: Path, models: Path | None = None) -> Path:
    (folder / "backend" / "emesh").mkdir(parents=True)
    (folder / "emesh.cmd").write_text("@echo off\n")
    (folder / "backend" / "emesh" / "launcher.py").write_text("")
    if models:
        (folder / "emesh.local.json").write_text(json.dumps({"models_dir": str(models)}), encoding="utf-8")
    return folder


def test_complete_needs_every_file(tmp_path):
    assert weights.complete(make_weights(tmp_path / "a"))
    assert not weights.complete(make_weights(tmp_path / "b", skip="ckpts/shape_flow.safetensors"))
    assert not weights.complete(tmp_path / "none")


def test_only_the_pinned_revisions_count(tmp_path):
    """A set downloaded at another Hugging Face commit is not taken up: setup downloads the pinned one instead."""
    other = {repo: "0" * 40 for repo in pins.HF_REVISIONS}
    assert not weights.complete(make_weights(tmp_path / "old", revisions=other))
    assert weights.find_donor(tmp_path / "mine", [], [tmp_path / "old"]) is None
    c = make_weights(tmp_path / "c")
    (c / "MODELS" / "dinov3" / "model.safetensors").unlink()
    assert not weights.complete(c)


def test_finds_another_install_s_weights_but_never_its_own(tmp_path):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    make_weights(roots / "EVANI.Mesh" / "models")
    make_install(roots / "E.Mesh")  # an E.Mesh folder with no weights: skipped
    make_install(roots / "Other")  # not named like E.Mesh: never looked into
    make_weights(roots / "Other" / "models")
    own = tmp_path / "LocalAppData" / "E.Mesh" / "models"
    assert weights.find_donor(own, [roots]) == (roots / "EVANI.Mesh" / "models").resolve()
    assert weights.find_donor(roots / "EVANI.Mesh" / "models", [roots]) is None
    assert all("Other" not in str(c) for c in weights.candidates([roots]))
    # An install that keeps its weights elsewhere (its emesh.local.json models_dir) is followed there.
    elsewhere = make_weights(tmp_path / "D" / "weights")
    make_install(tmp_path / "p2" / "evani-mesh", elsewhere)
    assert weights.find_donor(own, [tmp_path / "p2"]) == elsewhere.resolve()
    # A plain folder that isn't an E.Mesh install is never looked into, only EMESH_REUSE_MODELS_FROM names folders.
    assert weights.find_donor(own, [tmp_path / "D"]) is None
    assert weights.find_donor(own, [], [tmp_path / "D" / "weights"]) == elsewhere.resolve()


@pytest.fixture
def setup_mod(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path / "emesh.local.json")
    monkeypatch.delenv("EMESH_MODELS_DIR", raising=False)
    monkeypatch.delenv("EMESH_REUSE_MODELS_FROM", raising=False)
    spec = importlib.util.spec_from_file_location("emesh_setup_under_test", REPO / "setup" / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _settings(models: Path, roots: list[Path]) -> config.Settings:
    return config.Settings(models_dir=models, outputs_dir=models.parent / "out", port=8959, project_roots=roots,
                           blender=models.parent / "blender.exe")


def test_setup_takes_up_the_weights_and_never_writes_there(setup_mod, tmp_path):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    donor = make_weights(roots / "EVANI.Mesh" / "models")
    before = sorted((p.relative_to(donor), p.stat().st_mtime_ns) for p in donor.rglob("*"))
    s = _settings(tmp_path / "new" / "models", [roots])
    assert setup_mod.reuse_weights(s) is True
    local = json.loads(config.LOCAL_CONFIG.read_text(encoding="utf-8"))
    assert Path(local["models_dir"]) == donor.resolve() and local["models_shared"] is True
    # A second setup run: still shared, nothing to download.
    assert setup_mod.reuse_weights(_settings(donor.resolve(), [roots])) is True
    assert sorted((p.relative_to(donor), p.stat().st_mtime_ns) for p in donor.rglob("*")) == before


def test_a_shared_set_that_broke_is_left_alone(setup_mod, tmp_path):
    donor = make_weights(tmp_path / "donor")
    config.write_local({"models_dir": str(donor), "models_shared": True})
    (donor / "rtmpose" / "v1" / "onnx" / "end2end.onnx").unlink()
    s = _settings(donor, [])
    assert setup_mod.reuse_weights(s) is False  # the usual download step runs...
    assert s.models_dir == (config.REPO / "models").resolve()  # ...into this install's own folder, not the other one
    assert json.loads(config.LOCAL_CONFIG.read_text(encoding="utf-8"))["models_shared"] is False


def test_own_complete_weights_or_a_chosen_folder_keep_the_usual_step(setup_mod, tmp_path, monkeypatch):
    own = make_weights(tmp_path / "own")
    assert setup_mod.reuse_weights(_settings(own, [])) is False
    monkeypatch.setenv("EMESH_MODELS_DIR", str(tmp_path / "chosen"))
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    make_weights(roots / "EVANI.Mesh" / "models")
    assert setup_mod.reuse_weights(_settings(tmp_path / "chosen", [roots])) is False
    assert not config.LOCAL_CONFIG.exists()


def test_the_real_weights_on_this_pc_count_as_complete():
    """Read only: the owner's own downloaded weights pass the check a new install would use (skipped elsewhere)."""
    owner = Path(r"C:\VibeArea\EVANI.Mesh\models")
    if not (owner / "hf").exists():
        pytest.skip("no E.Mesh weights on this PC")
    assert weights.complete(owner)
