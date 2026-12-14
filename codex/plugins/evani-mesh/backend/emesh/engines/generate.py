"""Adapters for the pinned GGUF runtime and a separately installed EVANI.Mesh worker."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import config, export
from ..setup_gpu import verified

QUALITY = {"fast": (512, 8), "standard": (1024, 12), "high": (1536, 12)}
STAGES = [
    (0.04, "Isolating the subject"), (0.12, "Reading the image"), (0.20, "Finding the shape"),
    (0.33, "Refining the surface"), (0.55, "Building the mesh"),
    (0.70, "Painting the textures"), (0.88, "Baking PBR materials"),
]


def gguf_args(s: config.Settings, settings: dict) -> list[str]:
    resolution, steps = QUALITY[settings["quality"]]
    args = [str(s.runtime), "--image", "input.png", "--output", "model.glb", "--models", str(s.weights),
            "--gpu", str(s.gpu_index), "--require-gpu", "--res", str(resolution), "--steps", str(steps),
            "--seed", str(settings["seed"]), "--atlas", str(settings["texture_size"]),
            "--webp", "off", "--dump-bg"]
    # F16 KV also works on M1, where BF16 KV is unavailable.
    if s.backend == "metal":
        args += ["--fa-fast"]
    return args


def gguf_env(backend: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRELLIS_")}
    if backend == "rocm":
        env["GGML_CUDA_DISABLE_GRAPHS"] = "1"
    return env


def native_env(root: Path) -> dict:
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "EMESH_ALLOW_NETWORK"):
        env.pop(key, None)
    env.update(HF_HOME=str(config.native_models(root) / "hf"), HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
               HF_HUB_DISABLE_SYMLINKS_WARNING="1", GRADIO_ANALYTICS_ENABLED="False", DO_NOT_TRACK="1")
    return env


class Cancelled(RuntimeError):
    pass


class Generator:
    """One bounded job per process. No GPU reservations survive an idle queue."""
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.cancelled = False
        self.checked = {}

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.process and self.process.poll() is None:
                self.process.kill()

    def _run(self, cmd, cwd, env, log, on_line, command=None, timeout=3600):
        with self.lock:
            if self.cancelled:
                raise Cancelled("Cancelled")
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, encoding="utf-8", errors="replace", text=True,
                                    stdin=subprocess.PIPE if command else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=config.NO_WINDOW)
            self.process = proc
        timer = threading.Timer(timeout, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            if command:
                proc.stdin.write(json.dumps(command) + '\n{"cmd":"quit"}\n')
                proc.stdin.close()
            tail = []
            for line in proc.stdout:
                log.write(line)
                log.flush()
                if not self.cancelled:
                    on_line(line)
                if line.strip():
                    tail = (tail + [line.strip()])[-5:]
            code = proc.wait()
            if self.cancelled:
                raise Cancelled("Cancelled")
            if code:
                detail = " ".join(tail)[-370:]
                if not timer.is_alive():
                    detail = "The engine exceeded its time limit."
                raise RuntimeError(f"3D engine stopped ({code}). {detail}")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            with self.lock:
                self.process = None

    def _gguf(self, s, m, progress, log):
        if not s.gguf_ready:
            raise RuntimeError("The GGUF runtime or weights are missing. Run GPU setup.")
        progress(0.01, "Checking the local model")
        for name, spec in config.weight_specs(s.precision).items():
            if self.cancelled:
                raise Cancelled()
            path = s.weights / name
            st = path.stat()
            key = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
            if self.checked.get(path) != key:
                if not verified(path, spec):
                    raise ValueError(f"{name} did not match the pinned weights. Run verify for details.")
                self.checked[path] = key

        def watch(line):
            match = re.match(r"\[([1-7])/[67]\]", line)
            if match:
                progress(*STAGES[int(match[1]) - 1])
        self._run(gguf_args(s, m.settings), m.path, gguf_env(s.backend), log, watch)
        result = {"backend": s.backend, "precision": s.precision,
                  "grid": QUALITY[m.settings["quality"]][0], "views": 1}
        if (m.path / "model_cutout.png").is_file():
            (m.path / "model_cutout.png").replace(m.path / "prepared.png")
        if m.settings.get("project", True) and (m.path / "prepared.png").is_file():
            progress(.94, "Projecting image details")
            def projected(line):
                if line.startswith("@@"):
                    result["projection"] = json.loads(line[2:])
            env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                       PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
            env.pop("PYTHONPATH", None)
            try:
                self._run([sys.executable, "-m", "emesh.projection", str(m.path / "prepared.png"),
                           str(m.path / "model.glb")], config.PLUGIN / "backend", env, log, projected, timeout=600)
            except Cancelled:
                raise
            except (RuntimeError, ValueError) as error:
                result["projection"] = {"applied":False, "reason":str(error)}
        return result

    def _existing(self, s, m, progress, log):
        root = s.existing
        if not s.native_ready:
            raise RuntimeError("The configured EVANI.Mesh installation is missing.")
        args = [str(config.native_python(root)), "-u", str(config.native_worker(root)),
                str(root / "vendor/trellis2"), "microsoft/TRELLIS.2-4B"]
        command = {**m.settings, "cmd": "generate", "image": str(m.path / m.input),
                   "views": [str(m.path / m.files[k]) for k in ("view2", "view3", "view4") if k in m.files],
                   "out_dir": str(m.path)}
        answer = {}

        def watch(line):
            if line.startswith("@@"):
                data = json.loads(line[2:])
                event = data.get("event")
                if event == "progress":
                    progress(0.94 * float(data["p"]), data["stage"])
                elif event == "error":
                    raise RuntimeError(data.get("error", "EVANI.Mesh generation failed."))
                elif event == "done":
                    answer.update(data)

        self._run(args, config.native_models(root), native_env(root), log, watch, command)
        if not answer or not (m.path / "model.glb").is_file():
            raise RuntimeError("EVANI.Mesh produced no model.")
        details = {k: answer[k] for k in ("views", "grid", "pipeline", "kernels", "peak_vram_mb", "offline") if k in answer}
        details["backend"] = s.available()["existing"].lower()
        if (m.settings.get("project", True) and (m.path / "prepared.png").is_file()
                and (root / "backend/emesh/projection.py").is_file()):
            progress(.95, "Projecting image details")
            def result(line):
                if line.startswith("@@"):
                    details["projection"] = json.loads(line[2:])
            try:
                self._run([args[0], "-m", "emesh.projection", str(m.path / "prepared.png"), str(m.path / "model.glb")],
                          root / "backend", native_env(root), log, result, timeout=600)
            except Cancelled:
                raise
            except (ValueError, RuntimeError) as error:
                details["projection"] = {"applied": False, "reason": str(error)}
        return details

    def task(self, m, opts, progress):
        s = config.load()
        with self.lock:
            self.cancelled = False
        start = time.monotonic()
        s.job_log.mkdir(parents=True, exist_ok=True)
        with (s.job_log / f"{m.id}.log").open("a", encoding="utf-8") as log:
            if m.settings["engine"] == "existing":
                details = self._existing(s, m, progress, log)
            else:
                details = self._gguf(s, m, progress, log)
        if self.cancelled:
            raise Cancelled()
        progress(.98, "Checking the GLB")
        output = m.path / "model.glb"
        details["glb"] = export.glb_info(output)
        if not details["glb"]["meshes"]:
            raise ValueError("The engine returned an empty mesh.")
        m.files["glb"] = output.name
        for key, name in (("ply", "model.ply"), ("base", "model_base.png")):
            if (m.path / name).is_file():
                m.files[key] = name
        if (m.path / "prepared.png").is_file():
            m.files["prepared"] = "prepared.png"
        return {**details, "seconds": round(time.monotonic() - start, 1)}
