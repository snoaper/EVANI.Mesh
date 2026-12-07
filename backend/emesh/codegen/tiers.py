"""The three quality tiers of "Convert to code": how big the program may be and how finely it is fitted.

A tier is a byte limit for the whole page plus the fitting settings that spend those bytes best. The
settings were tuned on the robot and checked on other models (experiments/pure-code/RESULTS.md,
"Quality tiers"). What the sweeps showed:

- The byte limit, not a fixed grid, should set the resolution: `resolution` is only the first guess, and
  the converter makes the grid finer (up to `finest`) or coarser until the page just fits.
- Coarser surface distances buy a finer grid: 8 levels at 100 kB, 12 at 250 kB, 14 at 500 kB.
- A full palette costs little; a small one costs colour.
- Front detail does not pay at 100 kB (a finer grid is worth more there); from 250 kB on it does, with about
  a fifth of the bytes.
"""
from __future__ import annotations

TIERS = {
    "low": dict(label="Low", budget=100_000, words="About 100 kB: the shape and the main colours", finest=220,
                options=dict(resolution=150, palette=192, precision=8, seal=.18, mirror_tolerance=3, detail=False)),
    "standard": dict(label="Standard", budget=250_000, words="About 250 kB: sharper shape, finer colours, some front detail",
                     finest=340,
                     options=dict(resolution=230, palette=256, precision=12, seal=.18, mirror_tolerance=3,
                                  detail=True, detail_share=.20, detail_resolution=414)),
    "high": dict(label="High", budget=500_000, words="About 500 kB: the closest match, with front detail", finest=440,
                 options=dict(resolution=308, palette=256, precision=14, seal=.18, mirror_tolerance=3,
                              detail=True, detail_share=.22, detail_resolution=570)),
}
DEFAULT_TIER = "standard"


def options(tier: str):
    from .fit import Options    # here, so reading the tier list stays light
    return Options(**TIERS[tier]["options"])


def public() -> list[dict]:
    """What the page shows: the tiers in order, without the fitting numbers."""
    return [dict(id=key, label=t["label"], budget=t["budget"], words=t["words"]) for key, t in TIERS.items()]
