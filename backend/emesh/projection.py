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

Needs the graphics card E.Mesh makes models on: nvdiffrast (the rasteriser TRELLIS.2 itself bakes with) on an
NVIDIA card, E.Mesh's own PyTorch rasteriser (emesh.portable.raster) on the AMD path; about 10-20 s.

    python -m emesh.projection <prepared.png> <model.glb> [<rigged.glb> ...] [--base-from <glb>] [--debug <dir>]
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

VERSION = 1
FIT_MIN_IOU = 0.86        # outline fit needed before anything is painted
FIT_SIZE = 256            # outline size while searching for the camera
REFINE_SIZE = 512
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
        """Unit image coordinates (x right, y down) and distance from the camera, for points X (torch, n x 3)."""
        import torch
        R = torch.as_tensor(self.R, dtype=X.dtype, device=X.device)
        c = torch.as_tensor(self.centre, dtype=X.dtype, device=X.device)
        Xc = (X - c) @ R.T
        z = self.dist - Xc[:, 2]
        if self.fov > 0:
            x = Xc[:, 0] / (z * self.tan)
            y = -Xc[:, 1] / (z * self.tan)
        else:
            x = Xc[:, 0] / self.radius
            y = -Xc[:, 1] / self.radius
        return x, y, z

    def pixels(self, X):
        x, y, z = self.raw(X)
        return x * self.s + self.tx, y * self.s + self.ty, z

    def describe(self) -> dict:
        return {"yaw": round(self.yaw, 1), "pitch": round(self.pitch, 1),
                "fov": round(self.fov, 1) if self.fov else "orthographic"}


class Renderer:
    def __init__(self, P, F):
        import torch
        from . import portable
        if portable.wanted():  # the AMD path: E.Mesh's own rasteriser, same conventions as nvdiffrast
            from .portable import raster as dr
        else:
            import nvdiffrast.torch as dr
        self.dr, self.torch = dr, torch
        self.dev = torch.device("cuda")
        self.ctx = dr.RasterizeCudaContext(device=self.dev)
        self.P = torch.as_tensor(P, dtype=torch.float32, device=self.dev)
        self.F = torch.as_tensor(F, dtype=torch.int32, device=self.dev)

    def clip(self, cam: Camera, W: int, H: int):
        """Clip coordinates that put the model where `cam` sees it, in a W x H picture (row 0 = top)."""
        torch = self.torch
        px, py, z = cam.pixels(self.P)
        zmin, zmax = float(z.min()) - 1e-3, float(z.max()) + 1e-3
        zn = (z - zmin) / (zmax - zmin) * 2 - 1
        w = z if cam.fov > 0 else torch.ones_like(z)
        xn, yn = px / W * 2 - 1, py / H * 2 - 1
        return torch.stack([xn * w, yn * w, zn * w, w], dim=1)[None].contiguous(), z

    def silhouette(self, cam: Camera, W: int, H: int):
        clip, _ = self.clip(cam, W, H)
        rast, _ = self.dr.rasterize(self.ctx, clip, self.F, (H, W))
        return rast[0, :, :, 3] > 0

    def depth(self, cam: Camera, W: int, H: int):
        clip, z = self.clip(cam, W, H)
        rast, _ = self.dr.rasterize(self.ctx, clip, self.F, (H, W))
        d, _ = self.dr.interpolate(z[None, :, None].contiguous(), rast, self.F)
        cover = rast[0, :, :, 3] > 0
        return d[0, :, :, 0], cover

    def uv_maps(self, UV, attrs, size: int):
        """Per texel interpolated attributes (positions, normals) and coverage, in texture rows (row 0 = v 0)."""
        torch = self.torch
        uv = torch.as_tensor(UV, dtype=torch.float32, device=self.dev)
        clip = torch.stack([uv[:, 0] * 2 - 1, uv[:, 1] * 2 - 1, torch.zeros_like(uv[:, 0]), torch.ones_like(uv[:, 0])], 1)
        rast, _ = self.dr.rasterize(self.ctx, clip[None].contiguous(), self.F, (size, size))
        out = []
        for a in attrs:
            t = torch.as_tensor(a, dtype=torch.float32, device=self.dev)[None].contiguous()
            v, _ = self.dr.interpolate(t, rast, self.F)
            out.append(v[0])
        return out, rast[0, :, :, 3] > 0


def _fit_2d(cam: Camera, R: Renderer, box: tuple) -> bool:
    """Scale and shift `cam` so the model's outline box lands on the picture's (box = x0, y0, x1, y1)."""
    x, y, _ = cam.raw(R.P)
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


def _ncc(a, b) -> float:
    """Mean over the three channels of the correlation between two sets of colours (n x 3)."""
    a = a - a.mean(0)
    b = b - b.mean(0)
    den = ((a * a).sum(0) * (b * b).sum(0)).sqrt().clamp_min(1e-9)
    return float(((a * b).sum(0) / den).mean())


def find_camera(R: Renderer, mask: np.ndarray, rgb: np.ndarray, centre, radius, UV, tex: np.ndarray):
    """The camera the picture was taken from. Its outline of the model must fit the picture's cut-out
    (intersection over union), and among outlines that fit about as well (a round bowl fits from any turn)
    the model's own baked colours, seen from there, must look most like the picture (correlation)."""
    import torch
    import torch.nn.functional as tf
    from PIL import Image

    H, W = mask.shape
    ys, xs = np.nonzero(mask)
    box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    uv = torch.as_tensor(UV, dtype=torch.float32, device=R.dev)[None].contiguous()
    small_tex = np.asarray(Image.fromarray(tex).resize((512, 512), Image.BILINEAR))
    tex_t = torch.as_tensor(small_tex.copy(), dtype=torch.float32, device=R.dev)[None].contiguous() / 255

    def soften(img):  # (h, w, 3) -> the same, lightly blurred, so a pixel of misfit doesn't decide
        x = img.permute(2, 0, 1)[None]
        return tf.avg_pool2d(x, 3, stride=1, padding=1, count_include_pad=False)[0].permute(1, 2, 0)

    def target(size):
        k = size / max(H, W)
        w, h = max(1, round(W * k)), max(1, round(H * k))
        m = np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).resize((w, h), Image.BILINEAR)) > 127
        pic = np.asarray(Image.fromarray(rgb).resize((w, h), Image.BILINEAR)).copy()
        pic_t = soften(torch.as_tensor(pic, dtype=torch.float32, device=R.dev) / 255)
        return {"mask": torch.as_tensor(m, device=R.dev), "pic": pic_t, "k": k, "w": w, "h": h}

    def evaluate(cam, tgt, colour):
        saved = cam.s, cam.tx, cam.ty
        k = tgt["k"]
        cam.s, cam.tx, cam.ty = cam.s * k, cam.tx * k, cam.ty * k
        try:
            clip, _ = R.clip(cam, tgt["w"], tgt["h"])
            rast, _ = R.dr.rasterize(R.ctx, clip, R.F, (tgt["h"], tgt["w"]))
            sil = rast[0, :, :, 3] > 0
            iou = _iou(sil, tgt["mask"])
            if not colour:
                return iou, 0.0
            t, _ = R.dr.interpolate(uv, rast, R.F)
            col = soften(R.dr.texture(tex_t, t.contiguous(), filter_mode="linear")[0])
            region = sil & tgt["mask"]
            if int(region.sum()) < 200:
                return iou, 0.0
            return iou, _ncc(col[region], tgt["pic"][region])
        finally:
            cam.s, cam.tx, cam.ty = saved

    small, big = target(FIT_SIZE), target(REFINE_SIZE)
    found = []
    for fov in FOVS:
        for pitch in range(-20, 91, 10):
            for yaw in range(-180, 180, 15):
                cam = Camera(centre, radius, yaw, pitch, fov)
                if not _fit_2d(cam, R, box) or cam.aspect_err > 0.25:
                    continue
                found.append((evaluate(cam, small, False)[0], cam))
    if not found:
        raise ValueError("no camera fits the picture")
    top = max(f[0] for f in found)
    near = sorted([f for f in found if f[0] >= top - OUTLINE_TIE], key=lambda f: -f[0])[:240]
    scored = []
    for iou, cam in near:
        _, ncc = evaluate(cam, small, True)
        scored.append((iou + COLOUR_WEIGHT * ncc, cam))
    cam = max(scored, key=lambda f: f[0])[1]

    # Refine on the larger picture: smaller angle steps, then the 2D scale and shift.
    def total(c):
        iou, ncc = evaluate(c, big, True)
        return iou + COLOUR_WEIGHT * ncc, iou, ncc

    cur = total(cam)
    for step in (5.0, 2.0, 1.0):
        improved = True
        while improved:
            improved = False
            for dy, dp in ((step, 0), (-step, 0), (0, step), (0, -step)):
                c = Camera(centre, radius, cam.yaw + dy, max(-89.0, min(90.0, cam.pitch + dp)), cam.fov)
                if not _fit_2d(c, R, box):
                    continue
                s = total(c)
                if s[0] > cur[0] + 1e-4:
                    cam, cur, improved = c, s, True
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for frac in (0.02, 0.008, 0.003):
        improved = True
        while improved:
            improved = False
            for ds, dx, dy in ((1 + frac, 0, 0), (1 - frac, 0, 0), (1, frac, 0), (1, -frac, 0), (1, 0, frac), (1, 0, -frac)):
                saved = cam.s, cam.tx, cam.ty
                cam.s = saved[0] * ds
                cam.tx = cx + (saved[1] - cx) * ds + dx * W
                cam.ty = cy + (saved[2] - cy) * ds + dy * H
                s = total(cam)
                if s[0] > cur[0] + 1e-4:
                    cur, improved = s, True
                else:
                    cam.s, cam.tx, cam.ty = saved
    return cam, cur[1], cur[2]


# ---------------------------------------------------------------- glow and colour

def glow_mask(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """0-1 per pixel: the picture's lit parts (rings, lamps, screens).

    A lit part is much brighter than the median around it and strongly coloured, and it has a near-white hot
    core next to its coloured halo (the robot's ear rings: a pale yellow core in an orange halo). Shiny edges
    of ordinary paint are bright and coloured too, but have no such core, so patches without one are dropped,
    and so is anything right at the cut-out's edge (the black background makes every edge look bright)."""
    import cv2

    scale = max(rgb.shape[:2]) / 1024
    lum = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32)
    k = max(3, int(round(GLOW_WINDOW_PX * scale)) | 1)
    med = cv2.medianBlur(np.clip(lum, 0, 255).astype(np.uint8), k).astype(np.float32)
    ratio = lum / np.maximum(med, 1)
    mx = rgb.max(axis=2).astype(np.float32)
    sat = (mx - rgb.min(axis=2)) / np.maximum(mx, 1)
    halo = (sat >= GLOW_MIN_SAT) & (lum >= GLOW_MIN_LUM) & (ratio >= 1.15)
    near_halo = cv2.dilate(halo.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    core = (lum >= GLOW_CORE_LUM) & (sat >= 0.15) & (ratio >= GLOW_RATIO - 0.05) & near_halo
    edge = max(2, int(round(6 * scale)))
    inner = cv2.erode(mask.astype(np.uint8), np.ones((2 * edge + 1, 2 * edge + 1), np.uint8)) > 0
    cand = (((ratio >= GLOW_RATIO) & (sat >= GLOW_MIN_SAT) & (lum >= GLOW_MIN_LUM)) | core) & inner
    n, lab = cv2.connectedComponents(cand.astype(np.uint8), connectivity=8)
    cores = np.bincount(lab[core & inner], minlength=n)
    keep = cores >= max(8, int(10 * scale * scale))
    keep[0] = False
    glow = keep[lab].astype(np.float32)
    sigma = GLOW_FEATHER_PX * max(scale, 0.5)
    return np.clip(cv2.GaussianBlur(glow, (0, 0), sigma) * 1.5, 0, 1) * mask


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


def _dilate_into_gutter(img: np.ndarray, covered: np.ndarray) -> np.ndarray:
    """Copy each covered texel's colour into the empty gutter around it, so filtering never pulls in stale colours."""
    from scipy import ndimage
    if covered.all():
        return img
    _, (iy, ix) = ndimage.distance_transform_edt(~covered, return_indices=True)
    return img[iy, ix]


# ---------------------------------------------------------------- the whole step

def project(picture: Path, glb: Path, base_from: Path | None = None, debug: Path | None = None) -> dict:
    import cv2
    import torch
    from scipy import ndimage

    t0 = time.time()
    if not torch.cuda.is_available():
        return {"applied": False, "reason": "no graphics card for the projection"}
    model = load_model(glb)
    if (model["extras"] or {}).get("emesh_projection"):
        return {"applied": False, "reason": "already projected"}
    baked_tex = load_model(base_from)["texture"] if base_from else model["texture"]
    rgb, mask = load_picture(picture)
    H, W = mask.shape
    P, F = model["P"], model["F"]
    lo, hi = P.min(0), P.max(0)
    centre = (lo + hi) / 2
    radius = float(np.linalg.norm(hi - lo) / 2)
    R = Renderer(P, F)
    cam, iou, ncc = find_camera(R, mask, rgb, centre, radius, model["UV"], baked_tex)
    report = {"camera": cam.describe(), "outline_fit": round(iou, 3), "colour_fit": round(ncc, 3)}
    if iou < FIT_MIN_IOU:
        report.update(applied=False, reason=f"the model's outline fits the picture too loosely ({iou:.2f}): left as it was")
        return report
    if ncc < FIT_MIN_COLOUR:
        report.update(applied=False, reason=f"the model's own colours don't line up with the picture ({ncc:.2f}): left as it was")
        return report

    # Where each texel lands in the picture, and how well the picture sees it.
    T = baked_tex.shape[0]
    (pos, nrm), covered = R.uv_maps(model["UV"], [P, model["N"]], T)
    covered = covered.cpu().numpy()
    pos_t = pos[torch.as_tensor(covered, device=R.dev)]
    px, py, z = cam.pixels(pos_t.double())
    depth, _ = R.depth(cam, W, H)
    xi = px.round().long().clamp(0, W - 1)
    yi = py.round().long().clamp(0, H - 1)
    extent = float(hi[2] - lo[2] + hi[0] - lo[0] + hi[1] - lo[1]) / 3
    eps = 0.012 * extent
    visible = (z <= depth[yi, xi].double() + eps) & (px >= 0) & (px <= W - 1) & (py >= 0) & (py <= H - 1)
    n = nrm[torch.as_tensor(covered, device=R.dev)].double()
    n = n / n.norm(dim=1, keepdim=True).clamp_min(1e-9)
    if cam.fov > 0:
        view = torch.as_tensor(cam.pos, device=R.dev) - pos_t.double()
        view = view / view.norm(dim=1, keepdim=True).clamp_min(1e-9)
    else:
        view = torch.as_tensor(cam.dir, device=R.dev).expand_as(n)
    ndv = (n * view).sum(1)
    w = ((ndv - ANGLE_LO) / (ANGLE_HI - ANGLE_LO)).clamp(0, 1) * visible.double()

    # Fade near the cut-out's edge and near depth edges (a pixel of misfit there brings in the wrong colour).
    scale = max(H, W) / 1024
    inside = ndimage.distance_transform_edt(mask)
    edge_fade = np.clip((inside - 1.0) / (EDGE_FADE_PX * max(scale, 0.5)), 0, 1)
    d = depth.cpu().numpy()
    jump = np.zeros_like(mask)
    big = 0.05 * extent
    jump[:, 1:] |= np.abs(np.diff(d, axis=1)) > big
    jump[1:, :] |= np.abs(np.diff(d, axis=0)) > big
    jump = ndimage.binary_dilation(jump, iterations=max(1, int(round(DEPTH_EDGE_PX * scale))))
    fade = edge_fade * (~jump)
    pxn, pyn = px.float().cpu().numpy(), py.float().cpu().numpy()
    w = w.cpu().numpy() * fade[yi.cpu().numpy(), xi.cpu().numpy()]

    # The picture's colour (and glow) at each texel (maps in texture shape: OpenCV takes at most 32767 rows).
    mapx = np.full(covered.shape, -1, np.float32)
    mapy = np.full(covered.shape, -1, np.float32)
    mapx[covered], mapy[covered] = pxn, pyn
    seen = cv2.remap(rgb, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[covered].astype(np.float64)
    glow = glow_mask(rgb, mask)
    glow_rgb = (rgb.astype(np.float32) * glow[:, :, None])
    seen_glow = cv2.remap(glow_rgb, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[covered]

    # Colour curves from the baked colours to the picture's, on texels the picture sees well.
    baked = baked_tex[covered].astype(np.float64)
    good = w > 0.8
    curve_info: dict = {}
    luts = colour_curves(baked[good], seen[good], curve_info)
    matched_tex = baked_tex.astype(np.float64)
    if luts is not None:
        for c in range(3):
            matched_tex[:, :, c] = luts[c][baked_tex[:, :, c]]
    matched = matched_tex[covered]

    out = matched_tex.copy()
    out[covered] = matched * (1 - w[:, None]) + seen * w[:, None]
    out = _dilate_into_gutter(out, covered)
    new_tex = np.clip(out + 0.5, 0, 255).astype(np.uint8)

    emissive = None
    glow_share = float(glow.sum() / max(mask.sum(), 1))
    if glow_share >= GLOW_MIN_SHARE:
        em = np.zeros_like(matched_tex, dtype=np.float32)
        em[covered] = seen_glow * (w[:, None] > 0.05)
        em = _dilate_into_gutter(em, covered)
        emissive = np.clip(em + 0.5, 0, 255).astype(np.uint8)

    report.update(
        applied=True,
        reason="the picture's colours are painted onto the parts of the model it shows",
        texels_from_picture=round(float((w > 0.5).sum()) / max(int(covered.sum()), 1), 3),
        colour_curves="applied" if luts is not None else "not needed (the texture already matched)",
        picture_vs_bake_brightness=curve_info.get("brightness_ratio"),
        curve_test=curve_info.get("test"), curve_per_channel=curve_info.get("per_channel"),
        glow_share=round(glow_share, 4),
        emissive=emissive is not None,
        seconds=round(time.time() - t0, 1),
    )
    if debug:
        wt = np.zeros(covered.shape + (3,), np.uint8)
        wt[covered] = (w[:, None] * 255).astype(np.uint8)
        _debug(Path(debug), R, cam, model, baked_tex, new_tex, emissive, rgb, mask, glow, W, H, wt)
    report["_textures"] = (new_tex, emissive)
    return report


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


def run(picture: Path, glbs: list[Path], base_from: Path | None = None, debug: Path | None = None) -> dict:
    """Project the picture onto the first GLB and give every GLB listed (the model and its rigged copy) the new
    textures. Never raises: a problem is reported and nothing changes."""
    try:
        if not Path(picture).exists():
            return {"applied": False, "reason": "no cut-out picture to project"}
        r = project(Path(picture), Path(glbs[0]), base_from=base_from, debug=debug)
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


# ---------------------------------------------------------------- pictures for checking it

def render_unlit(R: Renderer, cam: Camera, UV, tex: np.ndarray, W: int, H: int, bg=(30, 33, 40)) -> np.ndarray:
    """The model from `cam` showing only a texture's colours (no light), on a plain background."""
    import torch
    clip, _ = R.clip(cam, W, H)
    rast, _ = R.dr.rasterize(R.ctx, clip, R.F, (H, W))
    uv = torch.as_tensor(UV, dtype=torch.float32, device=R.dev)[None].contiguous()
    t, _ = R.dr.interpolate(uv, rast, R.F)
    tx = torch.as_tensor(tex, dtype=torch.float32, device=R.dev)[None].contiguous() / 255
    col = R.dr.texture(tx, t.contiguous(), filter_mode="linear")
    cover = (rast[..., 3:] > 0).float()
    bgc = torch.as_tensor(bg, dtype=torch.float32, device=R.dev) / 255
    img = col * cover + bgc * (1 - cover)
    img = R.dr.antialias(img.contiguous(), rast, clip, R.F)
    return (img[0].clamp(0, 1).cpu().numpy() * 255 + 0.5).astype(np.uint8)


def _debug(out: Path, R, cam, model, before, after, emissive, rgb, mask, glow, W, H, weight=None) -> None:
    from PIL import Image
    out.mkdir(parents=True, exist_ok=True)
    sil = R.silhouette(cam, W, H).cpu().numpy()
    ov = rgb.copy()
    ov[sil & ~mask] = (255, 60, 60)
    ov[mask & ~sil] = (60, 160, 255)
    Image.fromarray(ov).save(out / "fit.png")
    Image.fromarray((glow * 255).astype(np.uint8)).save(out / "glow-mask.png")
    Image.fromarray(render_unlit(R, cam, model["UV"], before, W, H)).save(out / "base-before.png")
    Image.fromarray(render_unlit(R, cam, model["UV"], after, W, H)).save(out / "base-after.png")
    if emissive is not None:
        Image.fromarray(render_unlit(R, cam, model["UV"], emissive, W, H, bg=(0, 0, 0))).save(out / "emissive.png")
    if weight is not None:
        Image.fromarray(render_unlit(R, cam, model["UV"], weight, W, H, bg=(60, 0, 0))).save(out / "weight.png")


if __name__ == "__main__":
    argv = sys.argv[1:]

    def opt(name):
        if name in argv:
            i = argv.index(name)
            v = argv[i + 1]
            del argv[i:i + 2]
            return Path(v)
        return None

    base = opt("--base-from")
    dbg = opt("--debug")
    if len(argv) < 2:
        print(__doc__)
        sys.exit(2)
    result = run(Path(argv[0]), [Path(a) for a in argv[1:]], base_from=base, debug=dbg)
    print("@@" + json.dumps(result))
