"""Auto-rig a generated character and add preset animations (Idle, Walk, Wave, Jump).

Four-legged animals (a horse, a dog) take their own path: the front picture's pass also checks the model for four
feet in front and hind pairs (blender/quad_geom.py), and such a model is rigged with E.Mesh's quadruped skeleton and
given generated gaits (Idle, Walk, Trot, Canter, Gallop, Jump) by blender/quad_build.py instead.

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


FACE = ["nose", "left_eye", "right_eye", "left_ear", "right_ear"]
KNEE_SPAN = (0.35, 0.65)  # where a knee may sit on the way from hip down to ankle (a person's is about half way)


def fix_knees(world: dict) -> list[str]:
    """A knee the pose finder put near the ankle or the hip (or was unsure of) bends the leg in the wrong place:
    it is put half way between that side's hip and ankle instead. Returns the knees moved."""
    moved = []
    for side in ("left", "right"):
        hip, knee, ankle = world[f"{side}_hip"], world[f"{side}_knee"], world[f"{side}_ankle"]
        drop = hip[1] - ankle[1]
        if drop <= 0:
            continue
        t = (hip[1] - knee[1]) / drop
        if not KNEE_SPAN[0] <= t <= KNEE_SPAN[1] or knee[2] < MIN_SCORE:
            world[f"{side}_knee"] = [(hip[0] + ankle[0]) / 2, (hip[1] + ankle[1]) / 2, 1.0]
            moved.append(f"{side}_knee")
    return moved


def _run_width(alpha, u: float, v: float) -> int:
    """Width in pixels of the solid run of the model's outline through (u, v) on the front picture."""
    w, h = alpha.size
    y = min(max(int(round(v)), 0), h - 1)
    x = min(max(int(round(u)), 0), w - 1)
    px = alpha.load()
    if px[x, y] < 128:
        return 0
    a = b = x
    while a > 0 and px[a - 1, y] >= 128:
        a -= 1
    while b < w - 1 and px[b + 1, y] >= 128:
        b += 1
    return b - a + 1


def face_check(points_px: dict, front: Path) -> tuple[bool, str]:
    """Do the face points look like a face? The pose finder is trained on people: on a cartoon or robot face it
    can put the eyes and ears in a bunch around the mouth. Plausible: eyes at least a quarter of the head's width
    apart (the width measured on the outline at eye height), the nose between them, and each ear (when found)
    further out than the eye on its side."""
    from PIL import Image
    p = points_px
    if any(k not in p for k in FACE[:3]):
        return False, "no face points"
    le, re_, nose = p["left_eye"], p["right_eye"], p["nose"]
    if min(le[2], re_[2], nose[2]) < MIN_SCORE:
        return False, "face points unsure"
    alpha = Image.open(front).convert("RGBA").getchannel("A")
    width = _run_width(alpha, nose[0], (le[1] + re_[1]) / 2)
    gap = abs(le[0] - re_[0])
    if width and gap < 0.25 * width:
        return False, f"eyes {gap:.0f} px apart on a head {width} px wide"
    if not min(le[0], re_[0]) <= nose[0] <= max(le[0], re_[0]):
        return False, "nose not between the eyes"
    for side, eye in (("left", le), ("right", re_)):
        ear = p.get(f"{side}_ear")
        if ear and ear[2] >= MIN_SCORE and abs(ear[0] - nose[0]) <= abs(eye[0] - nose[0]):
            return False, f"{side} ear inside the eyes"
    return True, "face points agree"


def head_from_outline(world: dict, meta: dict) -> list:
    """Where the head's middle is when the face points can't be trusted: over the shoulders, a little under
    half way from the shoulders to the top of the model (about nose height on a person)."""
    sh_x = (world["left_shoulder"][0] + world["right_shoulder"][0]) / 2
    sh_z = (world["left_shoulder"][1] + world["right_shoulder"][1]) / 2
    return [sh_x, sh_z + 0.45 * (meta["bbox_max"][2] - sh_z), 0.0]


SIDE_COLOUR = {"left": (255, 179, 92), "right": (122, 167, 255), "": (255, 255, 255)}
GREY = (150, 156, 168)


def draw_joints(front: Path, points_px: dict, out: Path, unused: dict | None = None) -> None:
    """The joints on the front picture. Solid dot: a joint rigging used. Ring in its side's colour: a joint the
    pose finder was unsure of (score under MIN_SCORE). Grey ring: a point found but not used (see face_check)."""
    from PIL import Image, ImageDraw, ImageFont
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
    # Neck and head: from between the shoulders up to the head point (the rig's Neck and Head bones).
    if all(k in points_px for k in ("left_shoulder", "right_shoulder", "nose")):
        nx = (points_px["left_shoulder"][0] + points_px["right_shoulder"][0]) / 2
        ny = (points_px["left_shoulder"][1] + points_px["right_shoulder"][1]) / 2
        d.line([(nx, ny), tuple(points_px["nose"][:2])], fill=(90, 209, 168, 255), width=3)
    for name, (x, y, _s) in (unused or {}).items():
        d.ellipse([x - 5, y - 5, x + 5, y + 5], outline=GREY + (255,), width=2)
    unsure = False
    for name, (x, y, s) in points_px.items():
        col = SIDE_COLOUR[name.split("_")[0] if name.split("_")[0] in ("left", "right") else ""] + (255,)
        if s < MIN_SCORE:
            unsure = True
            d.ellipse([x - 6, y - 6, x + 6, y + 6], outline=col, width=3)
        else:
            d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=col)
    # A one-line key along the bottom, only for the kinds of mark this picture has.
    try:
        font = ImageFont.load_default(size=max(12, im.size[1] // 48))
    except TypeError:  # older Pillow
        font = ImageFont.load_default()
    keys = [("dot", (255, 255, 255), "joint used")]
    if unsure:
        keys.append(("ring", (255, 255, 255), f"unsure (score under {MIN_SCORE})"))
    if unused:
        keys.append(("ring", GREY, "face point not used"))
    x, y = 12, im.size[1] - font.size - 14
    for kind, col, text in keys:
        r = font.size // 3
        cy = y + font.size // 2 + 1
        if kind == "dot":
            d.ellipse([x, cy - r, x + 2 * r, cy + r], fill=col + (255,))
        else:
            d.ellipse([x, cy - r, x + 2 * r, cy + r], outline=col + (255,), width=2)
        x += 2 * r + 6
        d.text((x, y), text, fill=(220, 224, 232, 255), font=font)
        x += int(d.textlength(text, font=font)) + 18
    bg.convert("RGB").save(out)


class NotACharacter(RuntimeError):
    """The model isn't a standing character, so it isn't rigged: a calm outcome, not a failure."""


REFUSAL = ("This doesn't look like a standing character or a four-legged animal, so it can't be rigged. "
           "Rigging works on people and creatures standing upright with their arms away from the body, "
           "and on animals standing on four separate legs.")


# A standing two-legged character is much shallower front to back than it is tall (people and robots measured
# 0.26-0.34 in the December 2026 capability test). Four-legged animals and birds are about as long as they are
# tall or longer (horse 1.05, dog 1.22, parrot 1.28): the pose finder can still "find" a body on their front picture
# (the horse scored 0.32), so the depth is checked even then.
MAX_POSE_DEPTH = 0.6


def standing_shape(meta: dict, source: str) -> bool:
    """Does the model's box look like a standing character? meta: rig_render's bbox (X width, Y depth, Z up)."""
    lo, hi = meta["bbox_min"], meta["bbox_max"]
    width, depth, height = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
    if source == "pose":
        return depth <= MAX_POSE_DEPTH * height
    return height >= 1.3 * max(width, depth)


def assess(settings: config.Settings, m, progress=None) -> dict:
    """Is this a standing character? The front picture and joint search rigging itself uses, so the page can
    grey out "Rig and animate" ahead of time and never disagree with what rigging would do.
    Returns {"standing", "reason", "joints", "meta", "note", "front"}."""
    glb = (m.path / m.files["glb"]).resolve()
    work = (m.path / "rig").resolve()
    work.mkdir(exist_ok=True)
    log = settings.outputs_dir / "logs" / "blender.log"
    front, meta_path, side = work / "front.png", work / "front.json", work / "side.png"
    if progress:
        progress(0.05, "Picturing the model from the front")
    export.run_blender(settings.blender, "rig_render.py",
                       ["--in", glb, "--out", front, "--meta", meta_path, "--side", side], log)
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
            joints = {"source": "pose", "points": world, "knees_placed": fix_knees(world)}
            face_ok, face_note = face_check(found["points"], front)
            joints["face"] = face_note
            if not face_ok:
                # Keep the found face points for the picture only; the head is placed from the outline instead.
                joints["face_unused"] = {k: world.pop(k) for k in FACE if k in world}
                world["nose"] = head_from_outline(world, meta)
    standing = standing_shape(meta, joints["source"])
    quad = meta.get("quadruped") or {}
    if standing and not quad.get("quadruped") and joints["source"] == "template":
        from .outline import stylized_joints
        outline = stylized_joints(front, meta)
        if outline:
            joints = {"source": "outline", "points": outline}
            note = "Fitted to the silhouette of a large-headed biped."
    kind = "biped" if standing else "quadruped" if quad.get("quadruped") else None
    return {"standing": kind is not None, "kind": kind, "reason": None if kind else REFUSAL, "joints": joints,
            "meta": meta, "note": note, "front": front, "side": side if kind == "quadruped" else None,
            "quadruped": quad}


BONE_COLOUR = {"Left": (255, 179, 92), "Right": (122, 167, 255)}


def draw_side(side: Path, joints: dict, meta: dict, out: Path) -> None:
    """A four-legged model's skeleton on its side picture: bones as lines, joints as dots (left legs orange,
    right legs blue, spine, neck, head and tail green)."""
    from PIL import Image, ImageDraw
    sm = meta["side"]
    size, ortho = meta["size"], sm["ortho_scale"]
    to_px = lambda y, z: ((y - sm["center_y"]) / ortho * size + size / 2, size / 2 - (z - sm["center_z"]) / ortho * size)  # noqa: E731
    im = Image.open(side).convert("RGBA")
    bg = Image.new("RGBA", im.size, (40, 44, 52, 255))
    bg.alpha_composite(im)
    d = ImageDraw.Draw(bg)
    order = sorted(joints, key=lambda n: 0 if n.startswith("Right") else 2 if n.startswith("Left") else 1)
    for n in order:
        hx, hy, hz, tx, ty, tz = joints[n]
        col = next((c for k, c in BONE_COLOUR.items() if n.startswith(k)), (90, 209, 168))
        a, b = to_px(hy, hz), to_px(ty, tz)
        d.line([a, b], fill=col + (255,), width=3)
        d.ellipse([a[0] - 4, a[1] - 4, a[0] + 4, a[1] + 4], fill=col + (255,))
    bg.convert("RGB").save(out)


def rig_quadruped(settings: config.Settings, m, a: dict, progress) -> dict:
    """Rig a four-legged animal: E.Mesh's quadruped skeleton, per-leg skin and generated gaits (quad_build.py)."""
    work = (m.path / "rig").resolve()
    log = settings.outputs_dir / "logs" / "blender.log"
    glb = (m.path / m.files["glb"]).resolve()
    progress(0.4, "Fitting a four-legged skeleton, skin and gaits")
    out = (m.path / "rigged.glb").resolve()
    report_path = work / "rig.json"
    export.run_blender(settings.blender, "quad_build.py", ["--in", glb, "--out", out, "--report", report_path], log,
                       timeout=2400)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if a.get("side") and Path(a["side"]).exists() and "side" in a["meta"] and not report.get("turned"):
        draw_side(Path(a["side"]), report["joints"], a["meta"], work / "joints.png")
        m.files["rigjoints"] = "rig/joints.png"
    info = export.normalize_rig(out)
    if not info["skins"] or not info["animations"]:
        raise RuntimeError("The animated model came out without a skeleton or clips.")
    m.files["rigged"] = out.name
    m.files.pop("rigfbx", None)
    progress(1.0, "Rigged")
    checks = report.get("checks", {})
    return {"kind": "quadruped", "joints_from": "quadruped", "repaired": [], "weights": report.get("weights"),
            "coverage": report.get("coverage"), "max_influences": report.get("max_influences"),
            "wrong_bends": sum(c.get("wrong_bends", 0) for c in checks.values()),
            "stretch": report.get("stretch"), "turned": report.get("turned", 0),
            "clips": info["animations"], "joints": info["joints"], "bytes": info["bytes"]}


def rig_model(settings: config.Settings, m, opts: dict, progress) -> dict:
    work = (m.path / "rig").resolve()
    log = settings.outputs_dir / "logs" / "blender.log"
    glb = (m.path / m.files["glb"]).resolve()
    a = assess(settings, m, progress)
    if not a["standing"]:
        raise NotACharacter(REFUSAL)
    if a["kind"] == "quadruped":
        return rig_quadruped(settings, m, a, progress)
    joints, meta, note, front = a["joints"], a["meta"], a["note"], a["front"]
    (work / "joints.json").write_text(json.dumps({k: v for k, v in joints.items() if k != "face_unused"}, indent=1),
                                      encoding="utf-8")

    setup=bool(opts.get("setup_only"))
    progress(0.4, "Fitting the skeleton and skin" if setup else "Fitting the skeleton, skin and animations")
    out = (m.path / "rigged.glb").resolve()
    report_path = work / "rig.json"
    export.run_blender(settings.blender, "rig_build.py",
                       ["--in", glb, "--joints", work / "joints.json", "--out", out, "--report", report_path]+
                       (["--skeleton-only"] if setup else []), log,
                       timeout=2400)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    # A picture of where the joints ended up (after any repair), for checking by eye.
    # Solid: used as found (or placed from the outline); ring: the pose finder's score was low; grey: not used.
    size, ortho = meta["size"], meta["ortho_scale"]
    to_px = lambda x, z: [(x - meta["center_x"]) / ortho * size + size / 2, size / 2 - (z - meta["center_z"]) / ortho * size]
    found = joints.get("points", {})
    repaired = set(report.get("repaired", []))
    def score(k):
        if k not in found or k == "nose" and "face_unused" in joints or k.split("_")[-1] in repaired:
            return 1.0  # placed by rigging itself, not by the pose finder
        return found[k][2]
    px = {k: to_px(v[0], v[2]) + [score(k)] for k, v in report["joints"].items()}
    unused = {k: to_px(v[0], v[1]) + [v[2]] for k, v in joints.get("face_unused", {}).items()}
    draw_joints(front, px, work / "joints.png", unused)
    m.files["rigjoints"] = "rig/joints.png"
    info = export.normalize_rig(out)
    if not info["skins"] or (not setup and not info["animations"]):
        raise RuntimeError("The animated model came out without a skeleton or clips.")
    from ..analysis import protect_new_rig
    arm_report=protect_new_rig(out,outline=report["source"]=="outline")
    if not setup:
        from ..greeting import add_starter
        add_starter(out)
    if arm_report or not setup:
        info=export.glb_info(out)
    m.files["rigged"] = out.name
    m.files.pop("rigfbx", None)
    progress(1.0, "Rigged")
    return {"kind": "biped", "setup_only": setup, "joints_from": report["source"], "repaired": report.get("repaired", []), "pose_note": note,
            "face_note": joints.get("face"), "knees_placed": joints.get("knees_placed", []), "weights": report.get("weights"),
            "coverage": report.get("coverage"), "heat_coverage": report.get("heat_coverage"),
            "arm_fit":arm_report,
            "clips": info["animations"], "joints": info["joints"],
            "bytes": info["bytes"]}
