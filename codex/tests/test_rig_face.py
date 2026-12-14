"""The face check before rigging (backend/emesh/rig/__init__.py): face points that don't look like a face are not
used for the head, which is then placed from the outline."""
from __future__ import annotations

from PIL import Image, ImageDraw

from emesh import rig


def head_picture(tmp_path, width=250):
    """A front picture with a round head 'width' px wide centred at (384, 200) on a transparent background."""
    im = Image.new("RGBA", (768, 768), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([384 - width // 2, 80, 384 + width // 2, 320], fill=(200, 180, 160, 255))
    p = tmp_path / "front.png"
    im.save(p)
    return p


def face(nose=(384, 210), le=(420, 190), re=(348, 190), lear=(490, 200), rear=(278, 200), s=0.9):
    return {"nose": [*nose, s], "left_eye": [*le, s], "right_eye": [*re, s], "left_ear": [*lear, s], "right_ear": [*rear, s]}


def test_a_person_like_face_is_used(tmp_path):
    assert rig.face_check(face(), head_picture(tmp_path)) == (True, "face points agree")


def test_eyes_bunched_on_a_wide_head_are_not_used(tmp_path):
    # the robot gardener: eyes 42 px apart on a head about 250 px wide
    ok, why = rig.face_check(face(le=(405, 229), re=(363, 229), nose=(383, 241)), head_picture(tmp_path))
    assert not ok and why.startswith("eyes 42 px apart on a head")


def test_an_ear_inside_the_eyes_is_not_used(tmp_path):
    ok, why = rig.face_check(face(lear=(400, 200)), head_picture(tmp_path))
    assert (ok, why) == (False, "left ear inside the eyes")


def test_nose_outside_the_eyes_or_unsure_points(tmp_path):
    pic = head_picture(tmp_path)
    assert rig.face_check(face(nose=(460, 210)), pic) == (False, "nose not between the eyes")
    assert rig.face_check(face(s=0.1), pic) == (False, "face points unsure")


def test_head_from_outline_sits_over_the_shoulders():
    world = {"left_shoulder": [0.1, 0.1, 0.9], "right_shoulder": [-0.1, 0.1, 0.9]}
    x, z, s = rig.head_from_outline(world, {"bbox_max": [0, 0, 0.5]})
    assert x == 0 and abs(z - (0.1 + 0.45 * 0.4)) < 1e-9 and s == 0.0


def test_a_knee_near_the_ankle_is_put_half_way():
    world = {"left_hip": [0.1, 0.0, 0.9], "left_knee": [0.1, -0.42, 0.8], "left_ankle": [0.1, -0.5, 0.9],
             "right_hip": [-0.1, 0.0, 0.9], "right_knee": [-0.1, -0.24, 0.8], "right_ankle": [-0.1, -0.5, 0.9]}
    assert rig.fix_knees(world) == ["left_knee"]
    assert world["left_knee"] == [0.1, -0.25, 1.0]
    assert world["right_knee"] == [-0.1, -0.24, 0.8]  # already about half way: kept as found
    world["right_knee"][2] = 0.1
    assert rig.fix_knees(world) == ["right_knee"]  # unsure: placed too


def test_draw_joints_marks_unsure_and_unused_points(tmp_path):
    pic = head_picture(tmp_path)
    names = ["left_shoulder", "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
             "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle"]
    px = {n: [300 + 10 * i, 350 + 20 * i, 1.0] for i, n in enumerate(names)}
    px["left_wrist"][2] = 0.1  # unsure: drawn as a ring
    out = tmp_path / "joints.png"
    rig.draw_joints(pic, px, out, {"left_eye": [400, 200, 0.5]})
    im = Image.open(out).convert("RGB")
    x, y = px["left_wrist"][:2]
    assert im.getpixel((int(x), int(y))) != rig.SIDE_COLOUR["left"]  # a ring: its middle isn't filled
    assert im.getpixel((int(x) + 5, int(y))) == rig.SIDE_COLOUR["left"]
    assert im.getpixel((400 + 4, 200)) == rig.GREY
