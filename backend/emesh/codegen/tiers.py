"""The three quality tiers of "Convert to code": how big the program may be and how finely it is fitted.

A tier is a byte limit for the whole page plus the fitting settings that spend those bytes best. The
numbers were measured on the test models (experiments/pure-code/RESULTS.md, "Quality tiers").
"""
from __future__ import annotations

from .fit import Options

TIERS = {
    "low": dict(label="Low", budget=100_000, words="About 100 kB: the shape and the main colours",
                options=dict(resolution=128, palette=96, precision=18, seal=.18, mirror_tolerance=3, detail=False)),
    "standard": dict(label="Standard", budget=250_000, words="About 250 kB: sharper shape, finer colours",
                     options=dict(resolution=205, palette=176, precision=18, seal=.18, mirror_tolerance=3,
                                  detail=True, detail_resolution=414)),
    "high": dict(label="High", budget=500_000, words="About 500 kB: the closest match, with front detail",
                 options=dict(resolution=308, palette=256, precision=14, seal=.18, mirror_tolerance=3,
                              detail=True, detail_resolution=570)),
}
DEFAULT_TIER = "standard"


def options(tier: str) -> Options:
    return Options(**TIERS[tier]["options"])


def public() -> list[dict]:
    """What the page shows: the tiers in order, without the fitting numbers."""
    return [dict(id=key, label=t["label"], budget=t["budget"], words=t["words"]) for key, t in TIERS.items()]
