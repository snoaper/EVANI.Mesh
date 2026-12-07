"""Convert to code: turn a finished model (a GLB) into one small HTML program that rebuilds it in the
browser and varies it by seed. Runs on this PC's processor only: no graphics card, no network, no tokens.

    from emesh.codegen import convert
    report = convert("model.glb", "code/standard.html", tier="standard")

or from the command line (python -m emesh.codegen model.glb out.html --tier high).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from . import emit
from .tiers import DEFAULT_TIER, TIERS, options

__all__ = ["convert", "TIERS", "DEFAULT_TIER"]


def convert(source, output, tier: str = DEFAULT_TIER, seed: int = 0, title: str | None = None, rig: Path | None = None,
            progress=None, vary: bool = True, overrides: dict | None = None, budget: int | None = None) -> dict:
    """Fit `source` and write the program to `output`. Returns the report (sizes, grid, parts).

    tier       "low", "standard" or "high" (tiers.py)
    seed       the variant the page opens with; 0 is the fitted model itself
    rig        the model's rig folder or rigged.glb, when it has one: its bones become the parts
    vary       False leaves the seeded variation out (a plain fit)
    overrides  fitting settings that replace the tier's (for experiments and tests)
    budget     another byte limit than the tier's
    """
    import numpy as np

    from .fit import Scene, add_detail, closest_barycentric, fit_model
    from .symmetry import detect

    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}")
    say = progress or (lambda p, words: None)
    o = replace(options(tier), **(overrides or {}))
    limit = int(budget or TIERS[tier]["budget"])
    title = title or "Procedural model"
    say(.02, "Reading the model")
    scene = Scene(source)
    say(.05, "Looking for a mirror plane")
    symmetry = detect(scene, closest_barycentric, o.seed) if o.symmetry else None

    variation = None
    report_parts = None
    if vary:
        from .parts import split
        from .vary import pack as pack_variation
        say(.08, "Splitting the model into parts")
        parts = split(scene, symmetry, rig=rig, seed=o.seed)
        report_parts = parts.report

    resolution = o.resolution
    fit = None
    for attempt in range(5):
        step = lambda p, words, a=attempt: say(.15 + .6 * min(1.0, (a + p) / 2), words)
        fit = fit_model(scene, replace(o, resolution=resolution), step, symmetry)
        streams, spec = list(fit.streams), dict(fit.spec)
        if vary:
            vspec, vdata = pack_variation(parts, fit)
            vspec["blob"] = len(streams)
            spec["vary"] = vspec
            streams.append(vdata)
        used = emit.size(spec, streams, title, seed)
        # With front detail, keep a share of the bytes for it; without, the fit may use them all.
        room = limit * (.78 if o.detail else 1.0)
        if used <= room or resolution <= 24:
            break
        # Surface data grows with the square of the resolution.
        resolution = max(24, min(resolution - 2, int(resolution * np.sqrt(room / used) * .985)))
    fit.spec, fit.streams = spec, streams
    detail_bytes = 0
    if o.detail:
        say(.8, "Fitting the front detail")
        placeholder = dict(origin=[-.123456789, -.123456789], resolution=o.detail_resolution, size=[9999, 9999],
                           blob=len(streams), chroma=True)
        overhead = emit.size(dict(spec, detail=placeholder), streams + [b""], title, seed)
        detail_budget = (limit - overhead) * 7 // 8 - 2
        base_spec, base_streams = dict(spec), list(streams)
        while True:
            fit.spec, fit.streams = dict(base_spec), list(base_streams)
            detail_bytes = add_detail(fit, o, detail_budget)
            over = emit.size(fit.spec, fit.streams, title, seed) - limit
            if over <= 0 or not detail_bytes:
                break
            detail_budget -= over + 2
    say(.97, "Writing the program")
    text = emit.program(fit.spec, fit.streams, title, seed)
    size = emit.write(Path(output), text)
    report = dict(fit.report, tier=tier, bytes=size, budget=limit, seed=int(seed), resolution=resolution,
                  asked_resolution=o.resolution, detail_bytes=detail_bytes, runtime_bytes=len(emit.runtime()),
                  varies=bool(vary), parts=report_parts)
    say(1.0, "Done")
    return report
