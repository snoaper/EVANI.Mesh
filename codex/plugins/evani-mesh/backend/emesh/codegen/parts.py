"""Split a model into the parts a seed may vary: body, head, limbs, accessories.

A seed changes each part's size along its own axes and slides it a little where it meets its parent
(vary.py, and the same in the browser). For that to give a believable new object the parts have to mean
something, so this is not a plain convex decomposition:

  1. Start from small pieces. Ours come from the solid's local thickness: a leg is thinner than the body
     it joins, a neck thinner than the head, so cutting where the thickness steps cuts at branches and at
     necks, in well under a second. CoACD's convex pieces (MIT, Xinyue Wei and Minghua Liu, see
     LICENSE-COACD.txt) can be used instead (method "coacd"); they take minutes and are kept for comparison.
  2. Fold the model on its mirror plane, so the pieces of one side stand for both. Whatever is cut on the
     left is cut the same on the right: mirrored parts are matched by construction, and get the same numbers.
  3. Join pieces that are one body. Looking along the joint, its area is compared with the outline of the
     bigger piece: nearly the same means one part (two lengths of one limb, two slices of a torso), much
     smaller means another part (a shoulder, a neck, where an ear meets a head). Specks join a neighbour.
  4. Hang the parts on a tree from the largest central part, each child attached where it touches its parent,
     and give each a frame (its own long axis) and ranges: thin parts may not get much thinner.

A rigged character skips 1-3: its bones already say what the parts are (rig.py).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .fit import fit_field, net_faces, net_vertices

GRID = 56            # label grid cells across the longest dimension
SPECK = .006         # a piece under this share of the volume is not a part of its own
BOND = .5            # joint area over the bigger piece's outline, seen along the joint: above this, one part
MAX_PARTS = 30
CENTRAL = .30        # share of a piece's cross-section lying on the mirror plane that makes it central
EMBEDDED = .5        # a piece sharing this much of its skin with one neighbour lies inside it
THICKNESS_STEP = 1.3   # pieces are cut where the local thickness changes by this factor


@dataclass
class Parts:
    labels: np.ndarray        # a part number at every grid point; half the grid when `mirror` is set
    size: tuple               # the whole grid
    origin: np.ndarray
    resolution: int
    mirror: int | None        # the axis the label grid is folded on (the stored half is the low side)
    flip: int | None          # the axis a mirrored pair's slide is turned on
    table: list               # per part: parent, twin, attach, x, y, length, girth, slide, name ...
    report: dict
    solid: np.ndarray         # the whole grid's solid cells, for checks and pictures
    full: np.ndarray          # the part number of every solid cell (-1 elsewhere), unfolded

    def at(self, cells: np.ndarray) -> np.ndarray:
        """Part numbers at whole-grid cells (N, 3), unfolding the stored half."""
        cells = np.asarray(cells).copy()
        twin = np.array([p["twin"] for p in self.table])
        flipped = np.zeros(len(cells), bool)
        if self.mirror is not None:
            flipped = cells[:, self.mirror] >= self.labels.shape[self.mirror]
            cells[flipped, self.mirror] = self.size[self.mirror] - 1 - cells[flipped, self.mirror]
        found = self.labels[tuple(cells.T)].astype(int)
        return np.where(flipped, twin[found], found)


def fill_nearest(labels: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    """Give every unlabelled cell (-1) the label of the nearest labelled one; cells outside `mask` stay -1."""
    if not (labels >= 0).any():
        raise ValueError("no part could be found in this model")
    nearest = ndimage.distance_transform_edt(labels < 0, return_distances=False, return_indices=True)
    out = labels[tuple(nearest)]
    if mask is not None:
        out = np.where(mask, out, -1)
    return out


def compact(labels: np.ndarray) -> np.ndarray:
    """The same labels numbered 0..K-1 without gaps (-1 stays)."""
    used = np.unique(labels[labels >= 0])
    renumber = np.full(int(labels.max()) + 2, -1)
    renumber[used] = np.arange(len(used))
    return np.where(labels >= 0, renumber[np.maximum(labels, 0)], -1)


# ---------------------------------------------------------------- 1. small pieces
def local_thickness(solid: np.ndarray) -> np.ndarray:
    """For every solid cell, the radius (in cells) of the biggest ball inside the solid that covers it."""
    depth = ndimage.distance_transform_edt(solid)
    thickness = np.where(solid, 1.0, 0.0)
    radius = float(depth.max())
    while radius > 1:
        covered = ndimage.distance_transform_edt(depth < radius) < radius   # within `radius` of a centre that deep
        thickness = np.where(solid & covered, np.maximum(thickness, radius), thickness)
        radius /= 1.12
    return thickness


def thickness_pieces(solid: np.ndarray, step: float = THICKNESS_STEP) -> np.ndarray:
    """Our own starting pieces: connected regions of like thickness. Labels on the grid, -1 outside."""
    thickness = local_thickness(solid)
    level = np.where(solid, np.floor(np.log(np.maximum(thickness, 1)) / np.log(step)).astype(int), -1)
    pieces = np.full(solid.shape, -1)
    count = 0
    for value in np.unique(level[solid]):
        found, n = ndimage.label(level == value)
        pieces[found > 0] = found[found > 0] - 1 + count
        count += n
    return pieces


def coacd_pieces(field, origin, resolution, seed=0, threshold=.05, **settings):
    """CoACD's convex pieces of the solid, as (vertices, faces) in the fit's frame. None without CoACD."""
    try:
        import coacd
    except ImportError:
        return None
    cells, vertices = net_vertices(field)
    faces = net_faces(field, cells)
    points = vertices / resolution + origin
    a, b, c = (points[faces[:, i]] for i in range(3))
    if np.einsum("ij,ij->", a, np.cross(b, c)) < 0:   # CoACD wants the outside facing out
        faces = faces[:, ::-1]
    coacd.set_log_level("error")
    mesh = coacd.Mesh(points.astype(np.float64), faces.astype(np.int32))
    options = dict(max_convex_hull=64, preprocess_mode="auto", max_ch_vertex=64)
    options.update(settings)
    return coacd.run_coacd(mesh, threshold=threshold, seed=int(seed), **options)


def label_by_hulls(points: np.ndarray, hulls, margin: float) -> np.ndarray:
    """The convex piece each point lies in (or lies nearest to), -1 when none is near."""
    from scipy.spatial import ConvexHull, QhullError
    best = np.full(len(points), np.inf)
    label = np.full(len(points), -1)
    for k, (vertices, _) in enumerate(hulls):
        vertices = np.asarray(vertices, np.float64)
        try:
            planes = ConvexHull(vertices).equations
        except (QhullError, ValueError):
            continue   # a flat piece has no inside
        near = np.all((points >= vertices.min(0) - margin) & (points <= vertices.max(0) + margin), axis=1)
        if not near.any():
            continue
        outside = (points[near] @ planes[:, :3].T + planes[:, 3]).max(axis=1)
        take = outside < best[near]
        index = np.flatnonzero(near)[take]
        best[index] = outside[take]
        label[index] = k
    label[best > margin] = -1
    return label


# ---------------------------------------------------------------- 2-3. fold on the mirror, join into parts
def contacts(labels: np.ndarray, count: int) -> np.ndarray:
    """How many cell faces each pair of labels shares."""
    shared = np.zeros((count, count), np.int64)
    for axis in range(3):
        a = np.moveaxis(labels, axis, 0)[:-1].ravel()
        b = np.moveaxis(labels, axis, 0)[1:].ravel()
        touching = (a >= 0) & (b >= 0) & (a != b)
        np.add.at(shared, (a[touching], b[touching]), 1)
    return shared + shared.T


def outline(cells: np.ndarray, normal: np.ndarray) -> int:
    """The area of the cells' shadow along `normal`, in grid cells."""
    if not len(cells):
        return 0
    side = np.eye(3)[np.argmin(np.abs(normal))]
    u = np.cross(normal, side)
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    flat = np.rint(np.column_stack((cells @ u, cells @ v))).astype(np.int64)
    return len(np.unique(flat[:, 0] * 100003 + flat[:, 1]))


def join(labels: np.ndarray, folded: bool, odd=True, bond=BOND, speck=SPECK, max_parts=MAX_PARTS):
    """Join pieces into parts.

    labels   the piece of every cell, -1 outside. When `folded`, this is the low half of a model folded on
             its mirror plane, the mirror axis first; `odd` says the plane runs through the last layer of
             cells rather than just past it.
    Returns the new labels (0..K-1, biggest first) and, per part, whether it is central (on the plane).
    """
    count = int(labels.max()) + 1
    shape = np.array(labels.shape)
    flat = labels.ravel()
    volume = np.bincount(flat[flat >= 0], minlength=count).astype(float)
    on_plane = np.zeros(count)
    if folded:
        last = labels[-1]
        on_plane = np.bincount(last[last >= 0], minlength=count).astype(float)
    alive = volume > 0
    owner = np.arange(count)
    cells_of = [np.argwhere(labels == k).astype(float) for k in range(count)]
    # Every pair of touching cells with different labels: cell a, cell b and the step from a to b.
    index = np.arange(labels.size).reshape(labels.shape)
    seams = []
    for axis in range(3):
        a = np.moveaxis(labels, axis, 0)[:-1].ravel()
        b = np.moveaxis(labels, axis, 0)[1:].ravel()
        touching = (a >= 0) & (b >= 0) & (a != b)
        ia = np.moveaxis(index, axis, 0)[:-1].ravel()[touching]
        ib = np.moveaxis(index, axis, 0)[1:].ravel()[touching]
        seams.append(np.column_stack((ia, ib, np.full(len(ia), axis))))
    seams = np.concatenate(seams)
    seam_cells = np.column_stack(np.unravel_index(seams[:, 0], labels.shape)).astype(float)
    seam_step = np.eye(3)[seams[:, 2]]
    first, second = flat[seams[:, 0]].copy(), flat[seams[:, 1]].copy()
    # Faces each piece shows to the outside (those it shares with other pieces are in the seams).
    bare = np.zeros(count)
    for axis in range(3):
        a = np.moveaxis(labels, axis, 0)[:-1].ravel()
        b = np.moveaxis(labels, axis, 0)[1:].ravel()
        bare += np.bincount(a[(a >= 0) & (b < 0)], minlength=count) + np.bincount(b[(b >= 0) & (a < 0)], minlength=count)
    # Cell k of the stored half meets its mirror image at mirror_at - k.
    mirror_at = 2 * (shape[0] - 1) + (0 if odd else 1)

    def central():
        return on_plane >= CENTRAL * np.maximum(volume, 1) ** (2 / 3)

    def whole():
        # A central piece is half of a part: count its other half too.
        return volume * np.where(central(), 2, 1)

    def unfolded(cells, yes):
        if not (yes and folded):
            return cells
        other = cells.copy()
        other[:, 0] = mirror_at - other[:, 0]
        return np.concatenate((cells, other))

    cache = {}

    def strength(a, b, mid):
        """How much the joint between a and b looks like the inside of one part (0 to 1)."""
        key = (min(a, b), max(a, b))
        if key in cache:
            return cache[key]
        forward = (first == a) & (second == b)
        back = (first == b) & (second == a)
        steps = np.concatenate((seam_step[forward], -seam_step[back]))
        normal = steps.mean(axis=0)
        skin = [bare[k] + np.count_nonzero(((first == k) | (second == k)) & (first != second)) for k in (a, b)]
        if np.linalg.norm(normal) < .3 or len(steps) >= EMBEDDED * min(skin):
            value = 1.0     # the joint wraps around, or is most of a piece's skin: one sits inside the other
        else:
            normal /= np.linalg.norm(normal)
            joint = np.concatenate((seam_cells[forward], seam_cells[back] + seam_step[back]))
            area = outline(unfolded(joint, mid[a] and mid[b]), normal)
            widest = max(outline(unfolded(cells_of[a], mid[a]), normal), outline(unfolded(cells_of[b], mid[b]), normal))
            value = min(1.0, area / max(widest, 1))
        cache[key] = value
        return value

    def merge(a, b):
        volume[a] += volume[b]
        on_plane[a] += on_plane[b]
        bare[a] += bare[b]
        volume[b] = on_plane[b] = bare[b] = 0
        alive[b] = False
        owner[owner == b] = a
        cells_of[a] = np.concatenate((cells_of[a], cells_of[b]))
        cells_of[b] = np.zeros((0, 3))
        first[first == b] = a
        second[second == b] = a
        for key in [k for k in cache if a in k or b in k]:
            del cache[key]

    def parts_now():
        return int(np.sum(np.where(central(), 1, 2)[alive])) if folded else int(alive.sum())

    total = whole()[alive].sum()
    # Crumbs first, many at a time: a piece of a few cells joins the neighbour it shares most faces with.
    for _ in range(4):
        apart = first != second
        crumbs = alive & (volume <= 6)
        if not apart.any() or not crumbs.any():
            break
        a, b = first[apart], second[apart]
        faces = {}
        for x, y in ((a, b), (b, a)):
            keys, counts = np.unique(np.column_stack((x, y))[crumbs[x]], axis=0, return_counts=True)
            for (crumb, other), n in zip(keys, counts):
                if volume[other] > volume[crumb] and n > faces.get(int(crumb), (0, 0))[0]:
                    faces[int(crumb)] = (n, int(other))
        if not faces:
            break
        for crumb, (_, other) in faces.items():
            target = int(owner[other])
            if alive[crumb] and alive[target] and target != crumb:
                merge(target, crumb)
    while True:
        size, mid = whole(), central()
        apart = first != second
        if not apart.any():
            break
        pairs, faces = np.unique(np.column_stack((np.minimum(first, second), np.maximum(first, second)))[apart],
                                 axis=0, return_counts=True)
        small = [i for i in np.flatnonzero(alive) if size[i] < speck * total and np.any(pairs == i)]
        if small:
            i = min(small, key=lambda k: size[k])
            touching = np.any(pairs == i, axis=1)
            pair = pairs[touching][np.argmax(faces[touching])]
            merge(int(pair[0] if pair[1] == i else pair[1]), int(i))
            continue
        values = np.array([strength(int(a), int(b), mid) for a, b in pairs])
        best = int(np.argmax(values))
        if values[best] < bond and parts_now() <= max_parts:
            break
        a, b = (int(v) for v in pairs[best])
        a, b = (a, b) if size[a] >= size[b] else (b, a)
        merge(a, b)
    # Loose bits that touch nothing (stray fragments, leaves): each joins the part nearest to it.
    while alive.sum() > 1:
        size = whole()
        ids = np.flatnonzero(alive)
        i = int(ids[np.argmin(size[ids])])
        if size[i] >= speck * total and parts_now() <= max_parts:
            break
        middle = cells_of[i].mean(axis=0)
        others = [k for k in ids if k != i]
        gaps = [np.min(np.linalg.norm(cells_of[k] - middle, axis=1)) for k in others]
        merge(int(others[int(np.argmin(gaps))]), i)
    order = sorted(np.flatnonzero(alive), key=lambda k: -whole()[k])
    renumber = np.full(count, -1)
    for new, old in enumerate(order):
        renumber[owner == old] = new
    out = np.where(labels >= 0, renumber[np.maximum(labels, 0)], -1)
    return out, central()[order]


def sections(labels: np.ndarray, mirror_axis: int | None, least: int = 3, share: float = .85) -> np.ndarray:
    """A model that is nearly all one part (a tree, a house, a chest) has nothing to vary but its whole
    size. Cut that part into three sections along its longest axis, so its proportions can change too:
    a taller roof on the same walls, a wider crown on the same trunk. Returns `labels` itself when the
    model already has enough parts."""
    count = int(labels.max()) + 1
    volume = np.bincount(labels[labels >= 0], minlength=count)
    if count >= least and volume.max() < share * volume.sum():
        return labels
    big = int(np.argmax(volume))
    cells = np.argwhere(labels == big)
    spread = np.ptp(cells, axis=0).astype(float)
    if mirror_axis is not None:
        spread[mirror_axis] = -1      # never across the mirror plane: the sections stay central
    long = int(np.argmax(spread))
    low, high = cells[:, long].min(), cells[:, long].max() + 1
    edges = np.rint(low + (high - low) * np.array([1 / 3, 2 / 3])).astype(int)
    out = labels.copy()
    along = np.arange(labels.shape[long]).reshape([-1 if a == long else 1 for a in range(3)])
    for k, edge in enumerate(edges):
        out[(labels == big) & (along >= edge)] = count + k
    return compact(out)


# ---------------------------------------------------------------- 4. tree, frames, ranges
def frame_of(points: np.ndarray, mirror_axis: int | None, centre: float):
    """A part's own axes (longest first) and its extent along the longest and the shortest."""
    mean = points.mean(axis=0)
    spread = np.cov((points - mean).T) if len(points) > 3 else np.eye(3) * 1e-6
    if mirror_axis is not None:
        # The part and its mirror image together: the mirror axis is one of its own axes.
        spread = spread.copy()
        spread[mirror_axis] = spread[:, mirror_axis] = 0
        spread[mirror_axis, mirror_axis] = np.mean((points[:, mirror_axis] - centre) ** 2)
    values, vectors = np.linalg.eigh(spread + np.eye(3) * 1e-9)
    order = np.argsort(values)[::-1]
    extent = np.sqrt(12 * np.maximum(values[order], 0))
    return vectors[:, order[0]], vectors[:, order[1]], float(extent[0]), float(extent[2])


def build_table(labels, central, origin, resolution, axis, centre, parent_of=None, attach_of=None, names=None):
    """The part table for a (folded) label grid: tree, attach points, frames and ranges.

    labels    part numbers on the grid, -1 outside (folded on `axis` when the parts are mirrored)
    central   per part, whether it sits on the mirror plane (always True without folding)
    parent_of, attach_of   given for a rig; otherwise worked out from which parts touch
    Returns the table for the unfolded parts: the folded ones first, then the twins of the paired ones.
    """
    count = int(labels.max()) + 1
    folded = axis is not None and not all(central)
    volume = np.bincount(labels[labels >= 0], minlength=count).astype(float)
    whole = volume * (np.where(central, 2, 1) if axis is not None else 1)
    shared = contacts(labels, count)
    cells = [np.argwhere(labels == k) for k in range(count)]
    points = [c / resolution + origin for c in cells]
    middle = [p.mean(axis=0) if len(p) else np.zeros(3) for p in points]

    if parent_of is None:
        root = int(np.argmax(np.where(central, whole, 0))) if any(central) else int(np.argmax(whole))
        parent_of = {root: -1}
        while len(parent_of) < count:
            best = None
            for child in range(count):
                if child in parent_of:
                    continue
                for parent in parent_of:
                    # A part on the mirror plane hangs on another such part, so it never leans to one side.
                    if axis is not None and central[child] and not central[parent]:
                        continue
                    if shared[child, parent] and (best is None or shared[child, parent] > best[0]):
                        best = (shared[child, parent], child, parent)
            if best is None:
                # Nothing left touches the tree: hang the nearest loose part on the part closest to it.
                loose = [k for k in range(count) if k not in parent_of]
                options = [(np.linalg.norm(middle[c] - middle[p]), c, p) for c in loose for p in parent_of
                           if not (axis is not None and central[c] and not central[p])]
                best = min(options or [(0, loose[0], root)])
            parent_of[best[1]] = best[2]
    table = []
    grown = [ndimage.binary_dilation(labels == k) for k in range(count)]
    for k in range(count):
        parent = parent_of[k]
        if attach_of is not None:
            attach = np.asarray(attach_of[k], float)
        elif parent < 0:
            attach = middle[k].copy()
        else:
            seam = ((labels == k) & grown[parent]) | ((labels == parent) & grown[k])
            if seam.any():
                attach = np.argwhere(seam).mean(axis=0) / resolution + origin
            else:
                attach = points[k][np.argmin(np.linalg.norm(points[k] - middle[parent], axis=1))].copy()
        on_plane = axis is not None and bool(central[k])
        if on_plane and attach_of is None and (parent < 0 or central[parent]):
            attach[axis] = centre
        x, y, long, thin = frame_of(points[k], axis if on_plane else None, centre)
        radius = (3 * whole[k] / resolution ** 3 / (4 * np.pi)) ** (1 / 3)
        table.append(dict(parent=int(parent), twin=k, attach=attach, x=x, y=y, length=1.0,
                          girth=float(np.clip(thin / .05, .35, 1)),          # thin parts may not get much thinner
                          # a slide is small beside the part itself, so a thin part never shears off
                          slide=0.0 if parent < 0 else float(min(.025, .18 * radius, .3 * thin)),
                          volume=float(whole[k] / resolution ** 3), long=long, thin=thin,
                          central=bool(central[k]) or axis is None, name=(names or {}).get(k, f"part {k + 1}")))
    if folded:
        def mirrored(v, point=False):
            v = np.array(v, float)
            v[axis] = (2 * centre - v[axis]) if point else -v[axis]
            return v
        pairs = [k for k in range(count) if not central[k]]
        twin_of = {k: count + i for i, k in enumerate(pairs)}
        for k in pairs:
            part = table[k]
            part["twin"] = twin_of[k]
            parent = part["parent"]
            table.append(dict(part, twin=k, parent=twin_of.get(parent, parent), attach=mirrored(part["attach"], True),
                              x=mirrored(part["x"]), y=mirrored(part["y"]), name=part["name"] + " (mirror)"))
    return table


# ---------------------------------------------------------------- the whole split
def split(scene, symmetry=None, rig=None, seed=0, grid=GRID, method="auto", bond=BOND, coacd_settings=None,
          hulls=None) -> Parts:
    """Split `scene` (fit.Scene) into parts. `symmetry` is symmetry.detect's result or None.

    method  "auto" (the rig when given and usable, else our thickness pieces, joined), "thickness",
            "coacd" (CoACD's pieces, folded and joined the same way), or "coacd-plain" (CoACD's pieces as
            they come, every piece a part: only for comparison)
    hulls   CoACD pieces worked out earlier (they take minutes), for the two coacd methods
    """
    axis, centre, frame = (None, 0.0, None) if symmetry is None else symmetry[:3]
    triangles = scene.triangles if frame is None else scene.triangles @ frame
    mirror = None if axis is None else (axis, centre)
    origin, field = fit_field(triangles, grid, 31, .25, mirror, 1)
    solid = field < 0
    report = dict(grid=list(solid.shape), solid_cells=int(solid.sum()), mirrored=axis is not None)

    def whole(labels, table, mirror_axis, flip):
        dense = fill_nearest(labels).astype(np.uint8)
        parts = Parts(dense, solid.shape, origin, grid, mirror_axis, flip, table, report, solid, None)
        cells = np.argwhere(solid)
        parts.full = np.full(solid.shape, -1)
        parts.full[tuple(cells.T)] = parts.at(cells)
        report.update(parts=len(table), pairs=sum(p["twin"] != i for i, p in enumerate(table)) // 2)
        return parts

    if rig is not None and method == "auto":
        from .rig import rig_parts
        found = rig_parts(rig, scene, frame, solid, origin, grid, axis, centre)
        if found is not None:
            labels, table, names = found
            report.update(method="rig", names=names)
            return whole(labels, table, None, 0 if axis is None else axis)

    pieces = None
    if method in ("coacd", "coacd-plain"):
        if hulls is None:
            hulls = coacd_pieces(field, origin, grid, seed, **(coacd_settings or {}))
        if hulls is None:
            raise RuntimeError("CoACD is not installed")
        cells = np.argwhere(solid)
        found = label_by_hulls(cells / grid + origin, hulls, 1.5 / grid)
        pieces = np.full(solid.shape, -1)
        pieces[tuple(cells.T)] = found
        pieces = fill_nearest(pieces, solid)
        report.update(method="coacd", pieces=len(hulls))
    if pieces is None:
        pieces = thickness_pieces(solid)
        report.update(method="thickness", pieces=int(pieces.max()) + 1)

    if method == "coacd-plain":
        # CoACD's own answer, for comparison: every convex piece a part, no mirror, tree by contact.
        labels = compact(pieces)
        table = build_table(labels, [True] * (int(labels.max()) + 1), origin, grid, None, centre)
        report.update(method="coacd-plain")
        return whole(labels, table, None, None)

    if axis is None:
        labels, central = join(compact(pieces), False, bond=bond)
        labels = sections(labels, None)
        table = build_table(labels, [True] * (int(labels.max()) + 1), origin, grid, None, centre)
        return whole(labels, table, None, None)

    # Fold on the mirror plane: the low side's pieces stand for both sides.
    turned = np.moveaxis(solid, axis, 0)
    half = (turned.shape[0] + 1) // 2
    low, high = turned[:half], turned[::-1][:half]
    folded = np.where(low, np.moveaxis(pieces, axis, 0)[:half], -1)
    if not (folded >= 0).any():
        folded = np.where(high, np.moveaxis(pieces, axis, 0)[::-1][:half], -1)
    folded = compact(fill_nearest(folded, low | high))
    joined, central = join(folded, True, odd=turned.shape[0] % 2 == 1, bond=bond)
    cut = sections(joined, 0)
    if cut is not joined:
        # The new sections are numbered after the parts there were, and lie on the plane like their part.
        central = np.concatenate((central, np.ones(int(cut.max()) + 1 - len(central), bool)))
        joined = cut
    joined = np.moveaxis(joined, 0, axis)
    table = build_table(joined, list(central), origin, grid, axis, centre)
    return whole(joined, table, axis, axis)
