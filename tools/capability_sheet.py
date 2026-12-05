"""One evidence picture per test object: the input picture on the left, the model from two angles on the right
(textured on top, clay below), with a caption.

    python tools/capability_sheet.py <input picture> <views.png> <out.png> "<caption>" [--size 420]

<views.png> is a compare-models.mjs picture of ONE model with two views (e.g. --views=3q,back3q --size=420):
a 54 px header, then four panels (view 1 textured, view 1 clay, view 2 textured, view 2 clay), each the
render plus a 26 px caption.
"""
import argparse

from PIL import Image, ImageDraw, ImageFont

HEADER, CAPTION = 54, 26


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("views")
    ap.add_argument("out")
    ap.add_argument("caption")
    ap.add_argument("--size", type=int, default=420)
    a = ap.parse_args()
    v = Image.open(a.views).convert("RGB")
    cell = a.size + CAPTION
    panels = [v.crop((2, HEADER + k * cell, 2 + a.size, HEADER + k * cell + cell)) for k in range(4)]
    grid_w, grid_h = 2 * a.size + 12, 2 * cell
    pic = Image.open(a.src.strip()).convert("RGB")
    pic.thumbnail((grid_h, grid_h))
    pad, top = 16, 48
    sheet = Image.new("RGB", (pic.width + grid_w + pad * 3, max(pic.height, grid_h) + top + pad), (21, 24, 29))
    sheet.paste(pic, (pad, top))
    x0 = pic.width + pad * 2
    # columns: the two views; rows: textured, clay
    for k, p in enumerate(panels):
        view, mode = divmod(k, 2)
        sheet.paste(p, (x0 + view * (a.size + 12), top + mode * cell))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("segoeui.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    d.text((pad, 12), a.caption, fill=(235, 235, 235), font=font)
    sheet.save(a.out)


if __name__ == "__main__":
    main()
