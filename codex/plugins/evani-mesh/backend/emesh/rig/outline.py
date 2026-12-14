"""A conservative fallback for stylized bipeds with a large head and visible neck.

Human proportions put the shoulders inside the head on some toy figures. Use a
narrow neck, the end of the torso and two separate legs as measured landmarks.
Return None when the front silhouette doesn't clearly show that structure.
"""
from __future__ import annotations

import numpy as np
from PIL import Image
from scipy import ndimage


def stylized_joints(front, meta):
    with Image.open(front) as image:
        mask = np.array(image.convert("RGBA").getchannel("A")) >= 128
    return locate(mask, meta)


def locate(mask, meta):
    mask = ndimage.binary_closing(mask, np.ones((3, 5), bool))
    rows, cols = np.nonzero(mask)
    if len(rows) < 400:
        return None
    bottom = int(rows.max())
    # Ignore top whiskers, aerials and other thin projecting details.
    heights = np.flatnonzero(mask.sum(axis=1) >= (bottom - rows.min()) * .15)
    if not len(heights):
        return None
    top = int(heights.min())
    height = bottom - top
    if height < 90:
        return None
    xmid = round((int(cols.min()) + int(cols.max())) / 2)
    span = mask.sum(axis=1).astype(float)
    smooth = ndimage.median_filter(span, size=5)
    start, end = int(top + .205 * height), int(top + .47 * height)
    neck = start + int(smooth[start:end].argmin())
    neck_width = smooth[neck]
    if not (.035 * height < neck_width < .235 * height):
        return None
    if smooth[top:neck].max() < max(height * .32, neck_width * 1.8):
        return None
    if smooth[neck:int(neck + .12 * height)].max() < neck_width * 1.65:
        return None
    center = int(np.median(np.flatnonzero(mask[neck])))
    if abs(center - xmid) > .055 * height:
        return None
    r = max(3, round(height * .018))
    core = mask[:, center-r:center+r].mean(axis=1)
    gap = ndimage.binary_opening(core < .1, np.ones(max(5, height // 40), bool))
    candidates = np.flatnonzero(gap[int(neck + .15 * height):int(top + .735 * height)])
    if not len(candidates):
        return None
    crotch = int(neck + .15 * height) + int(candidates[0])
    torso = crotch - neck
    if not .16 * height <= torso < .39 * height:
        return None
    shoulder = round(neck + .20 * torso)
    hip = round(crotch - .055 * torso)
    knee = round(hip + .38 * (bottom - hip))
    ankle = round(hip + .73 * (bottom - hip))
    if not (core[shoulder] > .5 and core[knee] < .15 and core[ankle] < .15):
        return None
    y, x = np.indices(mask.shape)
    points = {"nose": (center, top + .54 * (neck - top))}
    for side, sign in (("left", 1), ("right", -1)):
        dist = sign * (x - center) / height

        def find(row, inner, outer):
            region = mask & (abs(y - row) < height * .013) & (inner < dist) & (dist < outer)
            if region.sum() < height * .07:
                return None
            return float(np.median(x[region]))

        arm = mask & (dist > .197) & (y >= shoulder) & (y < top + .78 * height)
        if not arm.any():
            return None
        tip = int(np.percentile(y[arm], 99.3))
        if tip < hip - torso * .28:
            return None
        wrist = round(shoulder + (tip - shoulder) * .59)
        elbow = round(shoulder + (wrist - shoulder) * .46)
        for label, row, inner, outer in (
            ("shoulder", shoulder, .115, .265), ("elbow", elbow, .14, .36),
            ("wrist", wrist, .18, .41), ("hip", hip, .048, .142),
            ("knee", knee, .022, .176), ("ankle", ankle, .022, .176),
        ):
            px = find(row, inner, outer)
            if px is None:
                return None
            points[side + "_" + label] = (px, row)

    size, ortho = meta["size"], meta["ortho_scale"]
    return {name: [meta["center_x"] + (u / size - .5) * ortho,
                   meta["center_z"] + (.5 - v / size) * ortho, 1.]
            for name, (u, v) in points.items()}
