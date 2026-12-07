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

    # Find the finest grid whose program fits the byte limit. The tier's resolution is a first guess: a fit
    # that leaves room is made finer (up to the tier's cap), one that is too big coarser. Surface data grows
    # with the square of the resolution; the runtime and the part table do not grow at all.
    # With front detail, a share of the bytes is kept for it; without, the fit may use them all.
    room = limit * (1 - o.detail_share if o.detail else 1.0)
    cap = max(o.resolution, int(TIERS[tier].get("finest", o.resolution))) if "resolution" not in (overrides or {}) \
        else o.resolution
    resolution, best, too_big = o.resolution, None, None
    variation_stream = None
    for attempt in range(7):
        step = lambda p, words, a=attempt: say(.15 + .6 * min(1.0, (a + p) / 3), words)
        fit = fit_model(scene, replace(o, resolution=resolution), step, symmetry)
        streams, spec = list(fit.streams), dict(fit.spec)
        if vary:
            if variation_stream is None:
                variation_stream = pack_variation(parts, fit)
            vspec = dict(variation_stream[0], blob=len(streams))
            spec["vary"] = vspec
            streams.append(variation_stream[1])
        used = emit.size(spec, streams, title, seed)
        fixed = emit.size(spec, [b""] * len(streams), title, seed) + (len(streams[-1]) * 8 // 7 if vary else 0)
        scale = float(np.sqrt(max(room - fixed, 1) / max(used - fixed, 1)))
        if used <= room:
            best = (resolution, fit, spec, streams)
            finer = min(cap, (too_big or cap + 1) - 1, int(resolution * scale * .985))
            if used >= room * .94 or finer <= resolution + 1 or attempt >= 5:
                break
            resolution = finer
        else:
            too_big = resolution
            if resolution <= 24:
                break
            coarser = max(24, min(resolution - 2, int(resolution * scale * .985)))
            if best and coarser <= best[0]:
                break
            resolution = coarser
    if best:
        resolution, fit, spec, streams = best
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
