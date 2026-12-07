"""Convert one model with several settings and measure each result: how the quality tiers were tuned.

    python tools/codegen_sweep.py model.glb <out folder> <configs.json> [--seeds 7,42] [--shots <folder>]

configs.json is {"label": {"tier": "low", "set": {"palette": 64}, "budget": 100000}, ...}; an empty entry
("label": {"tier": "high"}) is the tier as it stands. Every result is drawn beside the original from eight
views in a hidden, muted browser (tools/codegen-measure.mjs) and scored (experiments/pure-code/score.py):
silhouette overlap (IoU), mean colour difference (CIEDE2000) and the share of pixels under 2.
Prints one line per result and writes <out folder>/numbers.json.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
from emesh.codegen import convert  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("configs", type=Path)
    ap.add_argument("--seeds", default="")
    ap.add_argument("--shots", type=Path, default=None)
    ap.add_argument("--no-vary", action="store_true")
    args = ap.parse_args()
    configs = json.loads(args.configs.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    rows, files = {}, []
    for label, c in configs.items():
        started = time.time()
        path = args.out / f"{label}.html"
        report = convert(args.model, path, c.get("tier", "standard"), overrides=c.get("set"), budget=c.get("budget"),
                         vary=not (args.no_vary or c.get("plain")))
        rows[label] = dict(bytes=report["bytes"], budget=report["budget"], resolution=report["resolution"],
                           detail_bytes=report["detail_bytes"], vertices=report.get("vertices"),
                           seconds=round(time.time() - started, 1), settings=c)
        files.append(str(path))
        print(f"converted {label}: {report['bytes']} bytes, grid {report['resolution']}, "
              f"detail {report['detail_bytes']}, {rows[label]['seconds']} s", flush=True)
    renders = args.out / "renders"
    cmd = ["node", str(REPO / "tools/codegen-measure.mjs"), str(args.model), str(renders), *files]
    if args.seeds:
        cmd += ["--seeds", args.seeds]
        if args.shots:
            cmd += ["--shots", str(args.shots)]
    subprocess.run(cmd, check=True, cwd=REPO)
    scored = subprocess.run([sys.executable, str(REPO / "experiments/pure-code/score.py"), str(renders)],
                            check=True, capture_output=True, text=True, cwd=REPO)
    scores = json.loads(scored.stdout)
    for name, s in scores.items():
        label, _, seed = name.partition("@")
        row = rows[label] if not seed else rows.setdefault(name, dict(bytes=rows[label]["bytes"], seed=int(seed)))
        row.update(iou=round(100 * s["iou"], 2), delta_e=round(s["mean"], 2), below_2=round(100 * s["below_2"], 1),
                   front_delta_e=round(s["views"]["front"]["mean"], 2))
    for label, row in rows.items():
        print(f"{label:28s} {row['bytes']:7d} B  grid {row.get('resolution', '-')!s:>4}  IoU {row.get('iou')}%  "
              f"dE {row.get('delta_e')}  <2 {row.get('below_2')}%  front dE {row.get('front_delta_e')}", flush=True)
    (args.out / "numbers.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
