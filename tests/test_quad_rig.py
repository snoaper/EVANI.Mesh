"""Four-legged rigging end to end in Blender (rig check, quadruped skeleton, skin, generated gaits).

  .venv\\Scripts\\python -m pytest -m blender tests/test_quad_rig.py

The models are the decimated horse and armchair in tests/data/quadruped_shapes.npz (Blender coordinates: Z up,
head toward -Y), written out as GLB files first.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from emesh import config, export
from emesh.jobs import JobStore

DATA = Path(__file__).parent / "data" / "quadruped_shapes.npz"
GAITS = {"Idle", "Walk", "Trot", "Canter", "Gallop", "Jump"}


def _model(tmp_path, name):
    import trimesh

    s = config.load()
    s.outputs_dir = tmp_path / "outputs"
    if not s.blender.exists():
        pytest.skip("Blender not installed")
    z = np.load(DATA)
    V, F = z[f"{name}_low_V"].astype(np.float64), z[f"{name}_low_F"]
    gltf = np.column_stack([V[:, 0], V[:, 2], -V[:, 1]])  # Blender (Z up, front -Y) -> glTF (Y up, front +Z)
    store = JobStore(tmp_path / "jobs")
    m = store.new_model(name, {})
    trimesh.Trimesh(gltf, F, process=False).export(m.path / "model.glb")
    m.files["glb"] = "model.glb"
    return s, m


@pytest.mark.blender
def test_a_horse_rigs_as_a_quadruped_and_its_gaits_stay_clean(tmp_path):
    from emesh.rig import assess, rig_model

    s, m = _model(tmp_path, "horse")
    a = assess(s, m)
    assert a["standing"] and a["kind"] == "quadruped", a["quadruped"]
    r = rig_model(s, m, {}, lambda p, st: None)
    assert r["kind"] == "quadruped"
    assert set(r["clips"]) == GAITS
    assert r["joints"] == 28 and r["max_influences"] <= 4 and r["coverage"] == 1.0
    assert r["wrong_bends"] == 0
    rep = json.loads((m.path / "rig" / "rig.json").read_text(encoding="utf-8"))
    for name, c in rep["checks"].items():
        assert c["wrong_bends"] == 0 and c["leg_fix_failed"] == 0, name
        assert c["below_ground"] == 0 and c["planted_short_max"] < 0.002, name
    assert rep["checks"]["Idle"]["pinned_slide_max"] < 0.002 and rep["checks"]["Jump"]["pinned_slide_max"] < 0.002
    for name, st in rep["stretch"].items():  # under 3% of edges visibly stretched in the hardest frames
        assert st["visible"] < 0.03, (name, st)
    assert (m.path / "rig" / "joints.png").exists()
    info = export.glb_info(m.path / "rigged.glb")
    assert info["skins"] == 1 and len(info["animations"]) == 6


@pytest.mark.blender
def test_an_armchair_on_four_legs_is_not_rigged(tmp_path):
    from emesh.rig import NotACharacter, rig_model

    s, m = _model(tmp_path, "armchair")
    with pytest.raises(NotACharacter):
        rig_model(s, m, {}, lambda p, st: None)
    assert "rigged" not in m.files
