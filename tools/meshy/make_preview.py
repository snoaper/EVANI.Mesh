"""Draw preview.png (1280x720) for each animation pack: title, counts and a sample of clip names.
python -I tools/meshy/make_preview.py <packs dir>
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size, bold=False):
    for n in ("segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf"):
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default()


def figure(d, cx, cy, s, pose, col):
    """Tiny stick figure; pose = (left arm, right arm, left leg, right leg) angles in degrees from straight down."""
    import math
    def pt(x, y, ang, ln):
        a = math.radians(ang)
        return x + math.sin(a) * ln, y + math.cos(a) * ln
    head = (cx, cy - s * 1.0)
    d.ellipse([head[0] - s * .18, head[1] - s * .18, head[0] + s * .18, head[1] + s * .18], outline=col, width=4)
    neck, hip = (cx, cy - s * .8), (cx, cy - s * .1)
    d.line([neck, hip], fill=col, width=5)
    sh = (cx, cy - s * .7)
    for ang, side in ((pose[0], -1), (pose[1], 1)):
        e = pt(sh[0], sh[1], ang, s * .38)
        h = pt(e[0], e[1], ang * .6, s * .34)
        d.line([sh, e, h], fill=col, width=5)
    for ang in pose[2:]:
        k = pt(hip[0], hip[1], ang, s * .45)
        f = pt(k[0], k[1], ang * .3, s * .45)
        d.line([hip, k, f], fill=col, width=5)


def make(pack: Path):
    m = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    W, H = 1280, 720
    im = Image.new("RGB", (W, H), (22, 26, 38))
    d = ImageDraw.Draw(im)
    for y in range(H):  # soft vertical gradient
        c = int(16 + 30 * y / H)
        d.line([(0, y), (W, y)], fill=(c, c + 4, c + 22))
    d.text((64, 52), "Meshy Animations", font=font(30), fill=(120, 170, 255))
    title = m["title"].split(": ", 1)[-1]
    d.text((64, 96), title, font=font(54, True), fill=(245, 247, 255))
    d.text((64, 176), f'{m["count"]} clips  ·  30 fps  ·  GLB  ·  Meshy biped rig (24 bones)', font=font(30), fill=(190, 200, 225))
    y = 250
    for k, n in list(m["categories"].items())[:8]:
        d.text((64, y), f'{k.split(" / ")[1]}', font=font(26, True), fill=(235, 238, 250))
        d.text((420, y), f"{n}", font=font(26), fill=(120, 170, 255))
        y += 38
    # sample clip names on the right
    names = [c["name"] for c in m["clips"]][:: max(1, len(m["clips"]) // 16)][:16]
    x0, y0 = 700, 250
    for i, n in enumerate(names):
        d.text((x0 + (i // 8) * 290, y0 + (i % 8) * 38), n[:24], font=font(22), fill=(170, 180, 205))
    poses = [(-50, 50, -10, 10), (-120, 40, -25, 30), (-30, -150, -15, 15), (-80, 80, -35, 20), (-170, 170, -8, 8)]
    for i, p in enumerate(poses):
        figure(d, 130 + i * 110, 640, 90, p, (120, 170, 255))
    d.text((W - 360, H - 46), "Made with Meshy · CC BY 4.0", font=font(22), fill=(150, 160, 190))
    im.save(pack / "preview.png")


if __name__ == "__main__":
    for p in sorted(Path(sys.argv[1]).iterdir()):
        if (p / "manifest.json").is_file():
            make(p)
            print("preview", p.name)
