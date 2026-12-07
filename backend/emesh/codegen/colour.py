"""CIELAB and the CIEDE2000 colour difference (from experiments/pure-code/score.py, checked there against the published pairs)."""
import numpy as np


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
