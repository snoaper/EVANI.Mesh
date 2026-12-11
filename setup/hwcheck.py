"""Can this PC run E.Mesh? Runs before setup installs anything (emesh.cmd calls it with any Python the PC has).

  python setup/hwcheck.py [--models-dir D:\\x] [--json]

Exit code 0: it can (setup carries on). Exit code 3: it can't; the message says what is missing and nothing
has been installed or downloaded. Uses the standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from emesh import hardware  # noqa: E402

CANT_RUN = 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models-dir", help="where the model weights will go (its drive needs the room)")
    ap.add_argument("--json", action="store_true", help="print the reading and verdict as JSON")
    ap.add_argument("--python", action="store_true", help="print only the Python version the install uses")
    args, _ = ap.parse_known_args(argv)
    models_dir = Path(args.models_dir) if args.models_dir else None
    if models_dir is None:
        try:
            from emesh import config
            models_dir = config.load().models_dir
        except Exception:  # noqa: BLE001 - a broken local config must not hide the hardware answer
            models_dir = REPO / "models"
    reading = hardware.read(models_dir)
    verdict = hardware.check(reading)
    if args.python:
        print(verdict.python)
        return 0
    if args.json:
        print(json.dumps({"reading": {**reading.__dict__, "cards": [c.__dict__ for c in reading.cards]},
                          "verdict": verdict.as_dict()}, indent=1))
    else:
        print(verdict.message())
    return 0 if verdict.ok else CANT_RUN


if __name__ == "__main__":
    sys.exit(main())
