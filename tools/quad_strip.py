"""Join quad_frames.py pictures into one strip per clip (rows) and one sheet: python tools/quad_strip.py DIR OUT.png [label]"""
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

src, out = Path(sys.argv[1]), Path(sys.argv[2])
label = sys.argv[3] if len(sys.argv) > 3 else ""
rows = {}
for p in sorted(src.glob("*.png")):
    m = re.match(r"(.+)_(\d+)$", p.stem)
    if m:
        rows.setdefault(m.group(1), []).append((int(m.group(2)), p))
order = [n for n in ("rest", "Idle", "Walk", "Trot", "Canter", "Gallop", "Jump") if n in rows] + \
        sorted(n for n in rows if n not in ("rest", "Idle", "Walk", "Trot", "Canter", "Gallop", "Jump"))
first = Image.open(rows[order[0]][0][1])
w, h = first.size
cols = max(len(v) for v in rows.values())
pad = 90
top = 34 if label else 0
sheet = Image.new("RGB", (pad + cols * w, top + len(order) * h), (32, 35, 42))
d = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype("arial.ttf", 18)
except OSError:
    font = ImageFont.load_default()
if label:
    d.text((10, 8), label, fill=(235, 235, 240), font=font)
for r, name in enumerate(order):
    d.text((8, top + r * h + h // 2 - 9), name, fill=(235, 235, 240), font=font)
    for c, (_, p) in enumerate(sorted(rows[name])):
        sheet.paste(Image.open(p).convert("RGB"), (pad + c * w, top + r * h))
out.parent.mkdir(parents=True, exist_ok=True)
sheet.save(out, quality=88)
print("wrote", out, sheet.size)
