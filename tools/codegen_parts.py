"""Look at and measure how a model is split into parts for seeded variation.

    python tools/codegen_parts.py model.glb <out folder> [--rig rigged.glb] [--methods auto,coacd-plain] [--seeds 7,42,1234]

For each method it writes parts-<method>.png (front, side and top views, one colour per part, a mirrored
pair in one hue) and prints one JSON line of numbers:
  parts, pairs      how many parts, and how many of them are mirrored pairs
  mirror_match      share of the solid whose mirror image lies in the matching part (1.0: both sides are cut alike)
  twin_gap          over the seeds, how differently the two sides of the model end up: mean distance between a
                    moved point and the mirror image of its moved mirror point, in thousandths of the model's size
  stretch_p99       over the seeds, the 99th percentile of how much a short step on the surface is stretched or
                    squeezed (1.00: not at all); high values are seams pulled apart between unrelated parts
  fold_share        share of short steps that end up reversed or squeezed under a third: a fold or a crush
  gain              how far the variation was turned down for this model (1.0: the full range; vary.calm)
"""
from __future__ import annotations

import argparse
import colorsys
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from emesh.codegen.fit import Scene, closest_barycentric  # noqa: E402
from emesh.codegen import parts as parts_module  # noqa: E402
from emesh.codegen.parts import split  # noqa: E402
from emesh.codegen.symmetry import detect  # noqa: E402
from emesh.codegen.vary import calm, moved, strain, surface_steps  # noqa: E402


def part_colours(parts):
    """A colour per part; the two parts of a mirrored pair share a hue, the twin a little darker."""
    table = parts.table
    firsts = sorted({min(i, p["twin"]) for i, p in enumerate(table)})
    hue = {k: (i * .618034) % 1 for i, k in enumerate(firsts)}
    out = []
    for i, p in enumerate(table):
        first = min(i, p["twin"])
        out.append([int(255 * c) for c in colorsys.hsv_to_rgb(hue[first], .62 if i == first else .78, .95 if i == first else .7)])
    return np.array(out, np.uint8)


def picture(parts, path: Path, title: str):
    full = parts.full
    colours = part_colours(parts)
    tiles = []
    for axis, flip in ((2, True), (0, False), (1, False)):   # looking along +Z (front), +X (side), +Y (top)
        grid = np.moveaxis(full, axis, 0)
        if flip:
            grid = grid[::-1]
        first = np.argmax(grid >= 0, axis=0)
        seen = np.take_along_axis(grid, first[None], axis=0)[0]
        image = np.full(seen.shape + (3,), 24, np.uint8)
        image[seen >= 0] = colours[seen[seen >= 0]]
        depth = first / max(1, grid.shape[0])
        image = (image * (1 - .35 * depth[..., None] * (seen >= 0)[..., None])).astype(np.uint8)
        if axis == 2:
            image = image.transpose(1, 0, 2)[::-1]            # x right, y up
        elif axis == 0:
            image = image[::-1]                                # z right, y up
        else:
            image = image.transpose(1, 0, 2)                   # x right, z down
        tiles.append(Image.fromarray(image).resize((image.shape[1] * 6, image.shape[0] * 6), Image.Resampling.NEAREST))
    width = sum(t.width for t in tiles) + 16 * (len(tiles) + 1)
    height = max(t.height for t in tiles) + 56
    sheet = Image.new("RGB", (width, height), (18, 22, 30))
    pen = ImageDraw.Draw(sheet)
    pen.text((16, 10), title, fill="#e6ebf2", font=ImageFont.load_default(size=18))
    x = 16
    for tile in tiles:
        sheet.paste(tile, (x, 44))
        x += tile.width + 16
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def measure(parts, symmetry, seeds):
    solid = parts.solid
    cells = np.argwhere(solid)
    labels = parts.full[tuple(cells.T)]
    table = parts.table
    twin = np.array([p["twin"] for p in table])
    out = dict(parts=len(table), pairs=int(np.sum(twin != np.arange(len(table))) // 2))
    points = cells / parts.resolution + parts.origin
    if symmetry is not None:
        axis, centre = symmetry[0], symmetry[1]
        n = solid.shape[axis]
        mirror_cells = cells.copy()
        mirror_cells[:, axis] = n - 1 - mirror_cells[:, axis]
        both = solid[tuple(mirror_cells.T)]
        other = parts.full[tuple(mirror_cells[both].T)]
        if out["pairs"]:
            match = other == twin[labels[both]]
        else:
            # No pairs were declared: give the method its best case, the label most often found opposite.
            best = np.zeros(len(table), int)
            for k in range(len(table)):
                seen = other[labels[both] == k]
                best[k] = np.bincount(seen, minlength=len(table)).argmax() if len(seen) else k
            match = other == best[labels[both]]
        out["mirror_match"] = round(float(match.mean()), 4)
    gain = parts.report.get("gain", 1.0)
    steps = surface_steps(parts)
    rest = steps[0]
    stretch, folds = strain(parts, seeds, gain=gain, steps=steps)
    gaps = []
    for seed in seeds:
        if symmetry is not None:
            there = moved(parts, seed, rest, gain=gain).astype(float)
            axis, centre = symmetry[0], symmetry[1]
            mirrored = rest.copy()
            mirrored[:, axis] = 2 * centre - mirrored[:, axis]
            back = moved(parts, seed, mirrored, gain=gain).astype(float)
            back[:, axis] = 2 * centre - back[:, axis]
            gaps.append(np.mean(np.linalg.norm(back - there, axis=1)))
    out["stretch_p99"] = round(stretch, 3)
    out["fold_share"] = round(folds, 5)
    out["gain"] = gain
    if gaps:
        out["twin_gap"] = round(1000 * float(np.mean(gaps)), 2)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--rig", type=Path)
    ap.add_argument("--methods", default="auto,coacd-plain")
    ap.add_argument("--seeds", default="7,42,1234,2026,9001")
    ap.add_argument("--name", default=None)
    ap.add_argument("--hull-cache", type=Path, default=None, help="a folder to keep CoACD's pieces in between runs")
    ap.add_argument("--full-range", action="store_true",
                    help="measure the full variation range, not the calmed one the program gets")
    args = ap.parse_args()
    seeds = [int(s) for s in args.seeds.split(",")]
    scene = Scene(args.model)
    if args.hull_cache:
        # CoACD takes minutes on one model: keep its pieces, so both coacd methods (and a second run) share them.
        import pickle
        compute = parts_module.coacd_pieces
        kept = args.hull_cache / f"{args.name or args.model.parent.name}.pkl"

        def cached(*a, **k):
            if kept.exists():
                return pickle.loads(kept.read_bytes())
            hulls = compute(*a, **k)
            if hulls is not None:
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(pickle.dumps([(np.asarray(v), np.asarray(f)) for v, f in hulls]))
            return hulls
        parts_module.coacd_pieces = cached
    symmetry = detect(scene, closest_barycentric, 0)
    name = args.name or args.model.parent.name
    for method in args.methods.split(","):
        started = time.time()
        rig = args.rig if method == "rig" else None
        parts = split(scene, symmetry, rig=rig, method="auto" if method == "rig" else method)
        took = time.time() - started
        if not args.full_range:
            parts.report["gain"] = round(calm(parts)[0], 3)
        numbers = dict(model=name, method=method, used=parts.report.get("method"), pieces=parts.report.get("pieces"),
                       seconds=round(took, 1), label_bytes=len(__import__("zlib").compress(parts.labels.tobytes(), 9)),
                       **measure(parts, symmetry, seeds))
        if parts.report.get("names"):
            numbers["names"] = parts.report["names"]
        picture(parts, args.out / f"parts-{name}-{method}.png",
                f"{name} · {method} · {numbers['parts']} parts, {numbers['pairs']} mirrored pairs")
        print(json.dumps(numbers), flush=True)


if __name__ == "__main__":
    main()
