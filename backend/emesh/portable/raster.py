"""A triangle rasteriser in plain PyTorch, with nvdiffrast's conventions (`import nvdiffrast.torch as dr` stand-in).

Used where E.Mesh and TRELLIS.2's post-processing call nvdiffrast: the UV-space texture bake in
o_voxel.postprocess.to_glb and the picture projection in emesh/projection.py. It runs on any PyTorch device (AMD
cards through ROCm, NVIDIA cards, the CPU) and is checked against nvdiffrast itself in tests/test_portable.py.

What it reproduces (nvdiffrast's CUDA rasteriser, `RasterizeCudaContext`):
- rasterize(ctx, pos, tri, (H, W)) -> rast [B, H, W, 4] = (u, v, z/w, triangle id + 1); 0 where nothing is drawn.
  pos is in clip space; pixel centres sit at (i + 0.5) / W * 2 - 1, and row 0 is clip y = -1. The nearest
  fragment (smallest z/w) wins; on a tie, the higher triangle id (the one nvdiffrast draws last). u and v are perspective-correct barycentrics:
  a point is u * v0 + v * v1 + (1 - u - v) * v2.
- Coverage is decided on a 1/16-pixel grid in exact integers (vertex positions snapped as nvdiffrast does), and
  a pixel centre lying exactly on an edge belongs to one triangle only (a fixed tie rule), so two triangles sharing
  an edge never both draw a pixel and never leave a gap. The barycentrics come from the true (unsnapped)
  positions, clamped so u, v >= 0 and u + v <= 1.
- interpolate(attr, rast, tri) and texture(tex, uv, filter_mode="linear" | "nearest") as nvdiffrast does them
  (no mipmaps; boundary "wrap", "clamp" or "zero").

Not reproduced: gradients, range mode, clipping a triangle that crosses the camera plane (such a triangle is left
out; E.Mesh's cameras always see the whole model in front of them), and antialias() (returns the colours as they
are: E.Mesh only uses it for debug pictures).
"""
from __future__ import annotations

import torch

SUB = 16                 # sub-pixel steps per pixel (nvdiffrast's CUDA rasteriser: 4 bits)
CANDIDATES = 1 << 23     # pixel-triangle pairs tested at once (memory: about 50 bytes each)
LIMIT = float(1 << 20)   # vertices further than this many pixels off-screen: the triangle is left out
_KEY_MAX = torch.iinfo(torch.int64).max
_ID_BITS = 31
_ID_MASK = (1 << _ID_BITS) - 1


class RasterizeCudaContext:
    """nvdiffrast's context object; nothing to set up here."""

    def __init__(self, device=None, **_):
        self.device = device


class RasterizeGLContext(RasterizeCudaContext):
    pass


def _sortable(z: torch.Tensor) -> torch.Tensor:
    """float32 -> int64 in [0, 2^32) with the same order (for one integer key per fragment)."""
    i = z.float().contiguous().view(torch.int32).to(torch.int64)
    return torch.where(i >= 0, i, i ^ 0x7FFFFFFF) + (1 << 31)


def _ceil_div(a: torch.Tensor, b: int) -> torch.Tensor:
    return -torch.div(-a, b, rounding_mode="floor")


def rasterize(glctx, pos: torch.Tensor, tri: torch.Tensor, resolution, ranges=None, grad_db: bool = True):
    if ranges is not None:
        raise NotImplementedError("range mode is not supported by E.Mesh's portable rasteriser")
    if pos.dim() == 2:
        pos = pos[None]
    H, W = int(resolution[0]), int(resolution[1])
    tri = tri.to(device=pos.device, dtype=torch.int64)
    out = torch.zeros(pos.shape[0], H, W, 4, dtype=torch.float32, device=pos.device)
    for b in range(pos.shape[0]):
        out[b] = _rasterize_one(pos[b].float(), tri, H, W)
    return out, None


def _rasterize_one(p: torch.Tensor, tri: torch.Tensor, H: int, W: int) -> torch.Tensor:
    dev = p.device
    x, y, z, w = p.double().unbind(-1)
    front = w > 0
    inv_w = 1.0 / torch.where(front, w, torch.ones_like(w))
    xs = (x * inv_w * 0.5 + 0.5) * W       # pixel units, 0 at the left edge of column 0
    ys = (y * inv_w * 0.5 + 0.5) * H       # pixel units, 0 at the bottom edge of row 0 (clip y = -1)
    zs = z * inv_w
    usable = front & torch.isfinite(xs) & torch.isfinite(ys) & (xs.abs() < LIMIT) & (ys.abs() < LIMIT)
    X = torch.round(torch.where(usable, xs, torch.zeros_like(xs)) * SUB).to(torch.int64)
    Y = torch.round(torch.where(usable, ys, torch.zeros_like(ys)) * SUB).to(torch.int64)

    i0, i1, i2 = tri.unbind(1)
    ok = usable[i0] & usable[i1] & usable[i2]
    area = (X[i1] - X[i0]) * (Y[i2] - Y[i0]) - (X[i2] - X[i0]) * (Y[i1] - Y[i0])
    ok &= area != 0
    ccw = area > 0
    # The same triangle with its corners in counter-clockwise order (for coverage only).
    ib = torch.where(ccw, i1, i2)
    ic = torch.where(ccw, i2, i1)
    XA, YA, XB, YB, XC, YC = X[i0], Y[i0], X[ib], Y[ib], X[ic], Y[ic]
    lo_x = _ceil_div(torch.minimum(torch.minimum(XA, XB), XC) - SUB // 2, SUB).clamp(min=0)
    hi_x = torch.div(torch.maximum(torch.maximum(XA, XB), XC) - SUB // 2, SUB, rounding_mode="floor").clamp(max=W - 1)
    lo_y = _ceil_div(torch.minimum(torch.minimum(YA, YB), YC) - SUB // 2, SUB).clamp(min=0)
    hi_y = torch.div(torch.maximum(torch.maximum(YA, YB), YC) - SUB // 2, SUB, rounding_mode="floor").clamp(max=H - 1)
    nx = (hi_x - lo_x + 1).clamp(min=0)
    ny = (hi_y - lo_y + 1).clamp(min=0)
    count = torch.where(ok, nx * ny, torch.zeros_like(nx))
    sel = torch.nonzero(count > 0).squeeze(1)

    best = torch.full((H * W,), _KEY_MAX, dtype=torch.int64, device=dev)
    if sel.numel():
        cnt = count[sel]
        cum = torch.cumsum(cnt, 0)
        start = 0
        n = sel.numel()
        while start < n:
            done = int(cum[start - 1]) if start else 0
            end = int(torch.searchsorted(cum, torch.tensor(done + CANDIDATES, device=dev), right=True))
            end = max(end, start + 1)
            _cover(best, sel[start:end], cnt[start:end], lo_x, lo_y, nx, XA, YA, XB, YB, XC, YC,
                   zs, i0, ib, ic, W)
            start = end

    out = torch.zeros(H * W, 4, dtype=torch.float32, device=dev)
    pix = torch.nonzero(best != _KEY_MAX).squeeze(1)
    if pix.numel():
        tid = _ID_MASK - (best[pix] & _ID_MASK)
        px = (pix % W).double() + 0.5
        py = torch.div(pix, W, rounding_mode="floor").double() + 0.5
        a, b, c = i0[tid], i1[tid], i2[tid]
        x0, y0, x1, y1, x2, y2 = xs[a], ys[a], xs[b], ys[b], xs[c], ys[c]
        d = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        d = torch.where(d == 0, torch.full_like(d, 1e-30), d)
        l1 = ((px - x0) * (y2 - y0) - (x2 - x0) * (py - y0)) / d
        l2 = ((x1 - x0) * (py - y0) - (px - x0) * (y1 - y0)) / d
        l0 = 1 - l1 - l2
        zw = l0 * zs[a] + l1 * zs[b] + l2 * zs[c]
        q0, q1, q2 = l0 * inv_w[a], l1 * inv_w[b], l2 * inv_w[c]   # perspective-correct barycentrics
        s = q0 + q1 + q2
        s = torch.where(s == 0, torch.ones_like(s), s)
        u = (q0 / s).clamp(min=0)
        v = (q1 / s).clamp(min=0)
        uv = u + v
        over = uv > 1
        u = torch.where(over, u / uv, u)
        v = torch.where(over, v / uv, v)
        out[pix] = torch.stack([u, v, zw, (tid + 1).double()], 1).float()
    return out.view(H, W, 4)


def _cover(best, ids, cnt, lo_x, lo_y, nx, XA, YA, XB, YB, XC, YC, zs, i0, ib, ic, W):
    """Tests every pixel centre in the bounding box of each triangle in ids; keeps the nearest fragment per pixel."""
    dev = best.device
    total = int(cnt.sum())
    rep = torch.repeat_interleave(torch.arange(ids.numel(), device=dev), cnt)
    first = torch.cumsum(cnt, 0) - cnt
    k = torch.arange(total, device=dev) - first[rep]
    t = ids[rep]
    nxr = nx[t]
    px = lo_x[t] + k % nxr
    py = lo_y[t] + torch.div(k, nxr, rounding_mode="floor")
    cx = px * SUB + SUB // 2
    cy = py * SUB + SUB // 2
    xa, ya, xb, yb, xc, yc = XA[t], YA[t], XB[t], YB[t], XC[t], YC[t]

    def edge(px_, py_, qx, qy):
        dx, dy = qx - px_, qy - py_
        e = dx * (cy - py_) - dy * (cx - px_)
        owns = (dy < 0) | ((dy == 0) & (dx > 0))   # a centre exactly on the edge counts for one side only
        return e, (e > 0) | ((e == 0) & owns)

    e_ab, in_ab = edge(xa, ya, xb, yb)
    e_bc, in_bc = edge(xb, yb, xc, yc)
    e_ca, in_ca = edge(xc, yc, xa, ya)
    inside = in_ab & in_bc & in_ca
    if not bool(inside.any()):
        return
    keep = torch.nonzero(inside).squeeze(1)
    t, e_ab, e_bc, e_ca = t[keep], e_ab[keep], e_bc[keep], e_ca[keep]
    area = (e_ab + e_bc + e_ca).double()
    z = (e_bc.double() * zs[i0[t]] + e_ca.double() * zs[ib[t]] + e_ab.double() * zs[ic[t]]) / area
    front = (z >= -1) & (z <= 1)
    keep2 = torch.nonzero(front).squeeze(1)
    if not keep2.numel():
        return
    pix = (py[keep] * W + px[keep])[keep2]
    key = (_sortable(z[keep2]) << _ID_BITS) | (_ID_MASK - t[keep2])   # nearest first; on a tie the higher id
    best.scatter_reduce_(0, pix, key, reduce="amin", include_self=True)


def interpolate(attr: torch.Tensor, rast: torch.Tensor, tri: torch.Tensor, rast_db=None, diff_attrs=None):
    """Per pixel, the attribute blended with rast's barycentrics (0 where nothing was drawn)."""
    if attr.dim() == 2:
        attr = attr[None]
    B = rast.shape[0]
    tri = tri.to(device=rast.device, dtype=torch.int64)
    tid = rast[..., 3].round().to(torch.int64) - 1
    drawn = tid >= 0
    corners = tri[tid.clamp(min=0)]                     # [B, H, W, 3]
    u, v = rast[..., 0:1], rast[..., 1:2]
    out = torch.empty(*rast.shape[:3], attr.shape[-1], dtype=attr.dtype, device=rast.device)
    for b in range(B):
        a = attr[b if attr.shape[0] > 1 else 0]
        c = corners[b]
        out[b] = u[b] * a[c[..., 0]] + v[b] * a[c[..., 1]] + (1 - u[b] - v[b]) * a[c[..., 2]]
    out = torch.where(drawn[..., None], out, torch.zeros((), dtype=out.dtype, device=out.device))
    return out, None


def texture(tex: torch.Tensor, uv: torch.Tensor, uv_da=None, mip_level_bias=None, mip=None, filter_mode: str = "auto",
            boundary_mode: str = "wrap", max_mip_level=None) -> torch.Tensor:
    """Samples tex [B, Ht, Wt, C] at uv [B, H, W, 2] (u across, v down the rows; texel centres at (i + 0.5) / size)."""
    if filter_mode not in ("auto", "linear", "nearest", "linear-mipmap-nearest", "linear-mipmap-linear"):
        raise ValueError(f"unknown filter_mode {filter_mode}")
    B, Ht, Wt, C = tex.shape
    flat = tex.reshape(B, Ht * Wt, C)
    Bu = uv.shape[0]

    def fetch(ix, iy):
        valid = None
        if boundary_mode == "wrap":
            ix, iy = ix % Wt, iy % Ht
        elif boundary_mode == "clamp":
            ix, iy = ix.clamp(0, Wt - 1), iy.clamp(0, Ht - 1)
        elif boundary_mode == "zero":
            valid = (ix >= 0) & (ix < Wt) & (iy >= 0) & (iy < Ht)
            ix, iy = ix.clamp(0, Wt - 1), iy.clamp(0, Ht - 1)
        else:
            raise ValueError(f"unknown boundary_mode {boundary_mode}")
        idx = (iy * Wt + ix).reshape(Bu, -1)
        got = torch.stack([flat[b if B > 1 else 0][idx[b]] for b in range(Bu)]).reshape(*ix.shape, C)
        return got if valid is None else got * valid[..., None]

    if filter_mode == "nearest":
        ix = torch.floor(uv[..., 0] * Wt).to(torch.int64)
        iy = torch.floor(uv[..., 1] * Ht).to(torch.int64)
        return fetch(ix, iy)
    x = uv[..., 0] * Wt - 0.5
    y = uv[..., 1] * Ht - 0.5
    x0, y0 = torch.floor(x), torch.floor(y)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    x0, y0 = x0.to(torch.int64), y0.to(torch.int64)
    top = fetch(x0, y0) * (1 - fx) + fetch(x0 + 1, y0) * fx
    bottom = fetch(x0, y0 + 1) * (1 - fx) + fetch(x0 + 1, y0 + 1) * fx
    return top * (1 - fy) + bottom * fy


def antialias(color: torch.Tensor, rast, pos, tri, topology_hash=None, pos_gradient_boost: float = 1.0):
    """No antialiasing here: the colours come back as they are (E.Mesh only antialiases debug pictures)."""
    return color
