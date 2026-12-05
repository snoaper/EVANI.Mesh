"""Score the headless renders and write annotated visual comparisons."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BACKGROUND = [27, 34, 45]


def lab(rgb):
    srgb = rgb.astype(np.float64) / 255
    linear = np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)
    xyz = linear @ np.array([[.4124564, .2126729, .0193339],
                             [.3575761, .7151522, .1191920],
                             [.1804375, .0721750, .9503041]])
    xyz /= [.95047, 1, 1.08883]
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])), axis=-1)


def delta_e(lab1, lab2):
    """CIEDE2000 with standard viewing weights."""
    l1, a1, b1 = np.moveaxis(lab1, -1, 0)
    l2, a2, b2 = np.moveaxis(lab2, -1, 0)
    mean_c = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    g = .5 * (1 - np.sqrt(mean_c**7 / (mean_c**7 + 25**7)))
    ap1, ap2 = (1 + g) * a1, (1 + g) * a2
    c1, c2 = np.hypot(ap1, b1), np.hypot(ap2, b2)
    h1 = np.degrees(np.arctan2(b1, ap1)) % 360
    h2 = np.degrees(np.arctan2(b2, ap2)) % 360
    both = (c1 * c2) > 0
    dh = h2 - h1
    dh = np.where(both, np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh)), 0)
    dl, dc = l2 - l1, c2 - c1
    d_h = 2 * np.sqrt(c1 * c2) * np.sin(np.radians(dh / 2))
    lm, cm = (l1 + l2) / 2, (c1 + c2) / 2
    summed_h = h1 + h2
    adjusted_h = np.where(summed_h < 360, summed_h + 360, summed_h - 360)
    hm = np.where(~both, summed_h, np.where(np.abs(h1 - h2) <= 180, summed_h, adjusted_h) / 2)
    t = (1 - .17 * np.cos(np.radians(hm - 30)) + .24 * np.cos(np.radians(2 * hm))
         + .32 * np.cos(np.radians(3 * hm + 6)) - .20 * np.cos(np.radians(4 * hm - 63)))
    sl = 1 + .015 * (lm - 50)**2 / np.sqrt(20 + (lm - 50)**2)
    sc, sh = 1 + .045 * cm, 1 + .015 * cm * t
    rt = -2 * np.sqrt(cm**7 / (cm**7 + 25**7)) * np.sin(np.radians(60 * np.exp(-((hm - 275) / 25)**2)))
    return np.sqrt(np.maximum(0, (dl / sl)**2 + (dc / sc)**2 + (d_h / sh)**2 + rt * (dc / sc) * (d_h / sh)))


def load(path):
    with Image.open(path) as image:
        rgba = np.asarray(image.convert("RGBA"))
    mask = rgba[..., 3] > 0
    rgb = np.where(mask[..., None], rgba[..., :3], BACKGROUND).astype(np.uint8)
    return rgb, mask, lab(rgb)


def compare(original, fitted):
    orig_rgb, originate, orig_lab = original
    fit_rgb, generated, fit_lab = fitted
    union = originate | generated
    common = originate & generated
    delta = delta_e(orig_lab, fit_lab)
    foreground = delta[union]
    totals = dict(union=int(union.sum()), common=int(common.sum()), total=float(foreground.sum()),
                  max=float(foreground.max()), close=int(np.count_nonzero(foreground < 2)),
                  exact=int(np.count_nonzero(np.all(orig_rgb[union] == fit_rgb[union], axis=-1)
                                             & common[union])))
    return totals, delta, common


def summary(totals):
    union = sum(t["union"] for t in totals)
    return dict(iou=sum(t["common"] for t in totals) / union,
                mean=sum(t["total"] for t in totals) / union,
                max=max(t["max"] for t in totals),
                below_2=sum(t["close"] for t in totals) / union,
                exact=sum(t["exact"] for t in totals) / union)


def panel(view, original, fitted, delta, common, result):
    first, a, _ = original
    second, b, _ = fitted
    height, width = a.shape
    heat = np.full(first.shape, BACKGROUND, dtype=np.uint8)
    intensity = np.clip(delta[common] / 25, 0, 1)
    heat[common] = np.column_stack((30 + 225 * intensity, 32 + 107 * intensity, 42 - 12 * intensity))
    heat[a & ~b] = [224, 55, 119]
    heat[b & ~a] = [60, 170, 239]
    image = Image.new("RGB", (width * 3 + 16, height + 91), (18, 22, 30))
    pen = ImageDraw.Draw(image)
    title = ImageFont.load_default(size=17)
    label = ImageFont.load_default(size=14)
    pen.text((9, 8), view.replace("-", " ").title(), fill="#f3f5f8", font=title)
    fit_label = f"Pure code  |  {result['bytes'] / 1000:.1f} kB"
    for i, (name, pixels) in enumerate(zip(("Original", fit_label, "Difference"), (first, second, heat))):
        x = i * (width + 8)
        pen.text((x + 9, 37), name, fill="#d5dde9", font=label)
        image.paste(Image.fromarray(pixels), (x, 59))
    pen.text((9, height + 66),
             f"IoU {result['iou']:.1%}   |   Mean dE00 {result['mean']:.2f}"
             f"   |   dE00 < 2 on {result['below_2']:.1%} of model pixels",
             fill="#d5dde9", font=label)
    pen.text((2 * (width + 8) + 9, height + 66),
             "Pink = original only  ·  Blue = fit only", fill="#d5dde9", font=label)
    return image


def closeup(renders, pictures, selected, size, bounds, name):
    tiles = []
    for folder in ("reference", selected):
        pixels, _, _ = load(renders / folder / "front-large.png")
        image = Image.fromarray(pixels)
        tiles.append(image.crop(tuple(round(value * side) for value, side in
                                      zip(bounds, image.size * 2))))
    width, height = tiles[0].size
    result = Image.new("RGB", (2 * width + 8, height + 32), (18, 22, 30))
    pen = ImageDraw.Draw(result)
    for index, (tile, label) in enumerate(zip(tiles, ("Original", f"Pure code · {size / 1000:.1f} kB"))):
        x = index * (width + 8)
        result.paste(tile, (x, 32))
        pen.text((x + 8, 8), label, fill="#d5dde9", font=ImageFont.load_default(size=14))
    result.save(pictures / name)


def crop(render, bounds):
    _, mask, _ = render
    height, width = mask.shape
    left, top, right, bottom = (round(value * side) for value, side in zip(bounds, (width, height) * 2))
    return tuple(layer[top:bottom, left:right] for layer in render)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renders", type=Path)
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--selected", default="robot", help="render folder to use for side-by-sides")
    parser.add_argument("--close-up", type=float, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="face crop in normalized front image coordinates")
    parser.add_argument("--apron-close-up", type=float, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="apron crop in normalized front image coordinates")
    args = parser.parse_args()
    closeups = {name: bounds for name, bounds in (("face", args.close_up), ("apron", args.apron_close_up)) if bounds}
    for x0, y0, x1, y1 in closeups.values():
        if not args.pictures or not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            parser.error("a close-up needs --pictures and ordered bounds within 0–1")
    if abs(delta_e(np.array([50, 2.6772, -79.7751]), np.array([50, 0, -82.7485])) - 2.0425) > .0001:
        raise RuntimeError("CIEDE2000 implementation failed the published reference pair")
    manifest = json.loads((args.renders / "renders.json").read_text(encoding="utf-8"))
    results = {}
    panels = []
    extra_views = manifest.get("extraViews", [])
    originals = {name: load(args.renders / "reference" / f"{name}.png")
                 for name in manifest["views"] + extra_views}
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)
    for name, size in sorted(manifest["outputs"], key=lambda item: item[1]):
        views = []
        for view, original in originals.items():
            fitted = load(args.renders / name / f"{view}.png")
            totals, delta, common = compare(original, fitted)
            views.append((view, totals))
            if args.pictures and name == args.selected:
                image = panel(view, original, fitted, delta, common, dict(bytes=size, **summary([totals])))
                image.save(args.pictures / f"{view}.png")
                if view not in extra_views:
                    panels.append(image)
        results[name] = dict(bytes=size, **summary([totals for view, totals in views if view not in extra_views]),
                             views={view: summary([totals]) for view, totals in views})
        if closeups:
            front = load(args.renders / name / "front.png")
            results[name]["closeups"] = {}
            for feature, bounds in closeups.items():
                source_crop, fit_crop = crop(originals["front"], bounds), crop(front, bounds)
                totals = compare(source_crop, fit_crop)[0] if np.any(source_crop[1] | fit_crop[1]) else None
                results[name]["closeups"][feature] = summary([totals]) if totals else None
    if args.pictures:
        if not panels:
            parser.error(f"no fit named {args.selected!r}")
        w, h = panels[0].size
        tg = Image.new("RGB", (w, (h // 2 + 5) * ((len(panels) + 1) // 2)), (9, 13, 20))
        for i, image in enumerate(panels):
            tg.paste(image.resize((w // 2, h // 2), Image.Resampling.LANCZOS),
                     (i % 2 * (w // 2), i // 2 * (h // 2 + 5)))
        tg.save(args.pictures / "all-views.png")
        for feature, bounds in closeups.items():
            closeup(args.renders, args.pictures, args.selected, results[args.selected]["bytes"], bounds,
                    f"{feature}-close-up.png")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
