"""Redraw a rigged model's joints picture over its current texture, without rigging it again.

After a model's textures change (python -m emesh.projection on a model made before that step), its rig/joints.png
still shows the old texture. This draws the model's front again with the graphics card, from the framing rigging
saved (rig/front.json: the same orthographic camera, so every joint lands where it did), and puts the rig's own
joints on it (rig/rig.json), with the pose finder's scores for the rings (rig/joints.json). When the face check set
the face points aside, the pose finder looks at the new front picture again and they are shown in grey, unused.
The rig itself (rigged.glb) is not touched.

    .venv/Scripts/python.exe tools/redraw_joints.py <model folder>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from emesh import config  # noqa: E402
from emesh import projection as pj  # noqa: E402
from emesh.rig import FACE, draw_joints, face_check, pose2d  # noqa: E402


def front_picture(folder: Path, meta: dict, out: Path) -> None:
    from PIL import Image
    model = pj.load_model(folder / "model.glb")
    R = pj.Renderer(model["P"], model["F"])
    size, ortho = meta["size"], meta["ortho_scale"]
    # Blender's front camera looks along +Y at x (right) and z (up): glTF x and y, seen from glTF +Z.
    cam = pj.Camera((meta["center_x"], meta["center_z"], 0.0), 1.0, 0.0, 0.0, 0.0)
    cam.s, cam.tx, cam.ty = size / ortho, size / 2, size / 2
    rgb = pj.render_unlit(R, cam, model["UV"], model["texture"], size, size, bg=(255, 255, 255))
    alpha = R.silhouette(cam, size, size).cpu().numpy().astype(np.uint8) * 255
    Image.fromarray(np.dstack([rgb, alpha])).save(out)


def main(folder: Path) -> dict:
    rig = folder / "rig"
    meta = json.loads((rig / "front.json").read_text(encoding="utf-8"))
    joints = json.loads((rig / "joints.json").read_text(encoding="utf-8"))
    report = json.loads((rig / "rig.json").read_text(encoding="utf-8"))
    front = rig / "front.png"
    front_picture(folder, meta, front)

    size, ortho = meta["size"], meta["ortho_scale"]
    to_px = lambda x, z: [(x - meta["center_x"]) / ortho * size + size / 2, size / 2 - (z - meta["center_z"]) / ortho * size]
    found = joints["points"] if joints.get("source") == "pose" else {}
    repaired = set(report.get("repaired", []))
    unused = {}
    settings = config.load()
    model = pose2d.find_model(settings.models_dir)
    face_ok = True
    if model and found:
        seen = pose2d.detect(front, model)
        face_ok, note = face_check(seen["points"], front)
        if not face_ok:
            unused = {k: seen["points"][k] for k in FACE if k in seen["points"]}

    def score(k):
        if k not in found or (k == "nose" and not face_ok) or k.split("_")[-1] in repaired:
            return 1.0  # placed by rigging itself, not by the pose finder
        return found[k][2]

    px = {k: to_px(v[0], v[2]) + [score(k)] for k, v in report["joints"].items()}
    draw_joints(front, px, rig / "joints.png", unused)
    return {"joints": len(px), "face_points_unused": sorted(unused), "picture": str(rig / "joints.png")}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    print(json.dumps(main(Path(sys.argv[1]))))
