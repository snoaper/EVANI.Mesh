""""Convert to code" as a job of the E.Mesh server: a finished model becomes one small HTML program
(emesh.codegen) saved beside it as code/<tier>.html, with its report in code/<tier>.json.

The fit runs in its own short process on the processor (no graphics card, no network, no tokens), so the
server stays light and a cancel can simply end it. Only the seed changing is no job at all: the saved
program is opened on the other seed in place (codegen.emit.with_seed), in a few milliseconds.

This module imports nothing heavy: the server and the tab's mailbox both use it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

TIERS = ("low", "standard", "high")     # the same names as codegen.tiers.TIERS (a test keeps them in step)
DEFAULT_TIER = "standard"
MAX_SEED = 0xFFFFFFFF
THREADS = "4"                            # numpy's worker threads in the fitting process


def file_key(tier: str) -> str:
    return f"code_{tier}"


def file_name(tier: str) -> str:
    return f"code/{tier}.html"


def report_name(tier: str) -> str:
    return f"code/{tier}.json"


def clean_seed(value) -> int:
    try:
        seed = int(value)
    except (TypeError, ValueError):
        return 0
    return seed if 0 <= seed <= MAX_SEED else 0


def summary(report: dict, seconds: float | None = None) -> dict:
    """What the page shows of a conversion's report (the full one stays in code/<tier>.json)."""
    parts = report.get("parts") or {}
    out = {"bytes": report.get("bytes"), "budget": report.get("budget"), "seed": report.get("seed", 0),
           "resolution": report.get("resolution"), "grid": report.get("grid"), "vertices": report.get("vertices"),
           "detail_bytes": report.get("detail_bytes", 0), "varies": bool(report.get("varies")),
           "parts": parts.get("parts"), "pairs": parts.get("pairs"), "at": time.time()}
    if seconds is not None:
        out["seconds"] = round(seconds, 1)
    return out


def reseed(m, tier: str, seed: int) -> dict:
    """Open the saved program of `tier` on another seed, without fitting again. Returns its summary."""
    from .codegen import emit   # numpy only
    path = m.path / file_name(tier)
    text = path.read_text(encoding="utf-8")
    emit.write(path, emit.with_seed(text, seed))
    done = dict((m.result.get("code") or {}).get(tier) or {})
    done.update(seed=int(seed), bytes=path.stat().st_size)
    code = dict(m.result.get("code") or {})
    code[tier] = done
    code["last"] = tier
    m.result["code"] = code
    return done


def ask(store, queue, m, tier: str, seed, refit: bool = False) -> dict:
    """A request to convert `m` at `tier`, opening on `seed`: from the HTTP API or the tab's mailbox.

    Returns {"ok": True, "queued": bool} or {"ok": False, "error": words, "status": http code}.
    """
    if tier not in TIERS:
        return {"ok": False, "error": "Unknown quality: use low, standard or high.", "status": 400}
    if "glb" not in m.files or not (m.path / m.files["glb"]).is_file():
        return {"ok": False, "error": "Make the 3D model first.", "status": 400}
    if m.state in ("queued", "running"):
        return {"ok": False, "error": "This model is busy; try again when it is done.", "status": 409}
    if queue is None or "code" not in queue.tasks:
        return {"ok": False, "error": "Convert to code is not available on this server.", "status": 400}
    seed = clean_seed(seed)
    have = m.files.get(file_key(tier)) == file_name(tier) and (m.path / file_name(tier)).is_file()
    if have and not refit:
        try:
            reseed(m, tier, seed)
            store.save(m)
            return {"ok": True, "queued": False}
        except (OSError, ValueError):
            pass    # the saved program can't be read any more: fit it again
    queue.submit(m, "code", {"tier": tier, "seed": seed})
    return {"ok": True, "queued": True}


class Runner:
    """Runs conversions one at a time (the server's CPU queue calls task()); cancel() ends the one running."""

    def __init__(self, settings=None):
        self.settings = settings
        self.process: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def cancel(self) -> None:
        with self.lock:
            process = self.process
        if process and process.poll() is None:
            process.kill()      # our own child, by its handle

    def task(self, m, opts: dict, progress) -> dict:
        tier = opts.get("tier") if opts.get("tier") in TIERS else DEFAULT_TIER
        seed = clean_seed(opts.get("seed", 0))
        source = m.path / m.files["glb"]
        out, report_file = m.path / file_name(tier), m.path / report_name(tier)
        work = out.with_name(out.name + ".new")     # the last good program stays until the new one is whole
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "emesh.codegen", str(source), str(work), "--tier", tier, "--seed", str(seed),
               "--title", (m.name or "Procedural model")[:80]]
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("PYTHONPATH", None)
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            env.setdefault(name, THREADS)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        started = time.time()
        progress(0.01, "Starting the converter")
        process = subprocess.Popen(cmd, cwd=str(Path(__file__).resolve().parents[1]), env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                   creationflags=flags)
        with self.lock:
            self.process = process
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.extend(process.stderr.readlines()), daemon=True)
        reader.start()
        report = None
        try:
            for line in process.stdout:
                if line.startswith("@@P "):
                    _, share, words = line.rstrip("\n").split(" ", 2)
                    try:
                        progress(min(.99, float(share)), words)
                    except ValueError:
                        pass
                elif line.startswith("@@R "):
                    try:
                        report = json.loads(line[4:])
                    except ValueError:
                        report = None
            code = process.wait()
        finally:
            with self.lock:
                self.process = None
            if process.poll() is None:
                process.kill()
            reader.join(timeout=5)
        if code != 0 or report is None or not work.is_file():
            try:
                work.unlink()
            except OSError:
                pass
            tail = [line.strip() for line in errors if line.strip()][-1:] or ["the converter stopped"]
            raise RuntimeError(f"Converting to code failed: {tail[0][:300]}")
        os.replace(work, out)
        report_file.write_text(json.dumps(report, indent=1), encoding="utf-8")
        m.files[file_key(tier)] = file_name(tier)
        m.files[file_key(tier) + "_report"] = report_name(tier)
        code_results = dict(m.result.get("code") or {})
        code_results[tier] = summary(report, time.time() - started)
        code_results["last"] = tier
        return code_results      # the queue saves it as result.code
