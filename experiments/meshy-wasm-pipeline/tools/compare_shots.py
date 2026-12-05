"""Side-by-side + pixel-difference pictures for WASM-viewer vs three.js shots, with numbers.
usage: py compare_shots.py <wasm.png> <three.png> <out.png> <label> [bg r,g,b 0..1]
Prints JSON: silhouette IoU (shape/pose agreement, independent of lighting), mean colour difference inside the
model, and the share of model pixels that differ by more than 10% (25/255)."""
import json, sys
import numpy as np
from PIL import Image, ImageDraw

wasm_p, three_p, out_p, label = sys.argv[1:5]
bg = np.array([float(x) for x in (sys.argv[5] if len(sys.argv) > 5 else '0.09,0.11,0.14').split(',')]) * 255
A = np.asarray(Image.open(wasm_p).convert('RGB')).astype(np.int16)
B = np.asarray(Image.open(three_p).convert('RGB')).astype(np.int16)
H, W, _ = A.shape
hud = np.zeros((H, W), bool); hud[:80, :720] = True  # the viewer's HUD box (excluded from all numbers)


def mask(img):
    return (np.abs(img - bg[None, None, :]).sum(2) > 18) & ~hud


ma, mb = mask(A), mask(B)
union, inter = ma | mb, ma & mb
d = np.abs(A - B).max(2)
res = {
    'label': label,
    'silhouette_iou': round(float(inter.sum() / max(1, union.sum())), 4),
    'model_pixels_wasm': int(ma.sum()), 'model_pixels_three': int(mb.sum()),
    'mean_abs_diff_in_model_0_255': round(float(d[union].mean()), 2) if union.any() else 0,
    'share_model_pixels_diff_over_10pct': round(float((d[union] > 25).mean()), 4) if union.any() else 0,
    'mean_luma_wasm': round(float(A[ma].mean()), 1) if ma.any() else 0, 'mean_luma_three': round(float(B[mb].mean()), 1) if mb.any() else 0,
}
# heat map: black = same, yellow/red = different; silhouette-only differences shown in cyan
heat = np.zeros((H, W, 3), np.uint8)
v = np.clip(d * 4, 0, 255).astype(np.uint8)
heat[..., 0] = v; heat[..., 1] = np.clip(v.astype(int) * 2 - 255, 0, 255).astype(np.uint8)
xor = ma ^ mb
heat[xor] = [0, 200, 255]
heat[hud] = 0
canvas = Image.new('RGB', (W * 3, H + 34), (20, 22, 28))
for i, im in enumerate([A.astype(np.uint8), B.astype(np.uint8), heat]):
    canvas.paste(Image.fromarray(im), (i * W, 34))
dr = ImageDraw.Draw(canvas)
titles = ['WASM viewer', 'three.js GLTFLoader (original .glb)', 'difference x4 (cyan = outline differs)']
for i, t in enumerate(titles):
    dr.text((i * W + 10, 10), f'{label} | {t}', fill=(230, 230, 230))
dr.text((2 * W + 10, H + 20), f"IoU {res['silhouette_iou']}  mean diff {res['mean_abs_diff_in_model_0_255']}/255", fill=(230, 230, 230))
canvas.save(out_p)
print(json.dumps(res))
