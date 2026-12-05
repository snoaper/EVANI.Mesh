"""Fit a procedural implicit surface and material to a GLB's rest geometry."""

import argparse
import base64
import io
import json
import sys
import warnings
import zlib
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.cluster.vq import kmeans2
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from symmetry import detect, material_pairs, shape_code, sign_bytes

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "meshy-wasm-pipeline" / "tools"))
from glb import Glb

BITS = np.array([(i >> 2, i >> 1 & 1, i & 1) for i in range(8)])
EDGES = [(i, i ^ bit) for bit in (4, 2, 1) for i in range(8) if not i & bit]
CHANNEL_WEIGHTS = np.array([1, 1, 1, .9, .9, .9, .32, .32], dtype=np.float32)


def transform(node):
    if "matrix" in node:
        return np.array(node["matrix"]).reshape(4, 4).T
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_quat(node.get("rotation", [0, 0, 0, 1])).as_matrix()
    matrix[:3, :3] *= node.get("scale", [1, 1, 1])
    matrix[:3, 3] = node.get("translation", [0, 0, 0])
    return matrix


class Scene:
    def __init__(self, path):
        self.glb = Glb(path)
        doc = self.glb.j
        self.primitives = []
        self.bases = []
        self.images = {}

        def visit(index, parent):
            node = doc["nodes"][index]
            matrix = parent @ transform(node)
            if "mesh" in node:
                for primitive in doc["meshes"][node["mesh"]]["primitives"]:
                    mode = primitive.get("mode", 4)
                    if mode not in (4, 5, 6):
                        continue
                    attrs = primitive["attributes"]
                    pos = self.glb.accessor(attrs["POSITION"])
                    pos = pos @ matrix[:3, :3].T + matrix[:3, 3]
                    ids = (self.glb.accessor(primitive["indices"]).ravel()
                           if "indices" in primitive else np.arange(len(pos)))
                    if mode == 4:
                        faces = ids.reshape(-1, 3)
                    elif mode == 5:
                        faces = np.column_stack((ids[:-2], ids[1:-1], ids[2:]))
                        faces[1::2] = faces[1::2, [1, 0, 2]]
                    else:
                        faces = np.column_stack((np.full(len(ids) - 2, ids[0]), ids[1:-1], ids[2:]))
                    mat = doc.get("materials", [{}])[primitive["material"]] if "material" in primitive else {}
                    self.primitives.append((pos[faces], attrs, faces, mat))
                    self.bases.append(matrix[:3, :3])
            for child in node.get("children", []):
                visit(child, matrix)

        for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
            visit(root, np.eye(4))
        if not self.primitives:
            raise ValueError("the active scene contains no supported triangles")
        self.triangles = np.concatenate([p[0] for p in self.primitives])
        bounds = self.triangles.reshape(-1, 3)
        self.lo, self.hi = bounds.min(axis=0), bounds.max(axis=0)
        if not np.all(np.isfinite(bounds)) or not np.any(self.lo < self.hi):
            raise ValueError("the active scene has invalid or zero bounds")
        self.center = (self.lo + self.hi) / 2
        self.scale = np.max(self.hi - self.lo)
        self.triangles = (self.triangles - self.center) / self.scale
        self.ends = np.cumsum([len(p[0]) for p in self.primitives])

    def texture(self, info, attrs, faces, bary, srgb=False):
        if not info:
            return np.ones((len(faces), 4), dtype=np.float32)
        tex = self.glb.j["textures"][info["index"]]
        uv_transform = info.get("extensions", {}).get("KHR_texture_transform", {})
        uv_key = f'TEXCOORD_{uv_transform.get("texCoord", info.get("texCoord", 0))}'
        if uv_key not in attrs:
            return np.ones((len(faces), 4), dtype=np.float32)
        if "source" not in tex:
            raise ValueError("material textures need an embedded PNG, JPEG or WebP source")
        image_id = tex["source"]
        if image_id not in self.images:
            spec = self.glb.j["images"][image_id]
            if "bufferView" in spec:
                data = self.glb.view_bytes(spec["bufferView"])
            elif spec.get("uri", "").startswith("data:"):
                data = base64.b64decode(spec["uri"].split(",", 1)[1])
            else:
                raise ValueError("material textures must be embedded in the GLB")
            with Image.open(io.BytesIO(data)) as image:
                self.images[image_id] = np.asarray(image.convert("RGBA"))
        image = self.images[image_id]
        uv = np.einsum("ni,nij->nj", bary, self.glb.accessor(attrs[uv_key])[faces])
        if uv_transform:
            angle = uv_transform.get("rotation", 0)
            c, s = np.cos(angle), np.sin(angle)
            uv = (uv * uv_transform.get("scale", [1, 1])) @ [[c, s], [-s, c]]
            uv += uv_transform.get("offset", [0, 0])
        dims = np.array(image.shape[:2][::-1])
        xy = uv * dims - .5
        pixel = np.floor(xy).astype(np.int32)
        frac = (xy - pixel).astype(np.float32)
        sampler = self.glb.j.get("samplers", [{}])[tex["sampler"]] if "sampler" in tex else {}

        def wrap(v, axis):
            dim = dims[axis]
            mode = sampler.get(("wrapS", "wrapT")[axis], 10497)
            if mode == 33071:
                return np.clip(v, 0, dim - 1)
            if mode == 33648:
                return np.minimum(v % (2 * dim), 2 * dim - 1 - v % (2 * dim))
            return v % dim

        def texels(x, y):
            values = image[wrap(y, 1), wrap(x, 0)] / np.float32(255)
            if srgb:
                values[:, :3] = to_linear(values[:, :3])
            return values

        if sampler.get("magFilter") == 9728:
            nearest = pixel + (frac >= .5)
            return texels(nearest[:, 0], nearest[:, 1])
        colour = np.zeros((len(faces), 4), dtype=np.float32)
        for ix, iy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            weight = (frac[:, 0] if ix else 1 - frac[:, 0]) * (frac[:, 1] if iy else 1 - frac[:, 1])
            colour += weight[:, None] * texels(pixel[:, 0] + ix, pixel[:, 1] + iy)
        return colour

    def colours(self, triangle_ids, barycentric):
        colours = np.empty((len(triangle_ids), 8), dtype=np.float32)
        primitive_ids = np.searchsorted(self.ends, triangle_ids, side="right")
        for index, (_, attrs, faces, material) in enumerate(self.primitives):
            mask = primitive_ids == index
            if not np.any(mask):
                continue
            local = triangle_ids[mask] - (self.ends[index - 1] if index else 0)
            corners = faces[local]
            bary = barycentric[mask]
            pbr = material.get("pbrMetallicRoughness", {})
            base = self.texture(pbr.get("baseColorTexture"), attrs, corners, bary, srgb=True)[:, :3]
            base *= pbr.get("baseColorFactor", [1, 1, 1, 1])[:3]
            if "COLOR_0" in attrs:
                colours_at_corners = self.glb.accessor(attrs["COLOR_0"])[corners][..., :3]
                base *= np.einsum("ni,nij->nj", bary, colours_at_corners)
            emission = self.texture(material.get("emissiveTexture"), attrs, corners, bary, srgb=True)[:, :3]
            emission *= material.get("emissiveFactor", [0, 0, 0])
            strength = material.get("extensions", {}).get("KHR_materials_emissive_strength", {})
            emission *= strength.get("emissiveStrength", 1)
            mr = self.texture(pbr.get("metallicRoughnessTexture"), attrs, corners, bary)
            rough = mr[:, 1] * pbr.get("roughnessFactor", 1)
            metallic = mr[:, 2] * pbr.get("metallicFactor", 1)
            colours[mask] = np.column_stack((to_srgb(base), to_srgb(emission), rough, metallic))
        return np.clip(colours, 0, 1)

    def normals(self, triangle_ids, barycentric):
        triangles = self.triangles[triangle_ids]
        normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        primitive_ids = np.searchsorted(self.ends, triangle_ids, side="right")
        for index, (_, attrs, faces, _) in enumerate(self.primitives):
            mask = primitive_ids == index
            if not np.any(mask) or "NORMAL" not in attrs:
                continue
            local = triangle_ids[mask] - (self.ends[index - 1] if index else 0)
            vertices = self.glb.accessor(attrs["NORMAL"])[faces[local]] @ np.linalg.pinv(self.bases[index])
            vertices /= np.maximum(np.linalg.norm(vertices, axis=2, keepdims=True), 1e-8)
            normals[mask] = np.einsum("ni,nij->nj", barycentric[mask], vertices)
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)
        return normals


def to_linear(srgb):
    return np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)


def to_srgb(linear):
    return np.where(linear <= .0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - .055)


def raster_hits(projection, dims):
    """Yield batches of grid intersections and their source triangle coordinates."""
    span_min = np.maximum(0, np.ceil(projection[..., :2].min(axis=1))).astype(np.int32)
    span_max = np.minimum(np.array(dims) - 1,
                          np.floor(projection[..., :2].max(axis=1))).astype(np.int32)
    sizes = np.maximum(0, span_max - span_min + 1)
    projected_area = np.cumsum(sizes.prod(axis=1))
    start = 0
    while start < len(projection):
        area_before = projected_area[start - 1] if start else 0
        end = min(start + 2048, np.searchsorted(projected_area, area_before + 500_000, side="right"))
        end = max(start + 1, end)
        triangles = projection[start:end]
        lower = span_min[start:end]
        size = sizes[start:end]
        first = start
        start = end
        a = triangles[:, 1] - triangles[:, 0]
        b = triangles[:, 2] - triangles[:, 0]
        normal = np.cross(a, b)
        lengths = np.linalg.norm(normal, axis=1)
        candidates = np.where(np.abs(normal[:, 2]) > 1e-10, size.prod(axis=1), 0)
        offsets = np.cumsum(candidates) - candidates
        ids = np.repeat(np.arange(len(triangles)), candidates)
        if not len(ids):
            continue
        offset = np.arange(len(ids)) - offsets[ids]
        x = lower[ids, 0] + offset // size[ids, 1]
        y = lower[ids, 1] + offset % size[ids, 1]
        dx = x - triangles[ids, 0, 0]
        dy = y - triangles[ids, 0, 1]
        u = (dx * b[ids, 1] - dy * b[ids, 0]) / normal[ids, 2]
        v = (dy * a[ids, 0] - dx * a[ids, 1]) / normal[ids, 2]
        hit = (u >= 0) & (v >= 0) & (u + v <= 1)
        ids, x, y = ids[hit], x[hit], y[hit]
        u, v = u[hit], v[hit]
        z = triangles[ids, 0, 2] + u * a[ids, 2] + v * b[ids, 2]
        yield first + ids, x, y, z, u, v, normal[ids, 2] / lengths[ids]


def raster_axis(vertices, axis, distance, votes, valid, links):
    """Scan triangle crossings on one grid axis and accumulate sign votes."""
    i, j = [a for a in range(3) if a != axis]
    axes = (i, j, axis)
    distances = distance.transpose(axes)
    counts = np.zeros(distances.shape, dtype=np.int16)
    for _, x, y, z, _, _, normal in raster_hits(vertices[..., axes], distances.shape[:2]):
        below = np.floor(z).astype(np.int32)
        above = below + 1
        ratio = np.abs(normal)
        np.add.at(counts, (x, y, above), 1)
        np.minimum.at(distances, (x, y, below), (z - below) * ratio)
        np.minimum.at(distances, (x, y, above), (above - z) * ratio)
    links.transpose(axes)[::2, ::2, 1::2] = counts[:, :, 1:] == 0
    np.cumsum(counts, axis=2, dtype=np.int16, out=counts)
    weights = 1 + (counts[:, :, -1] % 2 == 0).astype(np.uint8)
    votes.transpose(axes)[:] += (counts & 1).astype(np.uint8) * weights[:, :, None]
    valid.transpose(axes)[:] += weights[:, :, None]


def fit_field(vertices, resolution, precision, seal, mirror=None, step=1):
    margin = np.array([2.00017, 2.00029, 2.00053])
    origin = vertices.min(axis=(0, 1)) - margin / resolution
    if mirror is not None:
        axis, centre = mirror
        extent = np.max(abs(vertices[..., axis] - centre)) * resolution + margin[axis]
        mirrored_cells = int(np.ceil(2 * extent / step)) * step
        origin[axis] = centre - mirrored_cells / (2 * resolution)
    grid_vertices = (vertices - origin) * resolution
    dims = np.ceil(grid_vertices.max(axis=(0, 1)) + margin + 1).astype(int)
    if mirror is not None:
        dims[axis] = mirrored_cells + 1
    dims = tuple(dims)
    if np.prod(dims) > 32_000_000:
        raise ValueError("the fitting grid exceeds 32 million nodes; lower the resolution")
    distance = np.ones(dims, dtype=np.float32)
    votes = np.zeros(dims, dtype=np.uint8)
    valid = np.zeros_like(votes)
    # Even locations are lattice nodes. Odd locations on one axis are the
    # links between nodes. Mesh crossings close those links to the flood fill.
    links = np.zeros(tuple(2 * n - 1 for n in dims), dtype=bool)
    links[::2, ::2, ::2] = True
    for axis in range(3):
        raster_axis(grid_vertices, axis, distance, votes, valid, links)
    if seal:
        # A subcell shell keeps thin or perforated source parts connected.
        links[::2, ::2, ::2] &= distance >= seal
    interior = ndimage.binary_fill_holes(~links)[::2, ::2, ::2] | (votes * 2 > valid)
    # Only the endpoints of sign-changing edges influence the reconstructed mesh.
    distance[~crossing_band(interior)] = 1
    field = np.maximum(1, np.rint(distance * precision)).astype(np.int8)
    field[interior] *= -1
    return origin, field


def crossing_band(inside):
    band = np.zeros_like(inside)
    for axis in range(3):
        signs = np.moveaxis(inside, axis, 0)
        edge = np.moveaxis(band, axis, 0)
        crossing = signs[:-1] != signs[1:]
        edge[:-1] |= crossing
        edge[1:] |= crossing
    return band


def net_vertices(field):
    """The same averaged edge crossings used by the browser's surface nets."""
    inside = field < 0
    first = inside[:-1, :-1, :-1]
    active = np.zeros_like(first)
    for x, y, z in BITS[1:]:
        active |= first != inside[x:x + first.shape[0], y:y + first.shape[1], z:z + first.shape[2]]
    cells = np.column_stack(np.where(active)).astype(np.int32)
    offsets = np.zeros_like(cells, dtype=np.float32)
    samples = [field[tuple((cells + bit).T)].astype(np.float32) for bit in BITS]
    crossings = np.zeros(len(cells), dtype=np.int8)
    for start, end in EDGES:
        a, b = samples[start], samples[end]
        cut = (a < 0) != (b < 0)
        t = a[cut] / (a[cut] - b[cut])
        offsets[cut] += BITS[start] + t[:, None] * (BITS[end] - BITS[start])
        crossings += cut
    if not len(cells):
        raise ValueError("no surface found; increase resolution or use a closed volume")
    return cells, cells + offsets / crossings[:, None]


def closest_barycentric(points, triangles):
    """Project onto the face or its closest edge and return barycentrics."""
    a, b, c = np.moveaxis(triangles, -2, 0)
    ab, ac, ap = b - a, c - a, points - a

    def dot(u, v):
        return np.einsum("...i,...i->...", u, v)

    aa, bb, cc = dot(ab, ab), dot(ab, ac), dot(ac, ac)
    pa, pb = dot(ap, ab), dot(ap, ac)
    det = aa * cc - bb * bb
    nondegenerate = det > 1e-25
    denom = np.where(nondegenerate, det, 1)
    u, v = (cc * pa - bb * pb) / denom, (aa * pb - bb * pa) / denom
    weights = np.stack((1 - u - v, u, v), axis=-1)
    error = dot(ap - ab * u[..., None] - ac * v[..., None],
                ap - ab * u[..., None] - ac * v[..., None])
    error = np.where(nondegenerate & (weights.min(axis=-1) >= 0), error, np.inf)
    for start, end in ((0, 1), (1, 2), (2, 0)):
        from_start = points - triangles[..., start, :]
        edge = triangles[..., end, :] - triangles[..., start, :]
        t = np.clip(dot(from_start, edge) / np.maximum(dot(edge, edge), 1e-25), 0, 1)
        delta = from_start - edge * t[..., None]
        err = dot(delta, delta)
        take = err < error
        error[take] = err[take]
        weights[take] = 0
        weights[..., start][take] = 1 - t[take]
        weights[..., end][take] = t[take]
    return weights, error


def surface_colours(scene, positions, resolution, seed):
    tri = scene.triangles
    areas = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=-1)
    rng = np.random.default_rng(seed)
    count = min(2_000_000, max(120_000, resolution * resolution * 9))
    cumulative = np.cumsum(areas)
    if cumulative[-1] <= 0:
        raise ValueError("the mesh contains no nondegenerate triangles")
    draws = (np.arange(count) + rng.random(count)) * cumulative[-1] / count
    selected = np.searchsorted(cumulative, draws, side="right")
    u = np.sqrt(rng.random(count))
    v = rng.random(count)
    weights = np.column_stack((1 - u, u * (1 - v), u * v))
    tree = cKDTree(np.einsum("ni,nij->nj", weights, tri[selected]))
    colours = np.empty((len(positions), 8), dtype=np.float32)
    for start in range(0, len(positions), 32768):
        points = positions[start:start + 32768]
        _, candidates = tree.query(points, k=5)
        triangle_ids = selected[candidates]
        bary, distance = closest_barycentric(points[:, None, :], tri[triangle_ids])
        row = np.arange(len(points))
        best = distance.argmin(axis=1)
        colours[start:start + len(points)] = scene.colours(triangle_ids[row, best], bary[row, best])
    return colours


def material_fit(scene, field, origin, resolution, step, palette_size, seed, mirror=None, frame=None,
                 shape_savings=0):
    cells, vertices = net_vertices(field)
    positions = vertices / resolution + origin
    if frame is not None:
        positions = positions @ frame.T
    colours = surface_colours(scene, positions, resolution, seed)
    dims = (np.array(field.shape) - 2) // step + 1
    keys = np.ravel_multi_index((cells // step).T, dims)
    keys, groups, counts = np.unique(keys, return_inverse=True, return_counts=True)
    anchors = np.column_stack([np.bincount(groups, weights=channel, minlength=len(counts)) / counts
                               for channel in colours.T])
    material, palette = material_palette(anchors, palette_size, seed)
    ordinary, predict = material_code(material, palette)
    decoded = palette[material] if palette is not None else material
    result = (ordinary, palette, predict, decoded, None)
    report = dict(ordinary_bytes=len(ordinary), regions=len(keys))
    if mirror is not None:
        base, mapping, first, corrected = material_pairs(keys, dims, mirror, anchors)
        fitted, palette = material_palette(np.concatenate((base, anchors[corrected])), palette_size, seed)
        base_codes = fitted[:len(base)]
        codes = base_codes[mapping]
        secondary = first[mapping] != np.arange(len(keys))
        changed = np.zeros(len(codes), dtype=bool)
        changed[corrected] = True
        prefix = (b"" if palette is None else palette.tobytes()) + base_codes.T.tobytes()
        sparse = np.packbits(changed[secondary]).tobytes() + fitted[len(base):].tobytes()
        packed = zlib.compress(prefix + sparse, 9)
        report.update(mirrored_bytes=len(packed), shared_regions=len(base), corrected_regions=len(corrected))
        if len(packed) + 22 < len(ordinary) + shape_savings // 2:
            codes[corrected] = fitted[len(base):]
            result = (packed, palette, False, palette[codes] if palette is not None else codes, mirror)
    return result, (cells, positions, groups), report


def material_palette(anchors, palette_size, seed):
    if not palette_size or len(anchors) <= palette_size:
        return np.rint(anchors * 255).astype(np.uint8), None
    weighted = (anchors * CHANNEL_WEIGHTS).astype(np.float32)
    rng = np.random.default_rng(seed)
    training = weighted[rng.choice(len(weighted), min(8000, len(weighted)), replace=False)]
    if len(np.unique(training, axis=0)) < palette_size:
        centres = np.unique(training, axis=0)
    else:
        # A palette centre can lose its samples during refinement. SciPy keeps its previous value.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r"One of the clusters is empty.*")
            centres, _ = kmeans2(training, palette_size, iter=10, minit="++", seed=rng)
    palette = np.rint(np.clip(centres / CHANNEL_WEIGHTS, 0, 1) * 255).astype(np.uint8)
    palette = np.unique(palette, axis=0)
    _, ids = cKDTree(palette / np.float32(255) * CHANNEL_WEIGHTS).query(weighted)
    return ids.astype(np.uint8), palette


def material_code(material, palette):
    pack = np.ascontiguousarray(material.T)
    if palette is not None:
        return zlib.compress(palette.tobytes() + pack.tobytes(), 9), False
    delta = np.diff(pack, axis=1, prepend=np.zeros_like(pack[:, :1]))
    return min((zlib.compress(pack.tobytes(), 9), False),
               (zlib.compress(delta.tobytes(), 9), True), key=lambda option: len(option[0]))


def field_code(field):
    """Keep the smallest lossless representation of the signed field crossings."""
    delta = np.diff(field, axis=2, prepend=np.zeros_like(field[:, :, :1]))
    inside = field < 0
    signs = sign_bytes(inside)
    magnitudes = np.abs(field[crossing_band(inside)]).tobytes()
    options = [(zlib.compress(field.tobytes(), 9), "raw"), (zlib.compress(delta.tobytes(), 9), "delta"),
               (zlib.compress(signs + magnitudes, 9), "band")]
    return min(options, key=lambda x: len(x[0]))


def front_hits(triangles, origin, resolution, size, winding):
    projected = triangles.copy()
    projected[..., :2] = (projected[..., :2] - origin) * resolution - .5
    width, height = size
    depth = np.full(height * width, -np.inf)
    ids = np.full(depth.shape, -1, dtype=np.int32)
    bary = np.zeros((len(depth), 3), dtype=np.float32)
    for tri, x, y, z, u, v, normal in raster_hits(projected, (width, height)):
        front = normal * (winding if np.isscalar(winding) else winding[tri]) >= 0
        key, z, tri, u, v = (values[front] for values in (y * width + x, z, tri, u, v))
        order = np.lexsort((z, key))
        if not len(order):
            continue
        best = order[np.r_[key[order][1:] != key[order][:-1], True]]
        best = best[z[best] > depth[key[best]]]
        pixel = key[best]
        depth[pixel] = z[best]
        ids[pixel] = tri[best]
        bary[pixel] = np.column_stack((1 - u[best] - v[best], u[best], v[best]))
    return depth, ids, bary


def net_faces(field, cells):
    ids = np.full(field.shape, -1, dtype=np.int32)
    ids[tuple(cells.T)] = np.arange(len(cells))
    inside = field[tuple(cells.T)] < 0
    faces = []
    shifts = np.eye(3, dtype=np.int32)
    for axis in range(3):
        edge = inside != (field[tuple((cells + shifts[axis]).T)] < 0)
        du, dv = shifts[(axis + 1) % 3], shifts[(axis + 2) % 3]
        edge &= (cells @ du > 0) & (cells @ dv > 0)
        nodes = cells[edge]
        a = ids[tuple((nodes - du).T)]
        b = ids[tuple((nodes - du - dv).T)]
        c = ids[tuple((nodes - dv).T)]
        good = (a >= 0) & (b >= 0) & (c >= 0)
        first, a, b, c = np.flatnonzero(edge)[good], a[good], b[good], c[good]
        a, c = np.where(inside[first], a, c), np.where(inside[first], c, a)
        faces.extend((np.column_stack((first, a, b)), np.column_stack((first, b, c))))
    return np.concatenate(faces)


def front_samples(scene, resolution, vertices, faces, material, smooth):
    """Measure front-facing material residuals against the reconstructed surface."""
    origin = scene.triangles[..., :2].min(axis=(0, 1)) - 2 / resolution
    extent = (scene.triangles[..., :2].max(axis=(0, 1)) - origin) * resolution + 2.5
    width, height = (np.ceil(extent / 8).astype(int) * 8).tolist()
    size = (width, height)
    winding = np.repeat([0 if mat.get("doubleSided") else np.sign(np.linalg.det(basis))
                         for (_, _, _, mat), basis in zip(scene.primitives, scene.bases)],
                        np.diff(scene.ends, prepend=0))
    depth, ids, bary = front_hits(scene.triangles, origin, resolution, size, winding)
    triangles = vertices[faces]
    fit_depth, fit_ids, fit_bary = front_hits(triangles, origin, resolution, size, 1)
    mask = (ids >= 0) & (fit_ids >= 0)
    mask[mask] = abs(depth[mask] - fit_depth[mask]) < .02
    if not mask.any():
        raise ValueError("no shared surface visible along +Z for the front detail field")
    normals = scene.normals(ids[mask], bary[mask])
    colours = scene.colours(ids[mask], bary[mask])
    fit_corners = faces[fit_ids[mask]]
    fit_material = np.einsum("ni,nij->nj", fit_bary[mask], material[fit_corners]) / 255
    vertex_normals = np.zeros_like(vertices)
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    for corner in faces.T:
        np.add.at(vertex_normals, corner, cross)
    vertex_normals /= np.maximum(np.linalg.norm(vertex_normals, axis=1, keepdims=True), 1e-8)
    if smooth:
        smoothed = vertex_normals.copy()
        for a, b in zip(faces.T, np.roll(faces, -1, axis=1).T):
            similarity = np.einsum("ni,ni->n", vertex_normals[a], vertex_normals[b])
            weight = np.maximum(0, similarity - .72)[:, None] * .9
            np.add.at(smoothed, a, weight * vertex_normals[b])
            np.add.at(smoothed, b, weight * vertex_normals[a])
        vertex_normals = smoothed / np.maximum(np.linalg.norm(smoothed, axis=1, keepdims=True), 1e-8)
    fit_normals = np.einsum("ni,nij->nj", fit_bary[mask], vertex_normals[fit_corners])
    fit_normals /= np.maximum(np.linalg.norm(fit_normals, axis=1, keepdims=True), 1e-8)
    samples = np.zeros((height, width, 10), dtype=np.float32)
    samples[mask.reshape(height, width)] = np.column_stack((colours - fit_material,
                                                            .5 * (normals[:, :2] - fit_normals[:, :2]))) * 127
    distance, nearest = ndimage.distance_transform_edt(~mask.reshape(height, width), return_indices=True)
    filled = samples[tuple(nearest)]
    # Extend near edges so filtering never pulls a background colour into the model.
    filled *= (distance <= 6)[..., None]
    depth = fit_depth.reshape(height, width)[tuple(nearest)]
    depth = np.where(distance <= 2, np.rint((depth + .5) * 250) + 1, 0).astype(np.uint8)
    return origin, np.ascontiguousarray(filled.transpose(2, 0, 1)), depth[1::2, 1::2]


def lift(samples, axis):
    """Split one axis into smooth values and CDF 5/3 prediction residuals."""
    axis_last = np.moveaxis(samples, axis, -1)
    even = axis_last[..., ::2].copy()
    odd = axis_last[..., 1::2] - .5 * (even + np.concatenate((even[..., 1:], even[..., -1:]), axis=-1))
    even += .25 * (odd + np.concatenate((odd[..., :1], odd[..., :-1]), axis=-1))
    half = even.shape[-1]
    axis_last[..., :half] = even
    axis_last[..., half:] = odd


def front_detail(scene, resolution, focus, budget, vertices, faces, material, chroma, smooth):
    origin, coeff, depth = front_samples(scene, resolution, vertices, faces, material, smooth)
    height, width = (2 * v for v in depth.shape)
    priority = np.empty_like(coeff)
    gains = np.array([1, 1, 1, 1, 1, 1, .6, .6, .8, .8], dtype=np.float32)[:, None, None]
    steps = np.array([1, 1, 1, 2, 2, 2, 2, 2, 2, 2], dtype=np.float32)[:, None, None]
    if chroma:
        # Encode shared brightness corrections once. The two colour differences
        # keep painted edges and highlights independent of the grey correction.
        red, green, blue = coeff[:3].copy()
        coeff[0] = .25 * red + .5 * green + .25 * blue
        coeff[1] = .5 * (red - green)
        coeff[2] = .5 * (blue - green)
        gains[:3, 0, 0] = [1.5, 1.1, 1.1]
    for level in range(3):
        h, w = height >> level, width >> level
        plane = coeff[:, :h, :w]
        importance = priority[:, :h, :w]
        lift(plane, 2)
        lift(plane, 1)
        y, x = np.indices((h, w))
        detail = (x >= w // 2) | (y >= h // 2)
        x = (2 * (x % (w // 2)) + (x >= w // 2)) / w
        y = (2 * (y % (h // 2)) + (y >= h // 2)) / h
        weight = np.full((h, w), (1.7 ** level), dtype=np.float32)
        for left, bottom, right, top in focus:
            weight[(left <= x) & (x <= right) & (bottom <= y) & (y <= top)] *= 2.5
        importance[:, detail] = (abs(plane) * gains * weight)[:, detail]
        plane[:, detail] = (plane / steps)[:, detail]
    priority[:, :height // 8, :width // 8] = np.inf
    rounded = np.rint(coeff).clip(-128, 127).astype(np.int8)
    depth_bytes = np.diff(depth, axis=1, prepend=np.zeros_like(depth[:, :1])).tobytes()

    def pack(threshold):
        return zlib.compress(depth_bytes + np.where(priority >= threshold, rounded, 0).tobytes(), 9)

    best = pack(0)
    if len(best) > budget:
        best = pack(np.inf)
        if len(best) > budget:
            raise ValueError("front detail budget is too small; lower the detail or geometry resolution")
        low, high = 0, float(priority[np.isfinite(priority)].max())
        for _ in range(12):
            middle = (low + high) / 2
            data = pack(middle)
            if len(data) <= budget:
                high, best = middle, data
            else:
                low = middle
    spec = dict(origin=origin.round(10).tolist(), resolution=resolution, size=[width, height],
                data=base64.b85encode(best).decode("ascii"))
    if chroma:
        spec["chroma"] = True
    return spec, len(best)


def convert(args):
    scene = Scene(args.input)
    resolution, step = args.resolution, args.material_step
    symmetry = None if args.no_symmetry else detect(scene, closest_barycentric, args.seed)
    stats = None if symmetry is None else symmetry[3]
    for candidate in (symmetry, None) if symmetry is not None else (None,):
        axis, centre, frame = (None, 0, None) if candidate is None else candidate[:3]
        mirror = None if axis is None else (axis, centre)
        triangles = scene.triangles if frame is None else scene.triangles @ frame
        origin, field = fit_field(triangles, resolution, args.precision, args.seal, mirror, step)
        geo_bytes, shape_encoding = field_code(field)
        shape_report = dict(ordinary_bytes=len(geo_bytes))
        shape_mirror = None
        if mirror is not None:
            shared, updated, report = shape_code(field, axis, crossing_band, args.mirror_tolerance)
            shape_report.update(report, mirrored_bytes=len(shared))
            if len(shared) + 45 < len(geo_bytes):
                geo_bytes, field, shape_mirror = shared, updated, axis
                shape_encoding = "mirror"
        materials, (cells, positions, groups), material_report = material_fit(
            scene, field, origin, resolution, step, args.palette, args.seed, axis, frame,
            shape_report["ordinary_bytes"] - len(geo_bytes))
        mat_bytes, palette, material_prediction, colours, material_mirror = materials
        if mirror is None or shape_mirror is not None or material_mirror is not None:
            break
    palette_size = 0 if palette is None else len(palette)
    encode = lambda data: base64.b85encode(data).decode("ascii")
    fit = dict(size=field.shape, origin=origin.round(10).tolist(), resolution=resolution,
               predicted=shape_encoding == "delta", shapeBand=shape_encoding == "band",
               materialStep=step, paletteSize=palette_size,
               materialPrediction=material_prediction,
               shape=encode(geo_bytes), material=encode(mat_bytes))
    if shape_mirror is not None:
        fit["shapeMirror"] = shape_mirror
        if args.mirror_tolerance:
            fit["distanceStep"] = 2 * args.mirror_tolerance + 1
        if shape_report["repeated_blocks"]:
            fit["repeatShape"] = True
    if material_mirror is not None:
        fit["materialMirror"] = material_mirror
    if frame is not None:
        fit["frame"] = frame.round(9).ravel().tolist()
    html = (HERE / "viewer.html").read_text(encoding="utf-8")

    def program():
        return html.replace("/* FIT */ null", json.dumps(fit, separators=(",", ":")))

    detail_bytes = 0
    if args.detail_budget:
        fit["detail"] = dict(origin=[0., 0.], resolution=args.detail_resolution, size=[999, 999], data="")
        if args.detail_chroma:
            fit["detail"]["chroma"] = True
        # Allow room for the actual origin's decimal precision and base85 expansion.
        budget = (args.detail_budget - len(program().encode("utf-8")) - 32) * 4 // 5
        fit["detail"], detail_bytes = front_detail(scene, args.detail_resolution, args.detail_focus, budget,
                                                  positions, net_faces(field, cells),
                                                  colours[groups], args.detail_chroma, shape_mirror is not None)
    content = program()
    if args.detail_budget and len(content.encode("utf-8")) > args.detail_budget:
        raise ValueError("fitted program exceeds its byte budget")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as out:
        out.write(content)
    print(json.dumps({"bytes": args.output.stat().st_size, "shape_bytes": len(geo_bytes),
                      "material_bytes": len(mat_bytes), "detail_bytes": detail_bytes, "palette_entries": palette_size,
                      "grid": field.shape, "shape": shape_report, "material": material_report,
                      "symmetry": stats}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="GLB with embedded textures")
    parser.add_argument("output", type=Path, help="single self-contained HTML program")
    parser.add_argument("--resolution", type=int, default=128, help="grid cells across the longest dimension")
    parser.add_argument("--material-step", type=int, default=1, help="shape cells across one material region")
    parser.add_argument("--precision", type=int, default=31, help="distance levels per cell, 2–63")
    parser.add_argument("--palette", type=int, default=96, help="material palette size, 1–256, or 0 for direct fits")
    parser.add_argument("--seal", type=float, default=.25, help="shell repair distance in cells, 0–0.5")
    parser.add_argument("--seed", type=int, default=0, help="deterministic fitting seed")
    parser.add_argument("--no-symmetry", action="store_true", help="use independent geometry and material fits")
    parser.add_argument("--mirror-tolerance", type=int, default=0,
                        help="maximum rounding error for mirrored crossing distances, in quantization steps")
    parser.add_argument("--detail-budget", type=int, default=0, help="fit +Z detail within this total HTML byte limit")
    parser.add_argument("--detail-chroma", action="store_true", help="fit brightness and colour differences separately")
    parser.add_argument("--detail-resolution", type=int, default=256, help="detail samples per normalized model unit")
    parser.add_argument("--detail-focus", type=float, nargs=4, action="append", default=[],
                        metavar=("LEFT", "BOTTOM", "RIGHT", "TOP"), help="prioritize a rectangle in the +Z field (0–1)")
    args = parser.parse_args()
    if not 8 <= args.resolution <= 640 or not 1 <= args.material_step <= 32:
        parser.error("resolution must be 8–640 and material step must be 1–32")
    if not 2 <= args.precision <= 63 or not 0 <= args.palette <= 256 or args.seed < 0 or not 0 <= args.seal <= .5:
        parser.error("precision must be 2–63, palette 0–256, seal 0–0.5, and seed nonnegative")
    if args.detail_budget < 0 or not 32 <= args.detail_resolution <= 640:
        parser.error("detail budget must be nonnegative and detail resolution must be 32–640")
    if args.detail_chroma and not args.detail_budget:
        parser.error("--detail-chroma needs --detail-budget")
    if not 0 <= args.mirror_tolerance <= 4:
        parser.error("mirror tolerance must be 0–4")
    if any(not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1) for x0, y0, x1, y1 in args.detail_focus):
        parser.error("detail rectangles must be ordered within 0–1")
    if args.input.resolve() == args.output.resolve() or args.output.resolve() == HERE / "viewer.html":
        parser.error("choose an output path distinct from the input and viewer template")
    try:
        convert(args)
    except (ValueError, KeyError, OSError, NotImplementedError) as error:
        parser.exit(1, f"conversion failed: {error}\n")


if __name__ == "__main__":
    main()
