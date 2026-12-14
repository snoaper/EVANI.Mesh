"""The seeded variation: what the program carries for it, and the same maths as the browser's.

The program gets one more stream: the part table (16-bit numbers), the colour roles and the label grid.
`moved()` and `chance()` repeat runtime.js in numpy, so tests and the part comparison can measure a seed's
effect without a browser. Keep the two in step.
"""
from __future__ import annotations

import zlib

import numpy as np
from scipy.cluster.vq import kmeans2

from .colour import lab

WORDS = 13           # 16-bit numbers per part in the stream
RANGE = 1.25         # a part's scale stays within 1/RANGE .. RANGE (0.8 to 1.25)
COLOUR = 8.0         # the most a colour may move, as a CIELAB distance
BLUR = 4             # smoothing passes over the move field (measured: 4 keeps seams calm, see RESULTS.md)
STRETCH = 1.5        # the most a short step on the surface may stretch (99th percentile over the test seeds)
FOLDS = .002         # the largest share of short steps that may fold or be crushed
TEST_SEEDS = (7, 42, 1234)


def colour_roles(colours: np.ndarray, seed: int = 0, most: int = 8, least: int = 4) -> np.ndarray:
    """The model's 4 to 8 main colours in CIELAB (L 0-100, a and b signed): its colour roles."""
    base = lab(np.asarray(colours)[:, :3])
    rng = np.random.default_rng(seed)
    sample = base[rng.choice(len(base), min(20000, len(base)), replace=False)]
    if len(np.unique(sample.round(), axis=0)) <= least:
        centres = np.unique(sample.round(), axis=0)
    else:
        centres, labels = kmeans2(sample, most, iter=20, minit="++", seed=rng)
        counts = np.bincount(labels, minlength=len(centres))
        centres, counts = centres[counts > 0], counts[counts > 0].astype(float)
        # Roles closer than a clear step apart are one role.
        while len(centres) > least:
            gap = np.linalg.norm(centres[:, None] - centres[None], axis=2) + np.eye(len(centres)) * 1e9
            a, b = np.unravel_index(np.argmin(gap), gap.shape)
            if gap[a, b] > 14:
                break
            centres[a] = (centres[a] * counts[a] + centres[b] * counts[b]) / (counts[a] + counts[b])
            counts[a] += counts[b]
            centres, counts = np.delete(centres, b, axis=0), np.delete(counts, b)
    return np.column_stack((np.clip(centres[:, 0], 0, 100), np.clip(centres[:, 1:], -127, 127))).round()


def pack(parts, fit, colour: float = COLOUR, scale: float = RANGE) -> tuple[dict, bytes]:
    """The variation's settings for the program and its stream."""
    table = parts.table
    if len(table) > 255:
        raise ValueError("too many parts")
    gain, stretch, folds = calm(parts, scale)
    parts.report.update(gain=round(gain, 3), stretch_p99=round(stretch, 3), fold_share=round(folds, 5))
    words = np.zeros((len(table), WORDS), np.int16)
    for i, part in enumerate(table):
        unit = lambda v: np.rint(np.clip(v, -1, 1) * 32767)
        words[i, 0], words[i, 1] = part["parent"], part["twin"]
        words[i, 2:5] = np.rint(np.clip(part["attach"], -1.99, 1.99) * 16384)
        words[i, 5:8], words[i, 8:11] = unit(part["x"]), unit(part["y"])
        packed = int(round(part["length"] * 255)) | int(round(part["girth"] * 255)) << 8
        words[i, 11] = packed - 65536 if packed > 32767 else packed
        words[i, 12] = unit(part["slide"] * gain)
    roles = colour_roles(fit.colours, 0) if colour else np.zeros((0, 3))
    role_bytes = np.column_stack((roles[:, 0].astype(np.uint8), roles[:, 1:].astype(np.int8).view(np.uint8))) \
        if len(roles) else np.zeros((0, 3), np.uint8)
    stream = words.astype("<i2").tobytes() + role_bytes.astype(np.uint8).tobytes() + parts.labels.tobytes()
    spec = dict(parts=len(table), roles=len(roles), size=list(parts.size), origin=np.round(parts.origin, 6).tolist(),
                resolution=parts.resolution, range=round(float(scale ** gain), 4), colour=colour, blur=BLUR)
    if parts.mirror is not None:
        spec["mirror"] = int(parts.mirror)
    if parts.flip is not None:
        spec["flip"] = int(parts.flip)
    return spec, zlib.compress(stream, 9)


# ---------------------------------------------------------------- the browser's maths, again
M = 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    return (a * b) & M


def chance(seed: int, part: int, channel: int) -> float:
    """runtime.js chance(): a number from -1 to 1 for (seed, part, channel)."""
    h = _imul((seed ^ 0x9E3779B9) & M, 0x85EBCA6B) ^ _imul(part + 1, 0xC2B2AE35) ^ _imul(channel + 1, 0x27D4EB2F)
    h = _imul(h ^ (h >> 15), 0x2C1B3C6D)
    h = _imul(h ^ (h >> 12), 0x297A2D39)
    h ^= h >> 15
    return h / 2147483648 - 1


def part_moves(parts, seed: int, scale: float = RANGE, gain: float = 1.0):
    """Per part: the 3x3 scale and where its attach point lands, for this seed.

    `gain` turns the whole variation down (calm()): the scale range becomes scale ** gain, slides gain times as far.
    """
    table = parts.table
    spread = np.log(scale) * gain
    clamp = lambda v: max(-1.0, min(1.0, v))
    long, thick = chance(seed, 999, 0), chance(seed, 999, 1)
    scales, slides = [], []
    for i, part in enumerate(table):
        pid = min(i, part["twin"])
        mirrored = i != pid
        girth, skew = .45 * thick + .8 * chance(seed, pid, 1), .25 * chance(seed, pid, 2)
        s = [spread * part["length"] * clamp(.45 * long + .8 * chance(seed, pid, 0)),
             spread * part["girth"] * clamp(girth + skew), spread * part["girth"] * clamp(girth - skew)]
        slide = [part["slide"] * gain * chance(seed, pid, 3 + k) for k in range(3)]
        if parts.flip is not None:
            slide[parts.flip] = 0 if part["twin"] == i else -slide[parts.flip] if mirrored else slide[parts.flip]
        x, y = np.asarray(part["x"], float), np.asarray(part["y"], float)
        axes = (x, y, np.cross(x, y))
        scales.append(sum(np.exp(s[k]) * np.outer(axes[k], axes[k]) for k in range(3)))
        slides.append(np.array(slide))
    landed = [None] * len(table)

    def settle(i):
        if landed[i] is not None:
            return
        part = table[i]
        landed[i] = np.asarray(part["attach"], float).copy()
        parent = part["parent"]
        if parent >= 0:
            settle(parent)
            up = table[parent]
            landed[i] = landed[parent] + scales[parent] @ (np.asarray(part["attach"]) - np.asarray(up["attach"])) + slides[i]
    for i in range(len(table)):
        settle(i)
    return scales, landed


def moved(parts, seed: int, points: np.ndarray, blur: int = BLUR, scale: float = RANGE, gain: float = 1.0) -> np.ndarray:
    """Where the points (in the fit's frame) go for this seed."""
    if not seed:
        return np.asarray(points, np.float32).copy()
    scales, landed = part_moves(parts, seed, scale, gain)
    size = np.array(parts.size)
    grid = np.stack(np.meshgrid(*(np.arange(n) for n in size), indexing="ij"), axis=-1).reshape(-1, 3)
    labels = parts.at(grid)
    where = grid / parts.resolution + parts.origin
    attach = np.array([p["attach"] for p in parts.table], float)
    S, A = np.array(scales), np.array(landed)
    target = A[labels] + np.einsum("nij,nj->ni", S[labels], where - attach[labels])
    field = (target - where).reshape(*size, 3).astype(np.float32)
    for _ in range(blur):
        for axis in range(3):
            lo = np.concatenate((np.take(field, [0], axis), np.take(field, range(size[axis] - 1), axis)), axis)
            hi = np.concatenate((np.take(field, range(1, size[axis]), axis), np.take(field, [size[axis] - 1], axis)), axis)
            field = .25 * lo + .5 * field + .25 * hi
    g = np.clip((np.asarray(points, float) - parts.origin) * parts.resolution, 0, size - 1.001)
    base = np.floor(g).astype(int)
    f = g - base
    out = np.zeros((len(g), 3))
    for corner in range(8):
        offset = np.array([corner >> 2, corner >> 1 & 1, corner & 1])
        weight = np.prod(np.where(offset, f, 1 - f), axis=1)
        out += weight[:, None] * field[tuple((base + offset).T)]
    return (np.asarray(points, float) + out).astype(np.float32)


# ---------------------------------------------------------------- how hard a seed pulls on the surface
def surface_steps(parts):
    """Short steps on the surface: the rest points of solid cells that touch the outside, and the pairs of
    them that are neighbours."""
    solid = parts.solid
    shell = np.zeros(solid.shape, bool)
    for a in range(3):
        s = np.moveaxis(solid, a, 0)
        edge = np.zeros(s.shape, bool)
        edge[1:] |= s[1:] & ~s[:-1]
        edge[:-1] |= s[:-1] & ~s[1:]
        edge[0] |= s[0]
        edge[-1] |= s[-1]
        shell |= np.moveaxis(edge, 0, a)
    index = np.full(solid.shape, -1)
    surface = np.argwhere(shell)
    index[tuple(surface.T)] = np.arange(len(surface))
    pairs = []
    for a in range(3):
        lo = np.moveaxis(index, a, 0)[:-1].ravel()
        hi = np.moveaxis(index, a, 0)[1:].ravel()
        ok = (lo >= 0) & (hi >= 0)
        pairs.append(np.column_stack((lo[ok], hi[ok])))
    return surface / parts.resolution + parts.origin, np.concatenate(pairs)


def strain(parts, seeds=TEST_SEEDS, blur: int = BLUR, scale: float = RANGE, gain: float = 1.0, steps=None):
    """(stretch, folds) over the seeds: the 99th percentile of how much a short step on the surface is
    stretched or squeezed (1.0: not at all), and the share of steps that end up reversed or under a third."""
    rest, pairs = steps or surface_steps(parts)
    if not len(pairs):
        return 1.0, 0.0
    step = rest[pairs[:, 1]] - rest[pairs[:, 0]]
    stretches, folds = [], []
    for seed in seeds:
        there = moved(parts, seed, rest, blur, scale, gain).astype(float)
        new = there[pairs[:, 1]] - there[pairs[:, 0]]
        along = np.einsum("ij,ij->i", new, step) / np.einsum("ij,ij->i", step, step)
        ratio = np.linalg.norm(new, axis=1) / np.linalg.norm(step, axis=1)
        stretches.append(np.quantile(np.maximum(ratio, 1 / np.maximum(ratio, 1e-6)), .99))
        folds.append(np.mean(along < 1 / 3))
    return float(np.mean(stretches)), float(np.mean(folds))


def calm(parts, scale: float = RANGE, least: float = .35):
    """Turn the variation down for a model whose parts sit so tightly together that the full range would
    pull seams apart (an armchair's cushions inside its frame). Returns (gain, stretch, folds); gain 1.0
    is the full range, and most models keep it."""
    steps = surface_steps(parts)
    gain = 1.0
    while True:
        stretch, folds = strain(parts, scale=scale, gain=gain, steps=steps)
        if (stretch <= STRETCH and folds <= FOLDS) or gain <= least:
            return gain, stretch, folds
        gain = max(least, gain * .8)
