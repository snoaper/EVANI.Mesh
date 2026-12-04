"""Colour match (backend/emesh/colour_match.py): only a clear, even darkening is undone, and only the base colour
texture inside the GLB changes."""
from __future__ import annotations

import json
import struct

import numpy as np
import pytest

from emesh import colour_match as cm

RNG = np.random.default_rng(7)


def colours(n=4000):
    return RNG.uniform(20, 235, size=(n, 3))


def darken(c, e):
    return 255 * (c / 255) ** np.asarray(e)


def test_a_texture_baked_as_linear_light_is_lifted():
    pic = colours()
    r = cm.fit(darken(pic, 2.2), pic)
    assert r["applied"] and 2.0 <= r["exponent"] <= 2.4


def test_matching_colours_are_left_alone():
    pic = colours()
    r = cm.fit(pic.copy(), pic)
    assert not r["applied"] and abs(r["exponent"] - 1.0) < 0.1


def test_a_colour_cast_is_not_a_brightness_curve():
    pic = colours()
    r = cm.fit(darken(pic, [2.6, 2.0, 1.2]), pic)
    assert not r["applied"] and "disagree" in r["reason"]


def test_never_lifts_harder_than_one_srgb_step():
    pic = colours()
    assert cm.fit(darken(pic, 3.0), pic)["exponent"] == cm.MAX_EXPONENT


def test_too_little_to_compare():
    assert not cm.fit(colours(100), colours())["applied"]


def _glb_with_texture(path, rgb=(60, 120, 30)):
    trimesh = pytest.importorskip("trimesh")
    from PIL import Image
    box = trimesh.creation.box(extents=(1, 1, 1))
    uv = np.c_[(box.vertices[:, 0] + 0.5), (box.vertices[:, 1] + 0.5)]
    tex = Image.new("RGB", (16, 16), rgb)
    mat = trimesh.visual.material.PBRMaterial(baseColorTexture=tex, metallicFactor=0.0, roughnessFactor=0.8)
    box.visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    box.export(path)
    return path


def _base_colour(path):
    from io import BytesIO
    from PIL import Image
    doc, binary = cm._read_glb(path)
    i = cm._base_color_images(doc)[0]
    return Image.open(BytesIO(cm._view(doc, binary, doc["images"][i]["bufferView"]))).convert("RGB").getpixel((3, 3)), doc, binary


def test_lift_changes_only_the_base_colour_texture(tmp_path):
    glb = _glb_with_texture(tmp_path / "m.glb")
    before, doc0, bin0 = _base_colour(glb)
    assert cm.lift_glb(glb, 2.2) == 1
    after, doc1, bin1 = _base_colour(glb)
    assert after == tuple(round(255 * (c / 255) ** (1 / 2.2)) for c in before)
    # every accessor's bytes are the same as before
    for a0, a1 in zip(doc0["accessors"], doc1["accessors"]):
        v0, v1 = doc0["bufferViews"][a0["bufferView"]], doc1["bufferViews"][a1["bufferView"]]
        assert cm._view(doc0, bin0, a0["bufferView"]) == cm._view(doc1, bin1, a1["bufferView"])
        assert v0["byteLength"] == v1["byteLength"]
    assert doc1["asset"]["extras"]["emesh_colour_match"] == 2.2
    data = glb.read_bytes()
    assert struct.unpack_from("<I", data, 8)[0] == len(data)


def test_match_is_never_done_twice_and_never_raises(tmp_path):
    glb = _glb_with_texture(tmp_path / "m.glb")
    cm.lift_glb(glb, 2.0)
    assert cm.match(tmp_path / "missing.png", [glb])["reason"] == "no cut-out picture to compare with"
    (tmp_path / "p.png").write_bytes(b"not a picture")
    assert cm.match(tmp_path / "p.png", [glb])["reason"] == "already matched"
    assert not cm.match(tmp_path / "p.png", [tmp_path / "nothing.glb"])["applied"]
    json.dumps(cm.match(tmp_path / "p.png", [glb]))  # the job result stays plain JSON
