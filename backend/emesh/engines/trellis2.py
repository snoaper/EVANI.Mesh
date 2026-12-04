"""Runs TRELLIS.2 in its own worker process (trellis2_worker.py) and talks to it over JSON lines.

The worker keeps the weights in memory between jobs and is stopped after IDLE_SECONDS without work,
so the shared PC gets its memory back. It starts at below-normal priority, offline.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import config
from . import Cancelled, ProgressFn

IDLE_SECONDS = 600
WORKER = Path(__file__).with_name("trellis2_worker.py")
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Trellis2Engine:
    name = "trellis2"

    def __init__(self, settings: config.Settings):
        self.settings = settings
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.last_used = 0.0
        self.cancelled = False
        self.log_path = settings.outputs_dir / "logs" / "trellis2-worker.log"
        self._idle_thread = threading.Thread(target=self._idle_watch, daemon=True)
        self._idle_thread.start()

    # ---------------------------------------------------------------- process
    def _start(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(config.offline_env(self.settings))
        env["PYTHONUNBUFFERED"] = "1"
        env["OMP_NUM_THREADS"] = env.get("OMP_NUM_THREADS", "4")
        log = open(self.log_path, "a", encoding="utf-8", errors="replace")
        log.write(f"\n===== worker start {time.ctime()} =====\n")
        log.flush()
        self.proc = subprocess.Popen(
            [sys.executable, "-u", str(WORKER), str(self.settings.trellis_dir), config.TRELLIS2_HF_REPO],
            cwd=str(self.settings.models_dir),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=BELOW_NORMAL | NO_WINDOW,
        )
        self._log = log
        first = self._read()
        if first.get("event") != "ready":
            raise RuntimeError(f"The TRELLIS.2 worker did not start: {first}")

    def _read(self) -> dict:
        assert self.proc and self.proc.stdout
        while True:
            line = self.proc.stdout.readline()
            if not line:
                code = self.proc.poll()
                raise RuntimeError(f"The TRELLIS.2 worker stopped (exit code {code}); see {self.log_path}")
            if line.startswith("@@"):
                return json.loads(line[2:])

    def _send(self, obj: dict) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _stop(self) -> None:
        proc, self.proc = self.proc, None
        if not proc:
            return
        try:
            if proc.poll() is None:
                try:
                    proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    proc.stdin.flush()
                    proc.wait(timeout=20)
                except Exception:  # noqa: BLE001
                    pass
            if proc.poll() is None:
                proc.kill()  # our own child, by its handle
                proc.wait(timeout=20)
        finally:
            try:
                self._log.close()
            except Exception:  # noqa: BLE001
                pass

    def _idle_watch(self) -> None:
        while True:
            time.sleep(15)
            if self.proc and not self.lock.locked() and time.time() - self.last_used > IDLE_SECONDS:
                with self.lock:
                    if time.time() - self.last_used > IDLE_SECONDS:
                        self._stop()

    # ---------------------------------------------------------------- engine API
    def generate(self, image: str, out_dir: str, settings: dict, progress: ProgressFn,
                 views: list[str] | None = None) -> dict:
        with self.lock:
            self.cancelled = False
            self.last_used = time.time()
            progress(0.0, "Starting the model")
            self._start()
            self._send({
                "cmd": "generate", "image": image, "views": list(views or []), "out_dir": out_dir,
                "seed": int(settings.get("seed", 1)),
                "quality": settings.get("quality", "standard"),
                "texture_size": int(settings.get("texture_size", 2048)),
                "decimation": int(settings.get("decimation") or 0),  # 0: the quality's own default
            })
            try:
                while True:
                    msg = self._read()
                    ev = msg.get("event")
                    if ev == "progress":
                        progress(float(msg.get("p", 0)), str(msg.get("stage", "")))
                    elif ev == "done":
                        self.last_used = time.time()
                        return msg
                    elif ev == "error":
                        raise RuntimeError(msg.get("error", "generation failed"))
            except RuntimeError:
                if self.cancelled:
                    raise Cancelled()
                raise
            finally:
                self.last_used = time.time()

    def cancel(self) -> None:
        """Stops a running generation by ending the worker; the next job starts a fresh one."""
        self.cancelled = True
        proc = self.proc
        if proc and proc.poll() is None:
            proc.kill()

    def shutdown(self) -> None:
        with self.lock:
            self._stop()

    def status(self) -> dict:
        return {"engine": self.name, "loaded": bool(self.proc and self.proc.poll() is None)}
