"""Four-legged animals: shape finding and gait timing, in plain numpy (no Blender), so tests can run it directly.

Used by rig_render.py (is it a four-legged animal?) and quad_build.py (where the joints go, how the feet move).

Coordinates are Blender's after glTF import: Z up, the animal's head toward -Y, its left side on +X.

Shape:
- find_feet(): the lowest band of the mesh, cut into separate blobs on a grid; four blobs in two pairs (front and
  hind, left and right) make a four-legged stance.
- trace_legs(): each foot followed upward slice by slice until it joins the body (or another leg): that height is the
  belly line for that leg, and the slices give the leg's centre line and which vertices belong to it.
- leg_joints(): the joints of each leg, placed from its centre line with the zig-zag of the Rigify horse, cat and
  wolf layouts in mind (ideas only): hind leg hip, stifle forward, hock back, fetlock; front leg shoulder blade,
  shoulder, elbow back, knee, fetlock.

Gaits (footfall facts from the horse gait literature; our own code): each foot gets a phase offset and a share of
the cycle it spends on the ground (duty). foot_phase() turns a time into stance or swing progress.
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np

LEGS = ("LH", "LF", "RH", "RF")  # left hind, left front, right hind, right front
FRONT = {"LF", "RF"}
LEFT = {"LH", "LF"}


# ---------------------------------------------------------------- grid blobs
def blobs(xy: np.ndarray, cell: float) -> list[np.ndarray]:
    """Split 2D points into connected blobs on a grid of the given cell size (8-neighbour cells touch).
    Returns a list of index arrays into xy, largest first."""
    if len(xy) == 0:
        return []
    ij = np.floor(xy / cell).astype(np.int64)
    keys, inv = np.unique(ij, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    where = {tuple(k): n for n, k in enumerate(keys)}
    label = np.full(len(keys), -1, dtype=np.int64)
    nl = 0
    for start in range(len(keys)):
        if label[start] >= 0:
            continue
        label[start] = nl
        todo = deque([start])
        while todo:
            c = todo.popleft()
            ci, cj = keys[c]
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    n = where.get((ci + di, cj + dj))
                    if n is not None and label[n] < 0:
                        label[n] = nl
                        todo.append(n)
        nl += 1
    pl = label[inv]
    out = [np.nonzero(pl == k)[0] for k in range(nl)]
    out.sort(key=len, reverse=True)
    return out


# ---------------------------------------------------------------- facing
def facing_turn(V: np.ndarray) -> int:
    """Degrees (0, 90, 180 or 270, about Z) that turn the model so its long axis runs along Y with the head toward -Y.
    The head end is the end of the long axis that the model's highest parts lean toward."""
    lo, hi = V.min(0), V.max(0)
    H = hi[2] - lo[2]
    top = V[V[:, 2] > lo[2] + 0.85 * H]
    along_y = (hi[1] - lo[1]) >= (hi[0] - lo[0])
    if along_y:
        mid = (lo[1] + hi[1]) / 2
        return 0 if top[:, 1].mean() <= mid else 180
    mid = (lo[0] + hi[0]) / 2
    # head toward +X: turning -90 deg (= 270) about Z takes +X to -Y
    return 270 if top[:, 0].mean() >= mid else 90


def turn_points(V: np.ndarray, deg: int) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return V @ R.T


# ---------------------------------------------------------------- feet and legs
def find_feet(V: np.ndarray, band: float = 0.05) -> dict | None:
    """The four feet on the ground, {"LH": (x, y), ...}, or None when the lowest band isn't four blobs in two pairs."""
    zmin, zmax = float(V[:, 2].min()), float(V[:, 2].max())
    H = zmax - zmin
    low = V[V[:, 2] < zmin + band * H]
    if len(low) < 40:
        return None
    parts = [p for p in blobs(low[:, :2], H / 90) if len(p) >= max(8, 0.01 * len(low))]
    if len(parts) < 4:
        return None
    if len(parts) > 4 and len(parts[4]) > 0.35 * len(parts[3]):
        return None  # a fifth foot as big as the others: not a clear four-legged stance
    cents = [low[p, :2].mean(0) for p in parts[:4]]
    cents.sort(key=lambda c: c[1])
    front, hind = cents[:2], cents[2:]
    length = float(V[:, 1].max() - V[:, 1].min())
    gap = (hind[0][1] + hind[1][1]) / 2 - (front[0][1] + front[1][1]) / 2
    if gap < 0.25 * length:
        return None  # the "pairs" sit on top of each other: not front and hind legs
    if abs(front[0][1] - front[1][1]) > 0.6 * gap or abs(hind[0][1] - hind[1][1]) > 0.6 * gap:
        return None
    out = {}
    for pair, tag in ((front, "F"), (hind, "H")):
        a, b = sorted(pair, key=lambda c: c[0])
        if b[0] - a[0] < 0.02 * H:
            return None
        out["L" + tag] = (float(b[0]), float(b[1]))
        out["R" + tag] = (float(a[0]), float(a[1]))
    return out


def trace_legs(V: np.ndarray, feet: dict, steps: int = 110, reach: float = 0.8) -> dict:
    """Follow each foot up through thin horizontal slices until it joins something else.
    Returns {leg: {"top": z, "line": [(z, x, y, width_y)], "verts": index array}}."""
    zmin, zmax = float(V[:, 2].min()), float(V[:, 2].max())
    H = zmax - zmin
    dz = H / steps
    cell = H / 90
    length = float(V[:, 1].max() - V[:, 1].min())
    order = np.argsort(V[:, 2])
    zs = V[order, 2]
    legs = {k: {"top": None, "line": [], "verts": [], "last": np.array(v), "area": []} for k, v in feet.items()}
    live = set(feet)
    z = zmin
    while live and z < zmin + reach * H:
        a, b = np.searchsorted(zs, [z, z + dz])
        idx = order[a:b]
        z += dz
        if len(idx) < 3:
            continue
        parts = blobs(V[idx, :2], cell)
        cents = [V[idx[p], :2].mean(0) for p in parts]
        pick = {}
        for k in live:
            d = [float(np.linalg.norm(c - legs[k]["last"])) for c in cents]
            j = int(np.argmin(d))
            if d[j] < 0.15 * H:
                pick[k] = j
        users = {}
        for k, j in pick.items():
            users.setdefault(j, []).append(k)
        for k in list(live):
            j = pick.get(k)
            L = legs[k]
            if j is None:
                continue  # nothing of this leg in this slice (the hoof's very bottom): look again higher up
            p = V[idx[parts[j]]]
            lo2, hi2 = p[:, :2].min(0) - 0.01 * H, p[:, :2].max(0) + 0.01 * H
            # Joined: one blob holds this leg and another (both sit inside it), or it is suddenly far bigger
            # than the leg was (the body).
            inside = lambda c: bool(np.all(c >= lo2) and np.all(c <= hi2))  # noqa: E731
            shared = [o for o in legs if o != k and (o in users[j] or o not in live) and inside(legs[o]["last"])
                      and inside(L["last"])]
            n = len(parts[j])
            # the blob's size across (not its point count, which depends on how dense the mesh is)
            ext = float(np.hypot(*(p[:, :2].max(0) - p[:, :2].min(0))))
            typical = float(np.median(L["area"][:max(3, len(L["area"]) // 2)])) if len(L["area"]) >= 3 else None
            long_blob = (hi2[1] - lo2[1]) > 0.35 * length
            grown = typical is not None and ext > 2.2 * max(typical, 0.03 * H) and z > zmin + 0.12 * H
            if len(L["area"]) >= 3 and (shared or long_blob or grown):
                L["top"] = z - dz
                live.discard(k)
                continue
            if len(users[j]) > 1 and not shared:
                # two legs reach for one blob that holds only one of them: the nearer leg takes it
                near = min(users[j], key=lambda o: float(np.linalg.norm(cents[j] - legs[o]["last"])))
                if near != k:
                    continue
            c2 = p[:, :2].mean(0)
            L["line"].append((z - dz / 2, float(c2[0]), float(c2[1]), float(p[:, 1].max() - p[:, 1].min()),
                              float(np.percentile(np.linalg.norm(p[:, :2] - c2, axis=1), 95))))
            L["verts"].append(idx[parts[j]])
            L["last"] = p[:, :2].mean(0)
            L["area"].append(ext)
    for k in live:
        legs[k]["top"] = z
    # A leg followed far higher than its partner (a head turned down beside it, long fur) went into the body:
    # cut it back to a little above its partner's top.
    def cut(k, cap):
        L = legs[k]
        if L["top"] > cap:
            keep = [i for i, p in enumerate(L["line"]) if p[0] <= cap]
            L["line"] = [L["line"][i] for i in keep]
            L["verts"] = [L["verts"][i] for i in keep]
            L["top"] = cap

    # ... and a pair of legs that runs far above the other pair (fur on a rump, a tail beside the hind legs) is
    # cut back too: an animal's front and hind legs join its body at about the same height.
    pair_top = {p: min(legs[a]["top"], legs[b]["top"]) for p, (a, b) in {"F": ("LF", "RF"), "H": ("LH", "RH")}.items()}
    cap = min(pair_top.values()) + 0.15 * H
    for k in legs:
        cut(k, cap)
    for a, b in (("LF", "RF"), ("LH", "RH")):
        cap = min(legs[a]["top"], legs[b]["top"]) + 0.05 * H
        for k in (a, b):
            L = legs[k]
            if L["top"] > cap:
                keep = [i for i, p in enumerate(L["line"]) if p[0] <= cap]
                L["line"] = [L["line"][i] for i in keep]
                L["verts"] = [L["verts"][i] for i in keep]
                L["top"] = cap
    for L in legs.values():
        L["verts"] = np.concatenate(L["verts"]) if L["verts"] else np.zeros(0, dtype=np.int64)
        L.pop("last")
        L.pop("area")
    return legs


def surface_points(V: np.ndarray, F: np.ndarray | None, n: int = 160000, seed: int = 0) -> np.ndarray:
    """The vertices plus points spread over the surface by triangle area, so slice-based shape finding works the
    same on a dense scan and on a low-poly model. F: triangles (m, 3) or None (then only the vertices)."""
    if F is None or len(F) == 0 or len(V) >= n:
        return V
    tri = V[F]
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if not np.isfinite(area).all() or area.sum() <= 0:
        return V
    rng = np.random.default_rng(seed)
    k = n - len(V)
    pick = rng.choice(len(F), k, p=area / area.sum())
    r1, r2 = rng.random(k), rng.random(k)
    sq = np.sqrt(r1)[:, None]
    P = (1 - sq) * a[pick] + sq * (1 - r2[:, None]) * b[pick] + sq * r2[:, None] * c[pick]
    return np.concatenate([V, P])


def leg_owner(V: np.ndarray, legs: dict, H: float) -> np.ndarray:
    """For each vertex, the leg it belongs to (index into LEGS) or -1: below the leg's top and within reach of the
    leg's centre line at that height (by the slice's size), the nearest such leg."""
    owner = np.full(len(V), -1, dtype=np.int64)
    best = np.full(len(V), np.inf)
    for i, k in enumerate(LEGS):
        L = legs[k]
        if not L["line"]:
            continue
        zs = np.array([p[0] for p in L["line"]])
        sel = V[:, 2] <= L["top"]
        if not sel.any():
            continue
        z = V[sel, 2]
        cx = np.interp(z, zs, [p[1] for p in L["line"]])
        cy = np.interp(z, zs, [p[2] for p in L["line"]])
        rad = np.interp(z, zs, [p[4] for p in L["line"]])
        d = np.hypot(V[sel, 0] - cx, V[sel, 1] - cy) / (1.3 * rad + 0.012 * H)
        idx = np.nonzero(sel)[0]
        take = (d < 1.0) & (d < best[idx])
        owner[idx[take]] = i
        best[idx[take]] = d[take]
    return owner


def line_at(line: list, z: float) -> tuple[float, float]:
    """The leg's centre (x, y) at height z, read off its centre line."""
    zs = np.array([p[0] for p in line])
    return float(np.interp(z, zs, [p[1] for p in line])), float(np.interp(z, zs, [p[2] for p in line]))


def body_top(V: np.ndarray, y: float, band: float) -> float:
    near = V[np.abs(V[:, 1] - y) < band]
    return float(near[:, 2].max()) if len(near) else float(V[:, 2].max())


def _bend(a, b, c) -> float:
    """Signed bend at b in the side view (Y forward-back, Z up): >0 when b sits forward (-Y) of the line a-c."""
    a, b, c = (np.asarray(p, dtype=float) for p in (a, b, c))
    t = (b[2] - a[2]) / (c[2] - a[2]) if abs(c[2] - a[2]) > 1e-9 else 0.5
    y_line = a[1] + t * (c[1] - a[1])
    return y_line - b[1]


def leg_joints(V: np.ndarray, legs: dict, H: float) -> dict:
    """Joint positions per leg: hind {"hip", "stifle", "hock", "fetlock", "toe"}, front {"scap", "shoulder",
    "elbow", "knee", "fetlock", "toe"}, each an (x, y, z) array. The bends always zig-zag the right way."""
    zmin = float(V[:, 2].min())
    cx = float(np.median(V[:, 0]))
    out = {}
    hind_top_z = np.mean([legs[k]["top"] for k in ("LH", "RH")])
    croup = body_top(V, np.mean([legs[k]["line"][-1][2] for k in ("LH", "RH")]), 0.04 * H)
    for k, L in legs.items():
        line = L["line"]
        zt = max(L["top"], zmin + 0.1 * H)
        span = zt - zmin
        zs = np.array([p[0] for p in line])
        ys = np.array([p[2] for p in line])
        x_top, y_top = line_at(line, zt)
        # Guard against a centre line that drifted into the belly near the top (long fur, a leg tucked under):
        # the leg's top stays within reach of its own lower leg.
        x_low, y_low = line_at(line, zmin + 0.2 * span)
        x_top = float(np.clip(x_top, x_low - 0.06 * H, x_low + 0.06 * H))
        y_top = float(np.clip(y_top, y_low - 0.12 * H, y_low + 0.12 * H))
        # back height above this leg (the croup over the hind legs; over the front legs the neck may rise, so
        # it is held near the croup's height)
        back = min(body_top(V, y_top, 0.04 * H), max(croup, zt + 0.2 * H) * 1.08)
        if k in FRONT:
            z_mid = zmin + 0.5 * span  # the knee (carpus): about half way up the free leg
        else:
            # the hock: the free leg's most backward point between a sixth and three quarters of the way up,
            # measured from the straight line between foot and leg top
            sel = (zs > zmin + 0.15 * span) & (zs < zmin + 0.75 * span)
            if sel.sum() >= 3:
                y0, y1 = ys[0], ys[-1]
                tline = (zs[sel] - zs[0]) / max(zs[-1] - zs[0], 1e-9)
                dev = ys[sel] - (y0 + tline * (y1 - y0))
                j = int(np.argmax(dev))
                z_mid = float(zs[sel][j]) if dev[j] > 0.004 * H else zmin + 0.38 * span
            else:
                z_mid = zmin + 0.38 * span
        mid = np.array([*line_at(line, z_mid), z_mid])
        z_fet = zmin + max(0.25 * (z_mid - zmin), 0.03 * H)
        fet = np.array([*line_at(line, z_fet), z_fet])
        own = V[L["verts"]] if len(L["verts"]) else V[:1]
        foot = own[own[:, 2] < zmin + 0.03 * H]
        toe_y = float(foot[:, 1].min()) if len(foot) else fet[1] - 0.04 * H
        toe = np.array([fet[0], min(toe_y, fet[1] - 0.01 * H), zmin + 0.01 * H])
        top = np.array([x_top, y_top, zt])
        inward = lambda x, f: cx + (x - cx) * f  # noqa: E731
        if k in FRONT:
            elbow = top + np.array([0, 0.02 * H, 0])
            z_sh = zt + 0.45 * (back - zt)
            shoulder = np.array([inward(x_top, 0.85), elbow[1] - 0.35 * (z_sh - zt), z_sh])
            z_sc = zt + 0.88 * (back - zt)
            scap = np.array([inward(x_top, 0.6), shoulder[1] + 0.45 * (z_sc - z_sh), z_sc])
            # the elbow sits behind the shoulder-knee line, the knee is straight or bends forward a little
            if _bend(shoulder, elbow, mid) > -0.02 * H:
                elbow[1] = elbow[1] + 0.02 * H + _bend(shoulder, elbow, mid)
            if _bend(elbow, mid, fet) < 0.002 * H:
                mid[1] = mid[1] - (0.002 * H - _bend(elbow, mid, fet))
            out[k] = {"scap": scap, "shoulder": shoulder, "elbow": elbow, "knee": mid, "fetlock": fet, "toe": toe}
        else:
            stifle = top + np.array([0, -0.03 * H, 0])
            z_hip = zt + 0.5 * (back - zt)
            hip = np.array([inward(x_top, 0.8), stifle[1] + 0.35 * (z_hip - zt), z_hip])
            if _bend(hip, stifle, mid) < 0.02 * H:
                stifle[1] = stifle[1] - (0.02 * H - _bend(hip, stifle, mid))
            if _bend(stifle, mid, fet) > -0.015 * H:
                mid[1] = mid[1] + 0.015 * H + _bend(stifle, mid, fet)
            out[k] = {"hip": hip, "stifle": stifle, "hock": mid, "fetlock": fet, "toe": toe}
    return out


def bends_ok(j: dict, H: float) -> list[str]:
    """The joints that bend the wrong way (empty when the zig-zag is right)."""
    bad = []
    for k, p in j.items():
        if k in FRONT:
            if _bend(p["shoulder"], p["elbow"], p["knee"]) > 0:
                bad.append(k + " elbow")
            if _bend(p["elbow"], p["knee"], p["fetlock"]) < -0.002 * H:
                bad.append(k + " knee")
        else:
            if _bend(p["hip"], p["stifle"], p["hock"]) < 0:
                bad.append(k + " stifle")
            if _bend(p["stifle"], p["hock"], p["fetlock"]) > 0:
                bad.append(k + " hock")
    return bad


def tail_region(V: np.ndarray, owned: np.ndarray, H: float, hind_y: float) -> np.ndarray:
    """Vertices of the tail: behind the hind legs, in the stretch at the back where the model is much narrower
    than the body. owned: bool mask of vertices that belong to legs (never tail)."""
    free = ~owned & (V[:, 2] > V[:, 2].min() + 0.05 * H)
    P = V[free]
    if len(P) < 50:
        return np.zeros(0, dtype=np.int64)
    ymax = float(P[:, 1].max())
    step = H / 50
    body_w = []
    for y in np.arange(P[:, 1].min(), ymax, step):
        s = P[(P[:, 1] >= y) & (P[:, 1] < y + step)]
        if len(s) > 10:
            body_w.append(np.percentile(s[:, 0], 95) - np.percentile(s[:, 0], 5))
    W = float(np.max(body_w)) if body_w else 0.0
    root = ymax
    y = ymax - step
    while y > hind_y:
        s = P[(P[:, 1] >= y) & (P[:, 1] < y + step)]
        if len(s) > 10 and (np.percentile(s[:, 0], 95) - np.percentile(s[:, 0], 5)) > 0.5 * W:
            break
        root = y
        y -= step
    if ymax - root < 0.04 * H:
        return np.zeros(0, dtype=np.int64)
    idx = np.nonzero(free & (V[:, 1] >= root))[0]
    return idx if len(idx) >= max(30, 0.002 * len(V)) else np.zeros(0, dtype=np.int64)


def chain_through(P: np.ndarray, root: np.ndarray, n: int) -> list[np.ndarray]:
    """n+1 points from root out along a blob of points (tail, neck): centres of equal steps of distance from root."""
    d = np.linalg.norm(P - root, axis=1)
    far = float(np.percentile(d, 98)) if len(d) else 0.0
    pts = [np.asarray(root, dtype=float)]
    for i in range(1, n + 1):
        lo, hi = far * (i - 0.5) / n, far * min(1.0, (i + 0.5) / n)
        if i == n:
            lo = far * 0.85
        s = P[(d >= lo) & (d <= hi)]
        pts.append(s.mean(0) if len(s) else pts[-1] + (pts[-1] - pts[-2] if i > 1 else np.array([0, 0.01, 0])))
    return pts


def quadruped_probe(V: np.ndarray, F: np.ndarray | None = None) -> dict:
    """Is this a four-legged animal standing on its feet? For rig_render's meta (the rig check).
    F: the mesh's triangles, so a low-poly model is checked on points spread over its surface."""
    V = surface_points(V, F)
    turn = facing_turn(V)
    W = turn_points(V, turn) if turn else V
    lo, hi = W.min(0), W.max(0)
    H = float(hi[2] - lo[2])
    L = float(hi[1] - lo[1])
    feet = find_feet(W)
    out = {"turn": turn, "length_to_height": round(L / max(H, 1e-9), 3), "feet": 0, "quadruped": False}
    if feet is None:
        out["reason"] = "the lowest part is not four feet in two pairs"
        return out
    out["feet"] = 4
    if L < 0.6 * H:
        out["reason"] = "too short front to back for a four-legged animal"
        return out
    legs = trace_legs(W, feet)
    tops = {k: (legs[k]["top"] - lo[2]) / H for k in legs}
    out["leg_tops"] = {k: round(float(v), 3) for k, v in tops.items()}
    if min(tops.values()) < 0.08:
        out["reason"] = "the legs join the body right at the ground"
        return out
    # Furniture also stands on four feet. An animal's feet sit under its body, with the head (and often a tail)
    # reaching past them, its front and hind legs are about as long as each other, and something (the head) rises
    # above the back at the front end. A chair or table has its feet at the corners (the armchair measured 0.83 of
    # its length apart, the horse 0.48, the dog 0.55) and legs of very different lengths under seat and arms.
    front_y = (feet["LF"][1] + feet["RF"][1]) / 2
    hind_y = (feet["LH"][1] + feet["RH"][1]) / 2
    spread = (hind_y - front_y) / max(L, 1e-9)
    f_top = (tops["LF"] + tops["RF"]) / 2
    h_top = (tops["LH"] + tops["RH"]) / 2
    leg_ratio = max(f_top, h_top) / max(min(f_top, h_top), 1e-9)
    croup = body_top(W, hind_y, 0.04 * H)
    front = W[W[:, 1] < lo[1] + 0.25 * L]
    rise = (float(front[:, 2].max()) - croup) / H if len(front) else 0.0
    out.update({"feet_spread": round(spread, 3), "leg_ratio": round(leg_ratio, 3), "head_rise": round(rise, 3)})
    if spread > 0.72:
        out["reason"] = "the feet are at the corners, like furniture"
        return out
    if leg_ratio > 1.8:
        out["reason"] = "front and hind legs are very different lengths"
        return out
    if rise < 0.05:
        out["reason"] = "nothing rises at the front end like a head"
        return out
    out["quadruped"] = True
    out["reason"] = "four legs, front and hind pairs"
    return out


# ---------------------------------------------------------------- gaits
# Phase (when each foot touches down, as a share of the cycle) and duty (share of the cycle on the ground).
# walk: four even beats LH, LF, RH, RF; trot: diagonal pairs together; canter (right lead): LH, then RH with LF,
# then RF, then a moment in the air; gallop (transverse, right lead): LH, RH, LF, RF, then a longer flight.
GAITS = {
    "Walk": {"phase": {"LH": 0.0, "LF": 0.25, "RH": 0.5, "RF": 0.75}, "duty": 0.62, "stride": 0.55, "lift": 0.07,
             "cycle": 1.05, "fold": (60, 35), "bob": 0.012, "pitch": 1.0, "nod": 5.0, "hips_drop": 0.015},
    "Trot": {"phase": {"LH": 0.0, "RF": 0.0, "RH": 0.5, "LF": 0.5}, "duty": 0.42, "stride": 0.62, "lift": 0.11,
             "cycle": 0.70, "fold": (85, 50), "bob": 0.03, "pitch": 1.0, "nod": 1.0, "hips_drop": 0.03},
    "Canter": {"phase": {"LH": 0.0, "RH": 0.25, "LF": 0.25, "RF": 0.5}, "duty": 0.40, "stride": 0.70, "lift": 0.12,
               "cycle": 0.60, "fold": (95, 55), "bob": 0.035, "pitch": 5.0, "nod": 8.0, "hips_drop": 0.035},
    "Gallop": {"phase": {"LH": 0.0, "RH": 0.12, "LF": 0.38, "RF": 0.5}, "duty": 0.28, "stride": 0.80, "lift": 0.14,
               "cycle": 0.48, "fold": (110, 65), "bob": 0.045, "pitch": 6.0, "nod": 10.0, "hips_drop": 0.045},
}
# Cycle times above are for a horse whose leg (hip height) is REF_LEG model units; others scale by the square
# root of their leg length (dynamic similarity: same Froude number), strides scale with the leg.
REF_LEG = 0.55
FPS = 30


def cycle_frames(gait: str, leg: float) -> int:
    t = GAITS[gait]["cycle"] * math.sqrt(max(leg, 1e-3) / REF_LEG)
    return max(12, int(round(t * FPS)))


def stride_length(gait: str, leg: float) -> float:
    """How far a planted foot travels back under the body during one stance (in place), in model units."""
    return GAITS[gait]["stride"] * leg


def foot_phase(t: float, start: float, duty: float) -> tuple[bool, float]:
    """(on the ground, progress 0..1 through the stance or the swing) at cycle time t for a foot touching down at start."""
    u = (t - start) % 1.0
    if u < duty:
        return True, u / duty
    return False, (u - duty) / (1.0 - duty)


def support(gait: str, n: int = 120, smooth: float = 0.12) -> dict:
    """How many front, hind and all feet are on the ground through the cycle, softened over a short window
    (a share of the cycle). Drives the body's bob, pitch and the head's nod."""
    g = GAITS[gait]
    ts = np.arange(n) / n
    on = {k: np.array([1.0 if foot_phase(t, g["phase"][k], g["duty"])[0] else 0.0 for t in ts]) for k in LEGS}
    w = max(1, int(round(smooth * n)))
    kern = np.hanning(2 * w + 1)
    kern /= kern.sum()

    def soft(a):
        ext = np.concatenate([a[-w:], a, a[:w]])
        return np.convolve(ext, kern, mode="valid")

    front = soft(on["LF"] + on["RF"])
    hind = soft(on["LH"] + on["RH"])
    return {"t": ts, "front": front, "hind": hind, "all": front + hind}


def normalise(a: np.ndarray) -> np.ndarray:
    span = float(a.max() - a.min())
    return (a - a.mean()) / span * 2 if span > 1e-9 else np.zeros_like(a)


def footfall_order(gait: str) -> list[list[str]]:
    """The beats of a gait: feet that touch down together, in order."""
    g = GAITS[gait]
    beats: dict[float, list[str]] = {}
    for k in LEGS:
        beats.setdefault(round(g["phase"][k], 3), []).append(k)
    return [sorted(beats[p]) for p in sorted(beats)]


def flight_share(gait: str, n: int = 400) -> float:
    """Share of the cycle with no foot on the ground."""
    g = GAITS[gait]
    air = 0
    for i in range(n):
        t = i / n
        if not any(foot_phase(t, g["phase"][k], g["duty"])[0] for k in LEGS):
            air += 1
    return air / n
