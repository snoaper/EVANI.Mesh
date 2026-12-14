"""python -m emesh.codegen model.glb out.html [--tier standard] [--seed 0] [--rig <folder>]

Prints progress lines ("@@P <0-1> <words>") and at the end the report as one JSON line ("@@R {...}"),
which is how the E.Mesh server follows a conversion it started in its own process.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import DEFAULT_TIER, TIERS, convert


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert a GLB into a small self-contained HTML program")
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--tier", choices=list(TIERS), default=DEFAULT_TIER)
    ap.add_argument("--seed", type=int, default=0, help="the variant the page opens with (0: the model itself)")
    ap.add_argument("--title", default=None)
    ap.add_argument("--rig", type=Path, default=None, help="the model's rigged.glb, when it has one")
    ap.add_argument("--no-vary", action="store_true", help="leave the seeded variation out")
    ap.add_argument("--budget", type=int, default=None, help="another byte limit than the tier's")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="replace one fitting setting of the tier (resolution=160, palette=128, detail=0 ...)")
    ap.add_argument("--report", type=Path, default=None, help="also write the report to this file")
    args = ap.parse_args()
    if args.input.resolve() == args.output.resolve():
        ap.error("the output must be another file than the input")
    overrides = {}
    for item in args.set:
        name, _, value = item.partition("=")
        overrides[name] = json.loads(value)

    def progress(p: float, words: str) -> None:
        print(f"@@P {p:.3f} {words}", flush=True)

    try:
        report = convert(args.input, args.output, args.tier, args.seed, args.title, args.rig, progress,
                         vary=not args.no_vary, overrides=overrides, budget=args.budget)
    except (ValueError, KeyError, OSError, NotImplementedError) as error:
        print(f"conversion failed: {error}", file=sys.stderr)
        sys.exit(1)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("@@R " + json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
