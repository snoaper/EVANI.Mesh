"""Picture projection: paint the picture's own colours onto the parts of the model it shows.

TRELLIS.2 bakes its texture from a 3D colour field it rebuilt at a lower resolution than the picture, so small
prints blur (the robot gardener's two-leaf badge became a smear), bright glowing parts turn into ordinary paint
and some colours drift (the robot came out much darker than its picture, the apple slices lost their red peel).
The picture itself is sharp and right. After the bake, this step:

1. finds the camera the picture was taken from: it draws the model's outline from many directions (and
   distances) and keeps the one whose outline fits the picture's cut-out best,
2. for every texel of the base colour texture works out where that bit of surface lands in the picture,
   whether the picture sees it (depth test) and how squarely it faces the camera,
3. matches the baked colours to the picture's, channel by channel, on the texels the picture sees well, and
   applies that curve to the whole texture, so the sides and back (which the picture can't show) agree with
   the front; a texture that already matches is left alone,
4. blends the picture in where it sees the surface well: weight = clamp((N.V - 0.15) / 0.3, 0, 1), faded out
   near the cut-out's edge and near depth edges, where a pixel of misfit would bring in the wrong colour,
5. finds the picture's glow (pixels at least 1.35x brighter than the median of their surroundings and
   strongly coloured) and writes it to an emissive texture, so lit rings and lamps still read as lit.

Only the textures inside the GLB change; the mesh, skeleton and clips stay byte for byte, so a rigged copy
gets the same textures. A model whose outline doesn't fit the picture well is left as it was.

Uses a bounded NumPy rasterizer. No vendor GPU extension is required.

    python -m emesh.projection <prepared.png> <model.glb>
"""
from __future__ import annotations

import io
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

from .colour_match import _base_color_images, _read_glb, _view, _write_glb

VERSION = 2
FIT_MIN_IOU = 0.86        # outline fit needed before anything is painted
FIT_SIZE = 88            # outline size while searching for the camera
REFINE_SIZE = 192
ANGLE_LO, ANGLE_HI = 0.15, 0.45  # N.V ramp: no picture below 0.15, all picture above 0.45 (0.3-0.7 left
#                                 baked colour showing as pale outlines along the edges of apple slices)
EDGE_FADE_PX = 4.0        # fade out this close to the cut-out's edge (at 1024 px)
DEPTH_EDGE_PX = 1         # and this close to a depth edge
GLOW_RATIO = 1.35         # glow: this much brighter than the local median ...
GLOW_WINDOW_PX = 31       # ... over this window (at 1024 px; 15 caught only a sliver of a wide ring)
GLOW_MIN_SAT = 0.5        # ... and at least this saturated
GLOW_MIN_LUM = 110        # ... and not dark (0-255)
GLOW_CORE_LUM = 225       # a lit part has a core this bright (shiny paint edges peak near 200-220)
GLOW_FEATHER_PX = 2.0
GLOW_MIN_SHARE = 0.0004   # less glow than this share of the cut-out is noise: no emissive map
CURVE_MIN_CHANGE = 8      # a colour curve that moves no level more than this is left out
FOVS = (0.0, 30.0, 50.0)  # 0 = orthographic
OUTLINE_TIE = 0.04        # outlines within this much of the best fit count as a tie ...
COLOUR_WEIGHT = 0.5       # ... broken by how much the model's own colours look like the picture
FIT_MIN_COLOUR = 0.45     # and they must look at least this much alike before anything is painted


# ---------------------------------------------------------------- reading the model

def _accessor(doc: dict, binary: bytes, i: int) -> np.ndarray:
    a = doc["accessors"][i]
    v = doc["bufferViews"][a["bufferView"]]
    comps = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    dtype = np.dtype({5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}[a["componentType"]])
    item = dtype.itemsize * comps
    stride = v.get("byteStride", item)
    off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    n = a["count"]
    if stride == item:
        return np.frombuffer(binary, dtype=dtype, count=n * comps, offset=off).reshape(n, comps).copy()
    raw = np.frombuffer(binary, dtype=np.uint8, count=stride * (n - 1) + item, offset=off)
    rows = np.lib.stride_tricks.as_strided(raw, shape=(n, item), strides=(stride, 1)).copy()
    return rows.view(dtype).reshape(n, comps)


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
    m = np.eye(4)
    if "scale" in node:
        m = np.diag([*node["scale"], 1.0]) @ m
    if "rotation" in node:
        x, y, z, w = node["rotation"]
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        rm = np.eye(4)
        rm[:3, :3] = r
        m = rm @ m
    if "translation" in node:
        t = np.eye(4)
        t[:3, 3] = node["translation"]
        m = t @ m
    return m


def load_model(glb: Path) -> dict:
    """Positions, normals, UVs and triangles of the textured parts (in world space), and the base colour image."""
    from PIL import Image

    doc, binary = _read_glb(glb)
    images = _base_color_images(doc)
    if not images:
        raise ValueError("the model has no base colour texture")
    world = {}

    def walk(i, parent):
        m = parent @ _node_matrix(doc["nodes"][i])
        world[i] = m
        for c in doc["nodes"][i].get("children", []):
            walk(c, m)

    for scene in doc.get("scenes", [{"nodes": list(range(len(doc["nodes"])))}]):
        for i in scene.get("nodes", []):
            walk(i, np.eye(4))
    P, N, UV, F = [], [], [], []
    base = 0
    for ni, m in world.items():
        mi = doc["nodes"][ni].get("mesh")
        if mi is None:
            continue
        for prim in doc["meshes"][mi]["primitives"]:
            at = prim["attributes"]
            if "TEXCOORD_0" not in at or "indices" not in prim or prim.get("mode", 4) != 4:
                continue
            p = _accessor(doc, binary, at["POSITION"]).astype(np.float64)
            p = p @ m[:3, :3].T + m[:3, 3]
            if "NORMAL" in at:
                n = _accessor(doc, binary, at["NORMAL"]).astype(np.float64) @ np.linalg.inv(m[:3, :3])
            else:
                n = np.zeros_like(p)
            P.append(p)
            N.append(n)
            UV.append(_accessor(doc, binary, at["TEXCOORD_0"]).astype(np.float64))
            F.append(_accessor(doc, binary, prim["indices"]).reshape(-1, 3).astype(np.int64) + base)
            base += len(p)
    if not P:
        raise ValueError("the model has no textured triangles")
    img = doc["images"][images[0]]
    tex = Image.open(io.BytesIO(_view(doc, binary, img["bufferView"])))
    tex.load()
    N = np.concatenate(N)
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
    return {"P": np.concatenate(P), "N": N, "UV": np.concatenate(UV), "F": np.concatenate(F),
            "texture": np.asarray(tex.convert("RGB")), "extras": (doc.get("asset", {}).get("extras") or {})}


def load_picture(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """The picture's colours and the object's cut-out (TRELLIS.2's prepared picture sits on black)."""
    from PIL import Image
    from scipy import ndimage

    im = Image.open(path)
    im.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    im.load()
    rgba = np.asarray(im.convert("RGBA"))
    rgb = rgba[:, :, :3].copy()
    alpha = rgba[:, :, 3]
    if alpha.min() < 250:
        mask = alpha > 128
    else:
        mask = rgb.max(axis=2) > 8
    mask = ndimage.binary_fill_holes(ndimage.binary_opening(mask, iterations=1))
    lab, n = ndimage.label(mask)
    if n > 1:
        sizes = ndimage.sum(mask, lab, range(1, n + 1))
        keep = np.flatnonzero(sizes >= sizes.max() * 0.005) + 1
        mask = np.isin(lab, keep)
    return rgb, mask


# ---------------------------------------------------------------- the camera

class Camera:
    """Looks at `centre` from direction (yaw, pitch); fov 0 is orthographic. Then a 2D fit (scale, shift)
    maps its image onto picture pixels."""

    def __init__(self, centre, radius, yaw, pitch, fov):
        self.centre, self.radius = np.asarray(centre, dtype=np.float64), float(radius)
        self.yaw, self.pitch, self.fov = float(yaw), float(pitch), float(fov)
        y, p = math.radians(yaw), math.radians(pitch)
        d = np.array([math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)])  # towards the camera
        right = np.array([math.cos(y), 0.0, -math.sin(y)])  # also defined looking straight down
        up = np.cross(d, right)
        self.R = np.stack([right, up, d])
        self.dir = d
        self.tan = math.tan(math.radians(fov) / 2) if fov > 0 else 0.0
        self.dist = radius / math.sin(math.radians(fov) / 2) if fov > 0 else 3.0 * radius
        self.pos = self.centre + d * self.dist
        self.s, self.tx, self.ty = 1.0, 0.0, 0.0

    def raw(self, X):
        xc = (X - self.centre) @ self.R.T
        z = self.dist - xc[:, 2]
        divisor = z * self.tan if self.fov else self.radius
        return xc[:, 0] / divisor, -xc[:, 1] / divisor, z

    def pixels(self, X):
        x, y, z = self.raw(X)
        return x * self.s + self.tx, y * self.s + self.ty, z

    def describe(self) -> dict:
        return {"yaw": round(self.yaw, 1), "pitch": round(self.pitch, 1),
                "fov": round(self.fov, 1) if self.fov else "orthographic"}


def _fit_2d(cam: Camera, points: np.ndarray, box: tuple) -> bool:
    """Scale and shift `cam` so the model's outline box lands on the picture's (box = x0, y0, x1, y1)."""
    x, y, _ = cam.raw(points)
    x0, x1, y0, y1 = float(x.min()), float(x.max()), float(y.min()), float(y.max())
    if x1 - x0 < 1e-6 or y1 - y0 < 1e-6:
        return False
    bw, bh = box[2] - box[0], box[3] - box[1]
    cam.s = math.sqrt((bw * bh) / ((x1 - x0) * (y1 - y0)))
    cam.tx = (box[0] + box[2]) / 2 - cam.s * (x0 + x1) / 2
    cam.ty = (box[1] + box[3]) / 2 - cam.s * (y0 + y1) / 2
    cam.aspect_err = abs(math.log((bw / (x1 - x0)) / (bh / (y1 - y0))))
    return True


def _iou(a, b) -> float:
    inter = float((a & b).sum())
    union = float((a | b).sum())
    return inter / union if union else 0.0


def colour_curves(baked: np.ndarray, seen: np.ndarray, info: dict | None = None) -> np.ndarray | None:
    """Per channel lookup tables (3 x 256) taking the baked colours' spread to the picture's on the same texels
    (quantile matching: a pixel or two of misfit doesn't flatten the contrast the way pairing them would)."""
    if len(baked) < 2000:
        return None
    # Only for a texture that came out evenly too dark in all three channels, like the robot
    # gardener's: the colour match's own test (colour_match.fit) decides. Where the model's parts don't line up
    # with the picture's (a heap of apple slices), the two spreads differ in content, not in tone, the channels
    # disagree, and matching them would shift the hues of parts the picture never shows (the bowl's outside).
    from .colour_match import fit
    verdict = fit(baked, seen)
    lum = np.array([0.299, 0.587, 0.114])
    ratio = float(np.median(seen @ lum + 1) / np.median(baked @ lum + 1))
    if info is not None:
        info["brightness_ratio"] = round(ratio, 2)
        info["test"] = verdict.get("reason")
        info["per_channel"] = verdict.get("per_channel")
    if not verdict.get("applied"):  # only ever undo a darkening (TRELLIS.2's known fault), never darken
        return None
    q = np.linspace(0, 100, 101)
    luts = []
    for c in range(3):
        src = np.percentile(baked[:, c], q)
        dst = np.percentile(seen[:, c], q)
        src = np.maximum.accumulate(src + np.arange(101) * 1e-6)
        luts.append(np.clip(np.interp(np.arange(256), src, dst), 0, 255))
    luts = np.stack(luts)
    if np.abs(luts - np.arange(256)[None]).max() < CURVE_MIN_CHANGE:
        return None
    return luts


def _png(arr: np.ndarray) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def put_textures(path: Path, base_png: bytes, emissive_png: bytes | None, note: dict) -> None:
    """Replace the base colour image of a GLB and add (or replace) its emissive texture, in place. The mesh,
    skeleton and clips keep their bytes."""
    doc, binary = _read_glb(path)
    n_views = len(doc["bufferViews"])
    new: dict[int, bytes] = {}
    for i in _base_color_images(doc):
        new[doc["images"][i]["bufferView"]] = base_png
        doc["images"][i]["mimeType"] = "image/png"
    added = []
    if emissive_png is not None:
        for mat in doc.get("materials", []):
            pbr = mat.get("pbrMetallicRoughness", {})
            if "baseColorTexture" not in pbr:
                continue
            et = mat.get("emissiveTexture")
            if et is not None and "bufferView" in doc["images"][doc["textures"][et["index"]]["source"]]:
                new[doc["images"][doc["textures"][et["index"]]["source"]]["bufferView"]] = emissive_png
            else:
                if not added:
                    doc["bufferViews"].append({"buffer": 0, "byteLength": 0})
                    doc["images"].append({"bufferView": len(doc["bufferViews"]) - 1, "mimeType": "image/png"})
                    tex = {"source": len(doc["images"]) - 1}
                    sampler = doc["textures"][pbr["baseColorTexture"]["index"]].get("sampler")
                    if sampler is not None:
                        tex["sampler"] = sampler
                    doc["textures"].append(tex)
                    added.append(len(doc["textures"]) - 1)
                    new[len(doc["bufferViews"]) - 1] = emissive_png
                mat["emissiveTexture"] = {"index": added[0]}
            mat["emissiveFactor"] = [1.0, 1.0, 1.0]
    # Old views keep their order; a new one goes at the end.
    order = sorted(range(n_views), key=lambda k: doc["bufferViews"][k].get("byteOffset", 0))
    order += list(range(n_views, len(doc["bufferViews"])))
    parts, off = [], 0
    for k in order:
        v = doc["bufferViews"][k]
        if v.get("buffer", 0) != 0:
            continue
        data = new[k] if k in new else _view(doc, binary, k)
        pad = -off % 8
        parts.append(b"\x00" * pad)
        off += pad
        v["byteOffset"] = off
        v["byteLength"] = len(data)
        parts.append(data)
        off += len(data)
    binary = b"".join(parts)
    doc["buffers"][0]["byteLength"] = len(binary)
    extras = doc.setdefault("asset", {}).setdefault("extras", {})
    extras.pop("emesh_colour_match", None)
    extras["emesh_projection"] = note
    _write_glb(path, doc, binary)


def run(picture: Path, glbs: list[Path], base_from: Path | None = None) -> dict:
    """Project the picture onto the first GLB and give every GLB listed (the model and its rigged copy) the new
    textures. Never raises: a problem is reported and nothing changes."""
    try:
        if not Path(picture).exists():
            return {"applied": False, "reason": "no cut-out picture to project"}
        r = project(Path(picture), Path(glbs[0]), base_from=base_from)
        textures = r.pop("_textures", None)
        if r.get("applied") and textures:
            base_png = _png(textures[0])
            em_png = _png(textures[1]) if textures[1] is not None else None
            note = {"version": VERSION, "camera": r["camera"], "outline_fit": r["outline_fit"], "emissive": r["emissive"]}
            r["files"] = []
            for g in glbs:
                if Path(g).exists():
                    put_textures(Path(g), base_png, em_png, note)
                    r["files"].append(Path(g).name)
        return r
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        return {"applied": False, "reason": f"skipped: {type(e).__name__}: {e}"}


def glow_mask(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Keep local highlights with both a bright core and a saturated halo."""
    from scipy import ndimage as ndi
    from PIL import Image

    h, w = mask.shape
    scale = max(h, w) / 1024
    lum = (rgb @ np.array([.299, .587, .114], np.float32)).astype(np.float32)
    small = Image.fromarray(lum)
    small.thumbnail((400, 400), Image.Resampling.BILINEAR)
    size = max(3, round(GLOW_WINDOW_PX * max(small.size) / 1024) | 1)
    med = ndi.median_filter(np.asarray(small), size=size)
    median = np.asarray(Image.fromarray(med).resize((w, h), Image.Resampling.BILINEAR))
    ratio = lum / np.maximum(median, 1)
    mx = rgb.max(axis=2).astype(np.float32)
    sat = (mx - rgb.min(axis=2)) / np.maximum(mx, 1)
    halo = (sat >= GLOW_MIN_SAT) & (lum >= GLOW_MIN_LUM) & (ratio >= 1.15)
    near = ndi.maximum_filter(halo, size=7)
    core = (lum >= GLOW_CORE_LUM) & (sat >= .15) & (ratio >= GLOW_RATIO - .05) & near
    inner = ndi.minimum_filter(mask, size=max(5, 2 * round(6 * scale) + 1))
    cand = (((ratio >= GLOW_RATIO) & halo) | core) & inner
    lab, count = ndi.label(cand, np.ones((3, 3)))
    sizes = np.bincount(lab[core & inner], minlength=count + 1)
    keep = sizes >= max(8, int(10 * scale**2))
    keep[0] = False
    glow = ndi.gaussian_filter(keep[lab].astype(np.float32), GLOW_FEATHER_PX * max(scale, .5))
    return np.clip(glow * 1.5, 0, 1) * mask


def _ncc(a, b):
    a = a - a.mean(0)
    b = b - b.mean(0)
    den = np.sqrt((a * a).sum(0) * (b * b).sum(0))
    return float(((a * b).sum(0) / np.maximum(den, 1e-8)).mean())


def find_camera(model, mask, rgb):
    """Fit the camera using surface samples, then refine silhouette and colour together."""
    from PIL import Image
    from scipy import ndimage as ndi

    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(xs) < 400:
        raise ValueError("No visible subject in the cut-out.")
    box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    P, uv, faces = model["P"], model["UV"], model["F"]
    tex = model["texture"]
    lo, hi = P.min(0), P.max(0)
    centre, radius = (lo + hi) / 2, float(np.linalg.norm(hi - lo) / 2)
    # Area-weighted sampling keeps large flat surfaces represented alongside tiny details.
    tri = P[faces]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    rng = np.random.default_rng(42)
    ids = faces[rng.choice(len(faces), 110000, p=area / area.sum())]
    weights = rng.dirichlet(np.ones(3), size=len(ids))
    xyz = np.einsum("ni,nij->nj", weights, P[ids])
    st = np.einsum("ni,nij->nj", weights, uv[ids])
    col = tex[np.clip((st[:, 1] * tex.shape[0]).astype(int), 0, tex.shape[0]-1),
              np.clip((st[:, 0] * tex.shape[1]).astype(int), 0, tex.shape[1]-1)].astype(np.float32)
    # A small hull suffices for image-space extents. It avoids projecting every vertex for each guess.
    from scipy.spatial import ConvexHull
    bounds = P[ConvexHull(P).vertices]

    def target(n):
        scale = n / max(h, w)
        size = (max(2, round(w * scale)), max(2, round(h * scale)))
        sil = np.asarray(Image.fromarray(mask.astype(np.uint8)*255).resize(size, Image.Resampling.BILINEAR)) > 127
        image = np.asarray(Image.fromarray(rgb).resize(size, Image.Resampling.BILINEAR), np.float32)
        return scale, sil, ndi.uniform_filter(image, size=(3, 3, 1))

    def score(cam, tgt, n, colour=True):
        scale, sil, image = tgt
        H, W = sil.shape
        px, py, z = cam.pixels(xyz[:n])
        ix, iy = np.floor(px * scale).astype(int), np.floor(py * scale).astype(int)
        valid = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
        ids = np.clip(iy * W + ix, 0, H * W - 1)
        count = np.bincount(ids[valid], minlength=H * W)
        coverage = ndi.binary_closing(count.reshape(H, W) > 0)
        iou = _iou(coverage, sil)
        if not colour:
            return iou, iou, 0.
        depth = np.full(H * W, np.inf)
        np.minimum.at(depth, ids[valid], z[valid])
        visible = valid & (z <= depth[ids] + radius * .012) & sil.ravel()[ids]
        if visible.sum() < 200:
            return iou, iou, 0.
        corr = _ncc(col[:n][visible], image.reshape(-1, 3)[ids[visible]])
        return iou + COLOUR_WEIGHT * corr, iou, corr

    small, large = target(FIT_SIZE), target(REFINE_SIZE)
    initial = []
    for fov in FOVS:
        for pitch in range(-20, 91, 10):
            for yaw in range(-180, 180, 15):
                c = Camera(centre, radius, yaw, pitch, fov)
                if _fit_2d(c, bounds, box) and c.aspect_err <= .25:
                    initial.append((score(c, small, 16000, False)[0], c))
    if not initial:
        raise ValueError("No camera fits the picture.")
    initial.sort(key=lambda pair: -pair[0])
    near = [cam for iou, cam in initial[:128] if iou > initial[0][0] - OUTLINE_TIE]
    cam = max(near, key=lambda cam: score(cam, small, 24000)[0])
    cur = score(cam, large, len(xyz))
    for step in (5., 2., 1.):
        for _ in range(5):
            options = []
            for dy, dp in ((step, 0), (-step, 0), (0, step), (0, -step)):
                c = Camera(centre, radius, cam.yaw + dy, np.clip(cam.pitch + dp, -89., 90.), cam.fov)
                if _fit_2d(c, bounds, box):
                    options.append((score(c, large, len(xyz)), c))
            new, candidate = max(options, key=lambda v: v[0][0])
            if new[0] < cur[0] + .0002:
                break
            cur, cam = new, candidate
    cx, cy = (box[0]+box[2])/2, (box[1]+box[3])/2
    for frac in (.015, .0075, .003):
        for ds, dx, dy in ((1+frac,0,0), (1-frac,0,0), (1,frac,0), (1,-frac,0), (1,0,frac), (1,0,-frac)):
            saved = cam.s, cam.tx, cam.ty
            cam.s *= ds
            cam.tx = cx + (saved[1] - cx) * ds + dx*w
            cam.ty = cy + (saved[2] - cy) * ds + dy*h
            new = score(cam, large, len(xyz))
            if new[0] >= cur[0] + .0002:
                cur = new
            else:
                cam.s, cam.tx, cam.ty = saved
    return cam, cur[1], cur[2]


def raster(coords, faces, width, height):
    """Yield pixel indices, vertex indices and barycentric weights in bounded batches."""
    points = coords[faces].astype(np.float32)
    lo = np.maximum(0, np.ceil(points.min(axis=1) - .5)).astype(np.int32)
    hi = np.minimum([width-1, height-1], np.floor(points.max(axis=1) - .5)).astype(np.int32)
    dims = np.maximum(hi - lo + 1, 0)
    counts = dims[:, 0].astype(np.int64) * dims[:, 1]
    ends = np.cumsum(counts)
    if ends[-1] > 300_000_000:
        raise ValueError("Projection would exceed the raster budget.")
    for first in range(0, int(ends[-1]), 200000):
        flat = np.arange(first, min(ends[-1], first + 200000))
        idx = np.searchsorted(ends, flat, side="right")
        offset = flat - (ends[idx] - counts[idx])
        x = lo[idx, 0] + offset % dims[idx, 0]
        y = lo[idx, 1] + offset // dims[idx, 0]
        a = points[idx, 0]
        b = points[idx, 1] - a
        c = points[idx, 2] - a
        det = b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0]
        dx, dy = x + .5 - a[:, 0], y + .5 - a[:, 1]
        safe = np.where(abs(det) < 1e-9, 1., det)
        u = (dx * c[:, 1] - dy * c[:, 0]) / safe
        v = (dy * b[:, 0] - dx * b[:, 1]) / safe
        keep = (abs(det) >= 1e-9) & (u >= -1e-5) & (v >= -1e-5) & (u+v <= 1.00001)
        if keep.any():
            yield (y[keep], x[keep]), faces[idx[keep]], np.stack([1-u[keep]-v[keep],u[keep],v[keep]],axis=1)


def project(picture: Path, glb: Path, base_from: Path | None = None):
    from scipy import ndimage as ndi
    start = time.monotonic()
    model = load_model(glb)
    if model["extras"].get("emesh_projection"):
        return {"applied": False, "reason": "already projected"}
    tex = load_model(base_from)["texture"] if base_from else model["texture"]
    rgb, mask = load_picture(picture)
    cam, iou, ncc = find_camera(model, mask, rgb)
    report = {"camera":cam.describe(), "outline_fit":round(iou,3), "colour_fit":round(ncc,3)}
    if iou < FIT_MIN_IOU or ncc < FIT_MIN_COLOUR:
        return dict(report, applied=False, reason="Insufficient agreement between model, outline and colours.")
    P, F, N = model["P"], model["F"], model["N"]
    h, w = mask.shape
    px, py, z = cam.pixels(P)
    depth = np.full((h, w), np.inf, np.float32)
    for rc, ids, bary in raster(np.column_stack((px,py)), F, w, h):
        d = (1 / (bary / z[ids]).sum(1)) if cam.fov else (bary * z[ids]).sum(1)
        np.minimum.at(depth, rc, d)
    extent = np.ptp(P, axis=0).mean()
    depth[~np.isfinite(depth)] = 0
    scale = max(h, w)/1024
    fade = np.clip((ndi.distance_transform_edt(mask) - 1) / (EDGE_FADE_PX * max(.5,scale)), 0, 1)
    edges = (ndi.maximum_filter(depth, size=3) - ndi.minimum_filter(depth, size=3)) > .05 * extent
    fade[ndi.binary_dilation(edges, iterations=max(1, round(DEPTH_EDGE_PX*scale)))] = 0
    glow = glow_mask(rgb,mask)
    glow_share = float(glow.sum()/max(1, mask.sum()))
    th, tw = tex.shape[:2]
    weights = np.zeros((th,tw), np.uint8)
    seen = np.zeros_like(tex)
    emissive = np.zeros_like(tex) if glow_share >= GLOW_MIN_SHARE else None
    cover = np.zeros(weights.shape,bool)
    for rc, ids, bary in raster(model["UV"] * [tw,th], F, tw, th):
        cover[rc] = True
        pos = np.einsum("ni,nij->nj", bary, P[ids])
        normal = np.einsum("ni,nij->nj", bary, N[ids])
        normal /= np.maximum(1e-9, np.linalg.norm(normal, axis=1, keepdims=True))
        x,y,d = cam.pixels(pos)
        ix,iy = np.clip(x.astype(int),0,w-1),np.clip(y.astype(int),0,h-1)
        visible = (d <= depth[iy,ix]+.012*extent) & (x>=0) & (x<w) & (y>=0) & (y<h)
        view = cam.pos - pos if cam.fov else np.broadcast_to(cam.dir,pos.shape)
        facing = (normal*view).sum(1) / np.maximum(1e-9,np.linalg.norm(view,axis=1))
        amount = np.clip((facing-ANGLE_LO)/(ANGLE_HI-ANGLE_LO),0,1) * fade[iy,ix] * visible
        weights[rc] = np.rint(amount*255).astype(np.uint8)
        indices = np.array([y-.5,x-.5])
        for k in range(3):
            seen[:,:,k][rc] = ndi.map_coordinates(rgb[:,:,k],indices,order=1,mode="nearest")
        if emissive is not None:
            emissive[rc] = seen[rc] * (glow[iy,ix] * (amount>.05))[:,None]

    good = weights > 204
    info = {}
    tables = colour_curves(tex[good],seen[good],info)
    result = tex.copy()
    if tables is not None:
        for k in range(3):
            result[:,:,k] = tables[k][tex[:,:,k]]
    for row in range(0,th,256):
        sl = slice(row,row+256)
        amount = weights[sl,:,None].astype(np.float32)/255
        result[sl] = np.rint(result[sl] * (1-amount) + seen[sl] * amount)
    # Pad the seam gutters without forming a full texture-sized distance field.
    for _ in range(3):
        new_cover = ndi.maximum_filter(cover,size=3)
        border = np.nonzero(new_cover & ~cover)
        for dy,dx in ((-1,-1),(1,1),(1,-1),(-1,1),(0,-1),(-1,0),(1,0),(0,1)):
            adj = np.clip(border[0]+dy,0,th-1), np.clip(border[1]+dx,0,tw-1)
            valid = cover[adj]
            dst,src = tuple(v[valid] for v in border),tuple(v[valid] for v in adj)
            result[dst] = result[src]
            if emissive is not None:
                emissive[dst] = emissive[src]
        cover = new_cover
    return dict(report, applied=True, colour_curves=tables is not None, emissive=emissive is not None,
                texels_from_picture=round(float((weights>127).sum())/max(1,int(cover.sum())),3),
                seconds=round(time.monotonic()-start,1), _textures=(result,emissive))


if __name__ == "__main__":
    print("@@" + json.dumps(run(Path(sys.argv[1]), [Path(sys.argv[2])])))
