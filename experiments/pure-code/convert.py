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


def to_linear(srgb):
    return np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)


def to_srgb(linear):
    return np.where(linear <= .0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - .055)


def raster_axis(vertices, axis, distance, votes, valid, links):
    """Scan triangle crossings on one grid axis and accumulate sign votes."""
    i, j = [a for a in range(3) if a != axis]
    axes = (i, j, axis)
    projection = vertices[..., axes]
    distances = distance.transpose(axes)
    counts = np.zeros(distances.shape, dtype=np.int16)
    span_min = np.maximum(0, np.ceil(projection[..., :2].min(axis=1))).astype(np.int32)
    span_max = np.minimum(np.array(distances.shape[:2]) - 1,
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
        z = triangles[ids, 0, 2] + u[hit] * a[ids, 2] + v[hit] * b[ids, 2]
        below = np.floor(z).astype(np.int32)
        above = below + 1
        ratio = np.abs(normal[ids, 2]) / lengths[ids]
        np.add.at(counts, (x, y, above), 1)
        np.minimum.at(distances, (x, y, below), (z - below) * ratio)
        np.minimum.at(distances, (x, y, above), (above - z) * ratio)
    links.transpose(axes)[::2, ::2, 1::2] = counts[:, :, 1:] == 0
    np.cumsum(counts, axis=2, dtype=np.int16, out=counts)
    weights = 1 + (counts[:, :, -1] % 2 == 0).astype(np.uint8)
    votes.transpose(axes)[:] += (counts & 1).astype(np.uint8) * weights[:, :, None]
    valid.transpose(axes)[:] += weights[:, :, None]


def fit_field(vertices, resolution, precision, seal):
    margin = np.array([2.00017, 2.00029, 2.00053])
    origin = vertices.min(axis=(0, 1)) - margin / resolution
    grid_vertices = (vertices - origin) * resolution
    dims = tuple(int(v) for v in np.ceil(grid_vertices.max(axis=(0, 1)) + margin + 1))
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
    band = np.zeros_like(interior)
    for axis in range(3):
        a = tuple(slice(None, -1) if i == axis else slice(None) for i in range(3))
        b = tuple(slice(1, None) if i == axis else slice(None) for i in range(3))
        crossing = interior[a] != interior[b]
        band[a] |= crossing
        band[b] |= crossing
    distance[~band] = 1
    field = np.maximum(1, np.rint(distance * precision)).astype(np.int8)
    field[interior] *= -1
    return origin, field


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


def material_fit(scene, field, origin, resolution, step, palette_size, seed):
    cells, vertices = net_vertices(field)
    colours = surface_colours(scene, vertices / resolution + origin, resolution, seed)
    dims = (np.array(field.shape) - 2) // step + 1
    keys = np.ravel_multi_index((cells // step).T, dims)
    _, groups, counts = np.unique(keys, return_inverse=True, return_counts=True)
    anchors = np.column_stack([np.bincount(groups, weights=channel, minlength=len(counts)) / counts
                               for channel in colours.T])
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


def field_code(field):
    """Encode the coefficients of the trilinear field with an optional predictor."""
    delta = np.diff(field, axis=2, prepend=np.zeros_like(field[:, :, :1]))
    options = [(zlib.compress(field.tobytes(), 9), False), (zlib.compress(delta.tobytes(), 9), True)]
    return min(options, key=lambda x: len(x[0]))


def convert(args):
    scene = Scene(args.input)
    resolution, step = args.resolution, args.material_step
    origin, field = fit_field(scene.triangles, resolution, args.precision, args.seal)
    geo_bytes, predicted = field_code(field)
    material, palette = material_fit(scene, field, origin, resolution, step, args.palette, args.seed)
    palette_size = 0 if palette is None else len(palette)
    # Channel-major packing keeps the direct-colour fit's smooth channels together.
    pack = np.ascontiguousarray(material.T)
    if palette_size:
        mat_bytes = zlib.compress(palette.tobytes() + pack.tobytes(), 9)
        material_prediction = False
    else:
        # Adjacent regions are often similar. Keep the predictor only when it reduces size.
        delta = np.diff(pack, axis=1, prepend=np.zeros_like(pack[:, :1]))
        mat_bytes, material_prediction = min(
            (zlib.compress(pack.tobytes(), 9), False),
            (zlib.compress(delta.tobytes(), 9), True),
            key=lambda option: len(option[0]),
        )
    encode = lambda data: base64.b85encode(data).decode("ascii")
    fit = dict(size=field.shape, origin=origin.round(10).tolist(), resolution=resolution,
               predicted=predicted, materialStep=step, paletteSize=palette_size,
               materialPrediction=material_prediction,
               shape=encode(geo_bytes), material=encode(mat_bytes))
    html = (HERE / "viewer.html").read_text(encoding="utf-8")
    content = html.replace("/* FIT */ null", json.dumps(fit, separators=(",", ":")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as out:
        out.write(content)
    print(json.dumps({"bytes": args.output.stat().st_size, "shape_bytes": len(geo_bytes),
                      "material_bytes": len(mat_bytes), "palette_entries": palette_size,
                      "grid": field.shape, "material_regions": len(material)}))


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
    args = parser.parse_args()
    if not 8 <= args.resolution <= 640 or not 1 <= args.material_step <= 32:
        parser.error("resolution must be 8–640 and material step must be 1–32")
    if not 2 <= args.precision <= 63 or not 0 <= args.palette <= 256 or args.seed < 0 or not 0 <= args.seal <= .5:
        parser.error("precision must be 2–63, palette 0–256, seal 0–0.5, and seed nonnegative")
    if args.input.resolve() == args.output.resolve() or args.output.resolve() == HERE / "viewer.html":
        parser.error("choose an output path distinct from the input and viewer template")
    try:
        convert(args)
    except (ValueError, KeyError, OSError, NotImplementedError) as error:
        parser.exit(1, f"conversion failed: {error}\n")


if __name__ == "__main__":
    main()
