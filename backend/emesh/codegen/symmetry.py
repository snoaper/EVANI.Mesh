"""Discover reflection planes and encode shared shape and material coefficients."""

import zlib

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from .colour import delta_e, lab


def detect(scene, closest_barycentric, seed):
    """Match reflected surface samples against the source, independent of vertex layout."""
    triangles = scene.triangles
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    area = np.cumsum(np.linalg.norm(cross, axis=1))
    if area[-1] <= 0:
        return None
    rng = np.random.default_rng(seed)
    count = 48_000
    ids = np.searchsorted(area, (np.arange(count) + rng.random(count)) * area[-1] / count)
    u, v = rng.random((2, count))
    u = np.sqrt(u)
    bary = np.column_stack((1 - u, u * (1 - v), u * v))
    points = np.einsum("ni,nij->nj", bary, triangles[ids])
    tree = cKDTree(points)
    _, axes = np.linalg.eigh(np.cov(points.T))
    normals = list(np.eye(3))
    normals.extend(n for n in axes.T if np.max(abs(n)) < .9999)
    probe = points[::12]
    best = None
    for normal in normals:
        projected = points @ normal
        centres = [np.mean(np.quantile(projected, q)) for q in ([0, 1], [.02, .98], [.1, .9])]
        for centre in np.unique(np.round(centres, 4)):
            offsets = probe @ normal - centre
            reflected = probe - 2 * offsets[:, None] * normal
            distance, _ = tree.query(reflected)
            error = np.mean(np.minimum(distance, .025))
            if best is None or error < best[0]:
                best = (error, normal, centre)
    error, normal, centre = best
    if error > .018:
        return None

    def correspond(samples, normal, plane):
        signed = samples @ normal - plane
        reflected = samples - 2 * signed[:, None] * normal
        _, candidates = tree.query(reflected, k=5)
        candidate_ids = ids[candidates]
        weights, errors = closest_barycentric(reflected[:, None, :], triangles[candidate_ids])
        row, col = np.arange(len(samples)), errors.argmin(axis=1)
        matched_ids = candidate_ids[row, col]
        matched_weights = weights[row, col]
        matched = np.einsum("ni,nij->nj", matched_weights, triangles[matched_ids])
        return matched_ids, matched_weights, matched, np.sqrt(errors[row, col])

    # Refine the orientation and offset against nearest triangle planes. Trimming
    # prevents unmatched protrusions from pulling the plane away from the core.
    for _ in range(15):
        matched_ids, _, matched, distance = correspond(probe, normal, centre)
        unit = cross[matched_ids] / np.maximum(1e-12, np.linalg.norm(cross[matched_ids], axis=1)[:, None])
        tangent = np.cross(normal, np.eye(3)[np.argmin(abs(normal))])
        tangent /= np.linalg.norm(tangent)
        basis = np.column_stack((tangent, np.cross(normal, tangent)))
        offset = probe @ normal - centre
        residual = np.einsum("ni,ni->n", probe - 2 * offset[:, None] * normal - matched, unit)
        alignment = unit @ normal
        jacobian = np.column_stack((-2 * ((probe @ basis) * alignment[:, None] +
                                         offset[:, None] * (unit @ basis)), 2 * alignment))
        use = distance < min(.019, np.quantile(distance, .82))
        change, _, rank, _ = np.linalg.lstsq(jacobian[use], -residual[use], rcond=None)
        if rank < 3 or np.linalg.norm(change) < .00003:
            break
        normal = normal + basis @ np.clip(change[:2], -.04, .04)
        normal /= np.linalg.norm(normal)
        centre += np.clip(change[2], -.008, .008)
    axis = int(np.argmax(abs(normal)))
    if normal[axis] < 0:
        normal, centre = -normal, -centre
    if abs(normal[axis]) > .999995:
        normal = np.eye(3)[axis]
    samples = points[::4]
    matched_ids, matched_weights, _, distance = correspond(samples, normal, centre)
    match = distance < .009
    if match.mean() < .72 or min(np.mean(samples @ normal > centre), np.mean(samples @ normal < centre)) < .25:
        return None
    colours = scene.colours(ids[::4][match], bary[::4][match])
    mirrored = scene.colours(matched_ids[match], matched_weights[match])
    difference = np.full(len(samples), np.nan)
    difference[match] = colour_difference(colours[:, :3], mirrored[:, :3])

    frame = None
    if not np.array_equal(normal, np.eye(3)[axis]):
        turn = np.cross(np.eye(3)[axis], normal)
        frame = Rotation.from_rotvec(turn / np.linalg.norm(turn) * np.arccos(normal[axis])).as_matrix()

    # Report generic height/width/depth regions without looking for named robot parts.
    vertical = 1 if abs(normal[1]) < .7 else 2
    height = (samples[:, vertical] - samples[:, vertical].min()) / max(np.ptp(samples[:, vertical]), 1e-9)
    offset = abs(samples @ normal - centre)
    outer = offset > .55 * np.quantile(offset, .99)
    front = samples[:, 2] > np.median(samples[:, 2])
    regions = {}
    for label, region in [("all", np.ones(len(samples), dtype=bool))] + [
        (f"{level}/{side}/{surface}", (low <= height) & (height <= high) & side_mask & surface_mask)
        for level, low, high in (("lower", 0, .30), ("middle", .30, .65), ("upper", .65, .90), ("top", .90, 1))
        for side, side_mask in (("centre", ~outer), ("outer", outer))
        for surface, surface_mask in (("front", front), ("back", ~front))
    ]:
        valid = region & match
        if region.any():
            regions[label] = dict(samples=int(region.sum()), shape_match=round(float(match[region].mean()), 4),
                                  shape_p95=round(float(np.quantile(distance[region], .95)), 5),
                                  colour_match=round(float(np.mean(difference[valid] < 2)), 4) if valid.any() else None,
                                  colour_mean=round(float(np.mean(difference[valid])), 3) if valid.any() else None)
    return axis, float(centre), frame, dict(normal=normal.round(8).tolist(), offset=float(centre), regions=regions)


def colour_difference(a, b):
    return delta_e(lab(255 * a), lab(255 * b))


def sign_bytes(signs):
    return np.packbits(signs, axis=2).transpose(2, 0, 1).tobytes()


REPEAT_BLOCK = 24
REPEAT_RADIUS = 12


def repeat_offsets(reference, target):
    """Find locally translated copies of a reflected patch, using grid coordinates."""
    radius = REPEAT_RADIUS
    block_size = REPEAT_BLOCK
    padded = np.pad(reference, radius, constant_values=1)
    lengths = target.shape
    shifts = np.zeros(tuple((n + block_size - 1) // block_size for n in lengths) + (4,), np.int8)
    candidates = (0, -12, -8, -6, -4, -2, -1, 1, 2, 4, 6, 8, 12)
    for block in np.ndindex(shifts.shape[:-1]):
        start = np.array(block) * block_size
        end = np.minimum(start + block_size, lengths)
        region = tuple(slice(a, b) for a, b in zip(start, end))
        actual = target[region]
        sign = actual < 0
        default = reference[region]
        mismatches = np.count_nonzero((default < 0) != sign)
        if mismatches < 28:
            continue
        best_error = mismatches
        best_shift = np.zeros(3, dtype=int)
        for dimensions in ((0, 1, 2), (2, 1, 0)):
            for dim in dimensions:
                delta = best_shift.copy()
                for candidate in candidates:
                    delta[dim] = candidate
                    moved = tuple(slice(a + d + radius, b + d + radius) for a, b, d in zip(start, end, delta))
                    error = np.count_nonzero((padded[moved] < 0) != sign)
                    if error < best_error:
                        best_error, best_shift = error, delta.copy()
            if best_error >= .9 * mismatches:
                break
        # Also try a same-oriented placement of the patch. A repeated part
        # can retain its orientation even where the surrounding body mirrors.
        moved = tuple(slice(a + d + radius, b + d + radius)
                      for a, b, d in zip(start, end, best_shift))
        copied = np.count_nonzero((padded[moved][::-1] < 0) != sign)
        if copied < min(.8 * mismatches, .9 * best_error):
            shifts[block] = (*best_shift, 1)
        elif best_error < .8 * mismatches:
            shifts[block] = (*best_shift, 0)
    return shifts, padded


def shape_code(field, axis, crossing_band, tolerance=0):
    """Store one half; recover the other with sign flips and crossing-distance deltas."""
    grid = np.ascontiguousarray(np.moveaxis(field, axis, 0))
    half = (len(grid) + 1) // 2
    base, target = grid[:half], grid[half:]
    reference = base[:len(target)][::-1]
    inside = grid < 0
    band = crossing_band(inside)
    # Non-crossing distances are never read by the surface builder.
    magnitudes = np.where(band, abs(grid), 1).astype(np.int8)
    ref_magnitudes = magnitudes[:len(target)][::-1]
    base_signs = sign_bytes(inside[:half])
    base_magnitudes = magnitudes[:half][band[:half]].tobytes()

    def pack(ref, mag, shifts=b""):
        sign_changes = inside[half:] ^ (ref < 0)
        predicted = mag[band[half:]]
        delta = magnitudes[half:][band[half:]] - predicted
        if tolerance:
            step = 2 * tolerance + 1
            delta = np.rint(delta / step).astype(np.int8)
        packed = zlib.compress(shifts + base_signs + sign_bytes(sign_changes) + base_magnitudes + delta.tobytes(), 9)
        return packed, int(sign_changes.sum()), int(np.count_nonzero(delta)), delta

    plain = pack(reference, ref_magnitudes)
    result, repeat_count, copies, selected_mag = plain, 0, 0, ref_magnitudes
    shifts, padded = repeat_offsets(reference, target)
    moved_blocks = np.argwhere(np.any(shifts, axis=-1))
    if len(moved_blocks):
        repeated, repeated_mag = reference.copy(), ref_magnitudes.copy()
        padded_mag = np.pad(ref_magnitudes, REPEAT_RADIUS, constant_values=1)
        for block in moved_blocks:
            start = block * REPEAT_BLOCK
            end = np.minimum(start + REPEAT_BLOCK, target.shape)
            patch = tuple(slice(a, b) for a, b in zip(start, end))
            dx, dy, dz, copy = shifts[tuple(block)]
            moved = tuple(slice(a + d + REPEAT_RADIUS, b + d + REPEAT_RADIUS)
                          for a, b, d in zip(start, end, (dx, dy, dz)))
            order = slice(None, None, -1 if copy else 1)
            repeated[patch], repeated_mag[patch] = padded[moved][order], padded_mag[moved][order]
        shifted = pack(repeated, repeated_mag, shifts.tobytes())
        if len(shifted[0]) + 13 < len(plain[0]):
            result, repeat_count, selected_mag = shifted, len(moved_blocks), repeated_mag
            copies = np.count_nonzero(shifts[..., 3])
    code, sign_count, distance_count, delta = result
    updated = field
    if tolerance:
        updated_grid = grid.copy()
        corrected = np.maximum(1, selected_mag[band[half:]] + delta * (2 * tolerance + 1))
        updated_grid[half:][band[half:]] = corrected * np.where(inside[half:][band[half:]], -1, 1)
        updated = np.moveaxis(updated_grid, 0, axis)
    return code, updated, dict(sign_changes=sign_count, distance_changes=distance_count,
                               repeated_blocks=repeat_count, same_orientation_blocks=int(copies),
                               repeat_bytes_saved=len(plain[0]) - len(code))


def proximity_offsets():
    offsets = [(x*x + y*y + z*z, x, y, z) for x in range(-2, 3) for y in range(-2, 3)
               for z in range(-2, 3) if x*x + y*y + z*z <= 6]
    return np.array([offset[1:] for offset in sorted(offsets)])


def material_pairs(keys, dims, axis, anchors):
    stride = np.array([dims[1] * dims[2], dims[2], 1])
    coordinates = keys[:, None] // stride % dims
    coordinate = coordinates[:, axis]
    right = (2 * coordinate > dims[axis] - 1)
    reflected = coordinates[right].copy()
    reflected[:, axis] = dims[axis] - 1 - reflected[:, axis]
    canonical = keys.copy()
    indices = np.flatnonzero(right)
    left = keys[~right]
    for offset in proximity_offsets() if len(left) else ():
        if not len(indices):
            break
        nearby = reflected + offset
        candidate = nearby @ stride
        location = np.minimum(np.searchsorted(left, candidate), len(left) - 1)
        match = ((candidate == left[location]) & (nearby[:, axis] * 2 <= dims[axis] - 1)
                 & np.all((0 <= nearby) & (nearby < dims), axis=1))
        canonical[indices[match]] = candidate[match]
        indices, reflected = indices[~match], reflected[~match]
    shared, mapping = np.unique(canonical, return_inverse=True)
    first = np.full(len(shared), len(keys))
    np.minimum.at(first, mapping, np.arange(len(keys)))
    bases = np.searchsorted(keys, shared)
    first = np.where(keys[bases] == shared, bases, first)
    a, b = anchors[first][mapping], anchors
    same = ((colour_difference(a[:, :3], b[:, :3]) <= 2)
            & (colour_difference(a[:, 3:6], b[:, 3:6]) <= 2)
            & np.all(abs(a[:, 6:] - b[:, 6:]) <= .025, axis=1))
    counts = np.bincount(mapping[same], minlength=len(shared))
    base = np.column_stack([np.bincount(mapping[same], weights=channel[same], minlength=len(shared))
                            / counts for channel in b.T])
    return base, mapping, first, np.flatnonzero(~same)
