"""Job history and the one-at-a-time task queue.

A *model* is one entry in the history: the picture it came from and every file made for it
(model.glb, rigged.glb, model.fbx, model_obj.zip ...). A *task* is one piece of heavy work on a model
(generate, rig, export). Tasks run one after another on a single worker thread, so the graphics card
only ever has one job; the web page and Codex read progress from the model's fields.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

TaskFn = Callable[["Model", dict, Callable[[float, str], None]], dict]

ACTIVE = ("queued", "running")


@dataclass
class Model:
    id: str
    name: str
    dir: str
    source: str = "web"          # web, sample or import
    created: float = field(default_factory=time.time)
    input: str = "input.png"
    settings: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)   # kind -> file name in dir
    task: str = "generate"       # the latest task
    state: str = "queued"        # of the latest task: queued | running | done | failed | cancelled
    progress: float = 0.0
    stage: str = "Waiting for the graphics card"
    error: str | None = None
    started: float | None = None
    finished: float | None = None
    result: dict = field(default_factory=dict)

    @property
    def path(self) -> Path:
        return Path(self.dir)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("dir", None)
        d["has_model"] = "glb" in self.files
        return d


class JobStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.models: dict[str, Model] = {}
        self.lock = threading.RLock()
        self._load()

    # ---------------------------------------------------------------- persistence
    def _load(self) -> None:
        for folder in self.root.iterdir():
            try:
                if folder.resolve().parent != self.root or not (folder / "job.json").is_file():
                    continue
                m = read_job(folder)
                if m.state in ACTIVE:
                    m.state, m.error, m.stage = "failed", "Evani Mesh closed while this job was active. Start it again.", "Stopped"
                    self.save(m)
                self.models[m.id] = m
            except (OSError, ValueError, TypeError):
                continue


    def save(self, m: Model) -> None:
        with self.lock:
            m.path.mkdir(parents=True, exist_ok=True)
            tmp = m.path / "job.json.tmp"
            tmp.write_text(json.dumps(asdict(m), indent=1), encoding="utf-8")
            _replace(tmp, m.path / "job.json")

    # ---------------------------------------------------------------- models
    def new_model(self, name: str, settings: dict, source: str = "web") -> Model:
        mid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        folder = self.root / mid
        folder.mkdir(parents=True, exist_ok=False)
        m = Model(id=mid, name=short_name(name) or "Untitled", dir=str(folder), source=source, settings=settings)
        with self.lock:
            self.models[mid] = m
        self.save(m)
        return m


    def get(self, mid: str) -> Model | None:
        return self.models.get(mid)

    def list(self, source: str | None = None) -> list[Model]:
        with self.lock:
            items = [m for m in self.models.values() if source is None or m.source == source]
        return sorted(items, key=lambda m: m.created, reverse=True)


def read_job(folder: Path) -> Model:
    data = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("id") != folder.name
            or not isinstance(data.get("files", {}), dict)):
        raise ValueError("Invalid job metadata")
    for path in [data.get("input", "input.png"), *data.get("files", {}).values()]:
        if not isinstance(path, str) or not (folder / path).resolve().is_relative_to(folder.resolve()):
            raise ValueError("Invalid job file")
    known = {k: v for k, v in data.items() if k in Model.__dataclass_fields__}
    known["dir"] = str(folder.resolve())
    return Model(**known)


class TaskQueue:
    """One worker thread: generate, rig and export tasks run strictly one at a time."""

    def __init__(self, store: JobStore, tasks: dict[str, TaskFn], cancel_hooks: dict[str, Callable[[], None]] | None = None,
                 name: str = "emesh-gpu-queue", prepare: Callable[[Model], None] | None = None):
        self.store = store
        self.tasks = tasks
        self.cancel_hooks = cancel_hooks or {}
        self.q: queue.Queue = queue.Queue()
        self.current: tuple[str, str] | None = None
        self.cancelled: set[str] = set()
        self.waiting_words = "Waiting for the graphics card" if name == "emesh-gpu-queue" else "Waiting"
        self.prepare = prepare
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def submit(self, model: Model, task: str, opts: dict | None = None) -> None:
        if task not in self.tasks:
            raise ValueError(f"unknown task {task}")
        if self.prepare:
            self.prepare(model)
        model.task, model.state, model.progress = task, "queued", 0.0
        model.stage, model.error = self.waiting_words, None
        model.settings["_task_opts"] = opts or {}
        self.cancelled.discard(model.id)
        self.store.save(model)
        token = uuid.uuid4().hex
        model._token = token
        self.q.put((model.id, task, opts or {}, token))

    def position(self, mid: str) -> int:
        with self.q.mutex:
            waiting = [x[0] for x in self.q.queue if (m := self.store.get(x[0]))
                       and m.state == "queued" and getattr(m, "_token", None) == x[3]]
        return waiting.index(mid) + 1 if mid in waiting else 0

    def cancel(self, mid: str) -> bool:
        m = self.store.get(mid)
        if not m or m.state not in ACTIVE:
            return False
        self.cancelled.add(mid)
        if self.current and self.current[0] == mid:
            hook = self.cancel_hooks.get(self.current[1])
            if hook:
                hook()
        else:
            m.state, m.stage = "cancelled", "Cancelled"
            m.finished = time.time()
            self.store.save(m)
        return True

    def busy(self) -> bool:
        return self.current is not None or not self.q.empty()

    def _run(self) -> None:
        while True:
            mid, task, opts, token = self.q.get()
            m = self.store.get(mid)
            if not m or getattr(m, "_token", None) != token:
                continue
            if not m or mid in self.cancelled or m.state != "queued":
                self.cancelled.discard(mid)
                continue
            self.current = (mid, task)
            m.state, m.started, m.progress, m.stage = "running", time.time(), 0.0, "Starting"
            self.store.save(m)
            last_save = [0.0]

            def progress(p: float, stage: str, m=m) -> None:
                m.progress, m.stage = max(0.0, min(1.0, p)), stage or m.stage
                if time.time() - last_save[0] > 0.5:
                    last_save[0] = time.time()
                    self.store.save(m)

            try:
                result = self.tasks[task](m, opts, progress) or {}
                if task in ("rig","anim"):
                    m.files.pop("web",None)
                    m.files.pop("mobile",None)
                m.result[task] = result
                if mid in self.cancelled:
                    m.state, m.stage = "cancelled", "Cancelled"
                else:
                    m.state, m.progress, m.stage = "done", 1.0, "Done"
            except Exception as e:  # noqa: BLE001
                if mid in self.cancelled or type(e).__name__ == "Cancelled":
                    m.state, m.stage, m.error = "cancelled", "Cancelled", None
                else:
                    traceback.print_exc()
                    m.state, m.stage, m.error = "failed", "Failed", _plain_error(e)
            finally:
                m.finished = time.time()
                m.settings.pop("_task_opts", None)
                self.cancelled.discard(mid)
                self.current = None
                self.store.save(m)


def short_name(text: str, limit: int = 80) -> str:
    """A model name of at most `limit` characters: a longer one is cut at a word boundary and ends with "…"."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    at = max(cut.rfind(" "), cut.rfind("-"), cut.rfind("_"))
    if at > len(cut) * 0.6:
        cut = cut[:at]
    return cut.rstrip(" -_") + "…"


def _plain_error(e: Exception) -> str:
    text = str(e) or type(e).__name__
    if "out of memory" in text.lower():
        return "The graphics card ran out of memory. Close other programs that use it, or pick Fast quality, and try again."
    return text[:500]


def _replace(src: Path, dst: Path) -> None:
    for i in range(20):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.replace(src, dst)
