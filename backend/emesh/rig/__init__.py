"""Auto-rig a generated character and add preset animations (Idle, Walk, Wave, Jump).

1. Blender draws a flat front picture of the model (rig_render.py, Workbench, headless).
2. RTMPose (ONNX, CPU) finds the body joints on it; they map straight back to the model's X and Z.
   If no body is found, the mesh's own outline and usual human proportions place the joints.
3. Blender builds the skeleton, finds each joint's depth with rays through the mesh, skins the mesh
   (heat weights on a lighter copy, copied over) and keys the clips (rig_build.py), then writes rigged.glb.
Everything runs on this PC; nothing is downloaded.
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import config, export
from . import pose2d

CORE = ["left_shoulder", "right_shoulder", "left_hip", "right_hip", "left_knee", "right_knee",
        "left_ankle", "right_ankle", "left_elbow", "right_elbow", "left_wrist", "right_wrist"]
MIN_SCORE = 0.3


def pixels_to_world(points: dict, meta: dict) -> dict:
    size, ortho = meta["size"], meta["ortho_scale"]
    out = {}
    for name, (u, v, s) in points.items():
        x = meta["center_x"] + (u / size - 0.5) * ortho
        z = meta["center_z"] + (0.5 - v / size) * ortho
        out[name] = [x, z, s]
    return out


def plausible(points: dict) -> tuple[bool, str]:
    """A standing body: shoulders over hips over knees over ankles, the person's left on +X."""
    p = points
    mean = sum(p[k][2] for k in CORE) / len(CORE)
    if mean < MIN_SCORE:
        return False, f"low confidence ({mean:.2f})"
    for side in ("left", "right"):
        zs = [p[f"{side}_{j}"][1] for j in ("shoulder", "hip", "knee", "ankle")]
        if not (zs[0] > zs[1] > zs[2] > zs[3]):
            return False, f"{side} side is not standing upright"
    return True, f"confidence {mean:.2f}"


def fix_sides(points: dict) -> dict:
    """If the picture shows the back (left/right swapped), swap the labels so the left side sits on +X."""
    if points["left_shoulder"][0] + points["left_hip"][0] < points["right_shoulder"][0] + points["right_hip"][0]:
        swapped = {}
        for k, v in points.items():
            if k.startswith("left_"):
                swapped["right_" + k[5:]] = v
            elif k.startswith("right_"):
                swapped["left_" + k[6:]] = v
            else:
                swapped[k] = v
        return swapped
    return points


def draw_joints(front: Path, points_px: dict, out: Path) -> None:
    from PIL import Image, ImageDraw
    im = Image.open(front).convert("RGBA")
    bg = Image.new("RGBA", im.size, (40, 44, 52, 255))
    bg.alpha_composite(im)
    d = ImageDraw.Draw(bg)
    bones = [("left_shoulder", "left_elbow"), ("left_elbow", "left_wrist"), ("right_shoulder", "right_elbow"),
             ("right_elbow", "right_wrist"), ("left_shoulder", "right_shoulder"), ("left_hip", "right_hip"),
             ("left_shoulder", "left_hip"), ("right_shoulder", "right_hip"), ("left_hip", "left_knee"),
             ("left_knee", "left_ankle"), ("right_hip", "right_knee"), ("right_knee", "right_ankle")]
    for a, b in bones:
        d.line([tuple(points_px[a][:2]), tuple(points_px[b][:2])], fill=(90, 209, 168, 255), width=3)
    for name, (x, y, s) in points_px.items():
        col = (255, 179, 92, 255) if name.startswith("left") else (122, 167, 255, 255) if name.startswith("right") else (255, 255, 255, 255)
        d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=col)
    bg.convert("RGB").save(out)


class NotACharacter(RuntimeError):
    """The model isn't a standing character, so it isn't rigged: a calm outcome, not a failure."""


REFUSAL = ("This doesn't look like a standing character, so it can't be rigged. "
           "Rigging works on people and creatures standing upright with their arms away from the body.")


def assess(settings: config.Settings, m, progress=None) -> dict:
    """Is this a standing character? The front picture and joint search rigging itself uses, so the page can
    grey out "Rig and animate" ahead of time and never disagree with what rigging would do.
    Returns {"standing", "reason", "joints", "meta", "note", "front"}."""
    glb = (m.path / m.files["glb"]).resolve()
    work = (m.path / "rig").resolve()
    work.mkdir(exist_ok=True)
    log = settings.outputs_dir / "logs" / "blender.log"
    front, meta_path = work / "front.png", work / "front.json"
    if progress:
        progress(0.05, "Picturing the model from the front")
    export.run_blender(settings.blender, "rig_render.py", ["--in", glb, "--out", front, "--meta", meta_path], log)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    if progress:
        progress(0.25, "Finding the joints")
    joints = {"source": "template", "points": {}}
    note = "no pose model installed"
    model = pose2d.find_model(settings.models_dir)
    if model:
        found = pose2d.detect(front, model)
        world = fix_sides(pixels_to_world(found["points"], meta))
        ok, note = plausible(world)
        if ok:
            joints = {"source": "pose", "points": world}
    standing = True
    if joints["source"] != "pose":
        lo, hi = meta["bbox_min"], meta["bbox_max"]
        width, depth, height = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
        standing = height >= 1.3 * max(width, depth)
    return {"standing": standing, "reason": None if standing else REFUSAL, "joints": joints, "meta": meta,
            "note": note, "front": front}


def rig_model(settings: config.Settings, m, opts: dict, progress) -> dict:
    work = (m.path / "rig").resolve()
    log = settings.outputs_dir / "logs" / "blender.log"
    glb = (m.path / m.files["glb"]).resolve()
    a = assess(settings, m, progress)
    if not a["standing"]:
        raise NotACharacter(REFUSAL)
    joints, meta, note, front = a["joints"], a["meta"], a["note"], a["front"]
    (work / "joints.json").write_text(json.dumps(joints, indent=1), encoding="utf-8")

    progress(0.4, "Fitting the skeleton, skin and animations")
    out = (m.path / "rigged.glb").resolve()
    report_path = work / "rig.json"
    export.run_blender(settings.blender, "rig_build.py",
                       ["--in", glb, "--joints", work / "joints.json", "--out", out, "--report", report_path], log,
                       timeout=2400)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    # A picture of where the joints ended up (after any repair), for checking by eye.
    size, ortho = meta["size"], meta["ortho_scale"]
    px = {k: [(v[0] - meta["center_x"]) / ortho * size + size / 2, size / 2 - (v[2] - meta["center_z"]) / ortho * size, 1.0]
          for k, v in report["joints"].items()}
    draw_joints(front, px, work / "joints.png")
    m.files["rigjoints"] = "rig/joints.png"
    info = export.glb_info(out)
    if not info["skins"] or not info["animations"]:
        raise RuntimeError("The animated model came out without a skeleton or clips.")
    m.files["rigged"] = out.name
    m.files.pop("rigfbx", None)
    progress(1.0, "Rigged")
    return {"joints_from": report["source"], "repaired": report.get("repaired", []), "pose_note": note, "weights": report.get("weights"),
            "coverage": report.get("coverage"), "heat_coverage": report.get("heat_coverage"),
            "clips": info["animations"], "joints": info["joints"],
            "bytes": info["bytes"]}
