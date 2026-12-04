"""Slow tests that use the real tools: the graphics card (TRELLIS.2, offline) and Blender (rigging, FBX).

  .venv\\Scripts\\python -m pytest -m gpu       (needs `emesh setup` to have downloaded the weights)
  .venv\\Scripts\\python -m pytest -m blender   (needs the portable Blender from setup)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from emesh import config, export
from emesh.jobs import JobStore

DATA = Path(__file__).parent / "data"
REPO = Path(__file__).resolve().parents[1]


def _khronos(glb: Path) -> dict:
    r = subprocess.run(["node", str(REPO / "tests" / "validate_glb.mjs"), str(glb)], capture_output=True, text=True,
                       cwd=REPO, timeout=300)
    out = json.loads(r.stdout)[0]
    assert r.returncode == 0, out
    return out


def _settings(tmp_path) -> config.Settings:
    s = config.load()
    s.outputs_dir = tmp_path / "outputs"
    return s


@pytest.mark.gpu
def test_generate_offline_on_the_card(tmp_path, monkeypatch):
    """A real picture-to-3D run with the hub offline and a dead proxy: any web call would fail the run."""
    from emesh.engines.trellis2 import Trellis2Engine

    s = _settings(tmp_path)
    if not (s.hf_home / "hub").exists():
        pytest.skip("weights not downloaded")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    eng = Trellis2Engine(s)
    picture = Path(os.environ.get("EMESH_TEST_PICTURE", DATA / "figure.png"))
    out = tmp_path / "job"
    seen = []
    try:
        r = eng.generate(str(picture), str(out), {"quality": "fast", "seed": 1, "texture_size": 1024, "decimation": 100000},
                         lambda p, st: seen.append((p, st)))
    finally:
        eng.shutdown()
    glb = Path(r["glb"])
    assert r["offline"] is True and r["network_blocked"] == []
    assert len(seen) > 10 and seen[-1][0] > 0.8
    info = export.glb_info(glb)
    assert info["pbr"] and info["has_base_color_texture"] and info["textures"] >= 1
    stats = export.mesh_stats(glb)
    assert stats["faces"] > 1000 and stats["textured"]
    assert _khronos(glb)["errors"] == 0


@pytest.mark.blender
def test_rig_and_animated_exports(tmp_path):
    from emesh.rig import rig_model

    s = _settings(tmp_path)
    if not s.blender.exists():
        pytest.skip("Blender not installed")
    store = JobStore(tmp_path / "jobs")
    m = store.new_model("mannequin", {})
    shutil.copyfile(DATA / "mannequin.glb", m.path / "model.glb")
    m.files["glb"] = "model.glb"
    r = rig_model(s, m, {}, lambda p, st: None)
    assert r["joints_from"] == "pose"
    assert set(r["clips"]) == {"Idle", "Walk", "Wave", "Jump"}
    assert r["coverage"] > 0.98
    rigged = m.path / "rigged.glb"
    info = export.glb_info(rigged)
    assert info["skins"] == 1 and info["joints"] == 22 and len(info["animations"]) == 4
    assert info["has_base_color_texture"]
    assert _khronos(rigged)["errors"] == 0
    fbx = export.glb_to_fbx(s.blender, rigged, m.path / "rigged.fbx", s.outputs_dir / "logs" / "blender.log")
    assert fbx.stat().st_size > 50_000
    assert fbx.read_bytes()[:18] == b"Kaydara FBX Binary"
    objzip = export.glb_to_obj_zip(m.path / "model.glb", m.path / "model_obj.zip")
    assert objzip.stat().st_size > 1000


@pytest.mark.blender
def test_rig_refuses_a_box(tmp_path):
    import trimesh

    from emesh.rig import rig_model

    s = _settings(tmp_path)
    if not s.blender.exists():
        pytest.skip("Blender not installed")
    store = JobStore(tmp_path / "jobs")
    m = store.new_model("box", {})
    trimesh.creation.box(extents=(1, 1, 1)).export(m.path / "model.glb")
    m.files["glb"] = "model.glb"
    with pytest.raises(RuntimeError, match="standing character"):
        rig_model(s, m, {}, lambda p, st: None)
    assert "rigged" not in m.files
    time.sleep(0)


@pytest.mark.blender
def test_box_is_not_a_character_and_rigging_it_ends_calmly(tmp_path):
    """The check after making a model marks a box as not a character (the page greys out Rig), and a rig asked
    for anyway ends as 'done' with a refusal, not as a red failure."""
    import trimesh

    from emesh.jobs import TaskQueue
    from emesh.server import App

    s = _settings(tmp_path)
    if not s.blender.exists():
        pytest.skip("Blender not installed")
    s.outputs_dir = tmp_path / "outputs"
    app = App(s, "mock")
    m = app.store.new_model("box", {})
    trimesh.creation.box(extents=(1, 1, 1)).export(m.path / "model.glb")
    m.files["glb"] = "model.glb"
    app.check_character(m)
    assert m.result["character"]["standing"] is False
    assert "can't be rigged" in m.result["character"]["reason"]

    mannequin = app.store.new_model("mannequin", {})
    shutil.copyfile(DATA / "mannequin.glb", mannequin.path / "model.glb")
    mannequin.files["glb"] = "model.glb"
    app.check_character(mannequin)
    assert mannequin.result["character"]["standing"] is True

    assert isinstance(app.queue, TaskQueue)
    r = app.task_rig(m, {}, lambda p, st: None)
    assert r == {"refused": m.result["character"]["reason"]} and "rigged" not in m.files
