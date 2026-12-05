"""Job history and the one-at-a-time task queue.

A *model* is one entry in the history: the picture it came from and every file made for it
(model.glb, rigged.glb, model.fbx, model_obj.zip ...). A *task* is one piece of heavy work on a model
(generate, rig, export). Tasks run one after another on a single worker thread, so the graphics card
only ever has one job; the web page and the Evani tab read progress from the model's fields.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import tempfile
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
    source: str = "web"          # "web" or "tab:<project folder>"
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
    request: str | None = None   # the tab request that made it

    @property
    def path(self) -> Path:
        return Path(self.dir)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("dir", None)
        d["has_model"] = "glb" in self.files
        return d


class JobStore:
    def __init__(self, root: Path, model_root: Path | None = None):
        self.root = Path(root).resolve()
        self.model_root = model_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_file = self.root / "index.json"
        self.models: dict[str, Model] = {}
        self.lock = threading.RLock()
        self.listeners: list[Callable[[Model], None]] = []
        self._load()

    # ---------------------------------------------------------------- persistence
    def _load(self) -> None:
        try:
            dirs = json.loads(self.index_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            dirs = []
        for d in dirs:
            try:
                folder = Path(d)
                if self.model_root:
                    if (self.model_root / (".removed-" + folder.name)).exists():
                        continue
                    saved = self.model_root / folder.name
                    if (saved / "job.json").is_file():
                        folder = saved
                m = read_job(folder)
                if m.state == "running":
                    m.state, m.error, m.stage = "failed", "E.Mesh was closed while this ran.", "Stopped"
                self.models[m.id] = m
            except (OSError, ValueError, TypeError):
                continue

    def discover(self, folder: Path, removed: Path | None = None) -> None:
        """Recover saved models from a project's job folders, without replacing live jobs."""
        for job in folder.glob("*/job.json"):
            with self.lock:
                if job.parent.name in self.models or (removed and (removed / (".removed-" + job.parent.name)).exists()):
                    continue
                try:
                    if not job.resolve().is_relative_to(folder.resolve()):
                        continue
                    model = read_job(job.parent)
                    mesh = model.path / model.files.get("glb", "")
                    if (model.state not in ACTIVE and model.id == job.parent.name
                            and mesh.resolve().is_relative_to(model.path.resolve()) and mesh.is_file()):
                        self.models[model.id] = model
                except (OSError, ValueError, TypeError):
                    continue

    def save(self, m: Model) -> None:
        with self.lock:
            m.path.mkdir(parents=True, exist_ok=True)
            tmp = m.path / "job.json.tmp"
            tmp.write_text(json.dumps(asdict(m), indent=1), encoding="utf-8")
            _replace(tmp, m.path / "job.json")
            idx = self.index_file.with_suffix(".tmp")
            idx.write_text(json.dumps([x.dir for x in self.models.values()]), encoding="utf-8")
            _replace(idx, self.index_file)
        for fn in list(self.listeners):
            try:
                fn(m)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ---------------------------------------------------------------- models
    def new_model(self, name: str, settings: dict, source: str = "web", base_dir: Path | None = None,
                  input_ext: str = ".png", request: str | None = None) -> Model:
        mid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        folder = (base_dir or self.model_root or self.root) / mid
        folder.mkdir(parents=True, exist_ok=True)
        m = Model(id=mid, name=short_name(name) or "Untitled", dir=str(folder), source=source,
                  input="input" + input_ext, settings=settings, request=request)
        with self.lock:
            self.models[mid] = m
        self.save(m)
        return m

    def copy_for_work(self, m: Model, folder: Path) -> None:
        """Publish a complete working copy before a new task writes to a historical job."""
        target = folder / m.id
        with self.lock:
            if target == m.path:
                return
            folder.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                with tempfile.TemporaryDirectory(prefix=".copy-", dir=folder) as temp:
                    work = Path(temp) / m.id
                    work.mkdir()
                    for entry in [m.input, *m.files.values()]:
                        if not isinstance(entry, str):
                            continue
                        name = Path(entry)
                        if name.is_absolute() or ".." in name.parts:
                            continue
                        src = m.path / name
                        if src.resolve().is_relative_to(m.path.resolve()) and src.is_file():
                            dst = work / name
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(src, dst)
                    shutil.copyfile(m.path / "job.json", work / "job.json")
                    work.rename(target)
            m.dir = str(target)

    def get(self, mid: str) -> Model | None:
        return self.models.get(mid)

    def list(self, source: str | None = None) -> list[Model]:
        with self.lock:
            items = [m for m in self.models.values() if source is None or m.source == source]
        return sorted(items, key=lambda m: m.created, reverse=True)

    def delete(self, mid: str, model_root: Path | None = None) -> bool:
        with self.lock:
            m = self.models.get(mid)
            if not m or m.state in ACTIVE:
                return False
            if model_root:
                model_root.mkdir(parents=True, exist_ok=True)
                (model_root / (".removed-" + mid)).touch()
            if not model_root or m.path.parent == model_root:
                shutil.rmtree(m.path, ignore_errors=True)
            del self.models[mid]
            idx = self.index_file.with_suffix(".tmp")
            idx.write_text(json.dumps([x.dir for x in self.models.values()]), encoding="utf-8")
            _replace(idx, self.index_file)
        return True


def read_job(folder: Path) -> Model:
    data = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("id") != folder.name
            or not isinstance(data.get("files", {}), dict)):
        raise ValueError("Invalid job metadata")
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
        # Tasks that were waiting when E.Mesh last closed are queued again.
        for m in sorted(store.models.values(), key=lambda m: m.created):
            if m.state == "queued" and m.task in self.tasks:  # each queue takes back only its own kinds
                self.q.put((m.id, m.task, m.settings.get("_task_opts", {})))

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
        self.q.put((model.id, task, opts or {}))

    def position(self, mid: str) -> int:
        waiting = [x[0] for x in list(self.q.queue)]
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
            mid, task, opts = self.q.get()
            m = self.store.get(mid)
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
                m.result[task] = result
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
