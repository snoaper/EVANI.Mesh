"""Picture projection (backend/emesh/projection.py), the parts that need no graphics card: finding the picture's
lit parts, when colour curves are used, writing the new textures into a GLB without touching anything else, and
model names that are shortened with "…" instead of cut mid-word."""
from __future__ import annotations

import json
import struct
from io import BytesIO

import numpy as np
import pytest

from emesh import colour_match as cm
from emesh import projection as pj
from emesh.jobs import short_name

RNG = np.random.default_rng(11)


def _picture(size=256):
    """Orange paint on teal with a lit ring (pale yellow core, orange halo) and a shiny paint edge (no hot core)."""
    rgb = np.zeros((size, size, 3), np.uint8)
    mask = np.zeros((size, size), bool)
    mask[20:236, 20:236] = True
    rgb[mask] = (30, 140, 125)
    yy, xx = np.mgrid[:size, :size]
    r = np.hypot(yy - 90, xx - 90)
    rgb[(r < 36)] = (225, 105, 25)                        # orange cup
    rgb[(r > 22) & (r < 30)] = (245, 160, 50)             # halo
    rgb[(r > 24) & (r < 28)] = (255, 240, 190)            # hot core
    rgb[180:184, 60:200] = (120, 215, 200)                # a shiny edge on the teal: bright, coloured, not hot
    return rgb, mask


def test_a_lit_ring_is_found_and_a_shiny_edge_is_not():
    rgb, mask = _picture()
    g = pj.glow_mask(rgb, mask)
    yy, xx = np.mgrid[:256, :256]
    ring = (np.hypot(yy - 90, xx - 90) > 24) & (np.hypot(yy - 90, xx - 90) < 28)
    assert g[ring].mean() > 0.25 and g[ring].max() > 0.9
    assert g[178:186, 60:200].max() < 0.05
    assert g[~mask].max() == 0


def test_no_glow_in_a_plain_picture():
    rgb, mask = _picture()
    rgb[mask] = (30, 140, 125)
    assert pj.glow_mask(rgb, mask).max() == 0


def test_colour_curves_undo_an_even_darkening():
    seen = RNG.uniform(30, 230, size=(6000, 3))
    baked = 255 * (seen / 255) ** 2.0
    luts = pj.colour_curves(baked, seen)
    assert luts is not None
    back = np.stack([np.interp(baked[:, c], np.arange(256), luts[c]) for c in range(3)], 1)
    assert np.abs(back - seen).mean() < 4


def test_colour_curves_leave_a_right_or_lighter_texture_alone():
    seen = RNG.uniform(30, 230, size=(6000, 3))
    assert pj.colour_curves(seen + RNG.normal(0, 3, seen.shape), seen) is None
    # Lighter than the picture (the apple's slices covered more of the bowl than in the photo): never darkened.
    assert pj.colour_curves(np.clip(seen * 1.5, 0, 255), seen) is None


def test_colour_curves_leave_a_hue_difference_alone():
    seen = RNG.uniform(30, 230, size=(6000, 3))
    baked = 255 * (seen / 255) ** np.array([2.6, 1.9, 1.1])
    assert pj.colour_curves(baked, seen) is None


def _glb(path):
    trimesh = pytest.importorskip("trimesh")
    from PIL import Image
    box = trimesh.creation.box(extents=(1, 1, 1))
    uv = np.c_[(box.vertices[:, 0] + 0.5), (box.vertices[:, 1] + 0.5)]
    mat = trimesh.visual.material.PBRMaterial(baseColorTexture=Image.new("RGB", (16, 16), (60, 120, 30)),
                                              metallicFactor=0.0, roughnessFactor=0.8)
    box.visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    box.export(path)
    return path


def _png(rgb):
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (16, 16), rgb).save(buf, "PNG")
    return buf.getvalue()


def _image(doc, binary, tex_index):
    from PIL import Image
    src = doc["textures"][tex_index]["source"]
    return Image.open(BytesIO(cm._view(doc, binary, doc["images"][src]["bufferView"]))).convert("RGB").getpixel((3, 3))


def test_new_textures_go_in_and_everything_else_keeps_its_bytes(tmp_path):
    glb = _glb(tmp_path / "m.glb")
    doc0, bin0 = cm._read_glb(glb)
    pj.put_textures(glb, _png((200, 150, 100)), _png((255, 200, 40)), {"version": 1})
    doc1, bin1 = cm._read_glb(glb)
    mat = doc1["materials"][0]
    assert _image(doc1, bin1, mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]) == (200, 150, 100)
    assert _image(doc1, bin1, mat["emissiveTexture"]["index"]) == (255, 200, 40)
    assert mat["emissiveFactor"] == [1.0, 1.0, 1.0]
    for a0, a1 in zip(doc0["accessors"], doc1["accessors"]):
        assert cm._view(doc0, bin0, a0["bufferView"]) == cm._view(doc1, bin1, a1["bufferView"])
    assert doc1["asset"]["extras"]["emesh_projection"] == {"version": 1}
    data = glb.read_bytes()
    assert struct.unpack_from("<I", data, 8)[0] == len(data)
    # A second write replaces the emissive image instead of adding another.
    pj.put_textures(glb, _png((10, 20, 30)), _png((1, 2, 3)), {"version": 1})
    doc2, bin2 = cm._read_glb(glb)
    assert len(doc2["images"]) == len(doc1["images"])
    assert _image(doc2, bin2, doc2["materials"][0]["emissiveTexture"]["index"]) == (1, 2, 3)


def test_run_never_raises_and_answers_in_plain_json(tmp_path):
    glb = _glb(tmp_path / "m.glb")
    r = pj.run(tmp_path / "missing.png", [glb])
    assert not r["applied"] and "no cut-out picture" in r["reason"]
    json.dumps(r)


def test_long_names_end_with_an_ellipsis_at_a_word_boundary():
    name = "2026-12-01_2131_one-game-asset-video-game-hero-character-with-a-long-description-of-the-picture"
    short = short_name(name, 40)
    assert len(short) <= 40 and short.endswith("…")
    assert name.startswith(short[:-1])
    assert name[len(short) - 1] in " -_"  # cut where a word ends
    assert short_name("Robot gardener") == "Robot gardener"
