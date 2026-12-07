"""The E.Mesh tab's mailbox: how the tab inside Evani.App reaches this server.

Evani.App's custom tabs are sandboxed: they may not call a server on this computer, but they may read
the open project's files and copy a project file into their own folder, .evani/tabs/emesh/. So:

  tab -> server   The tab copies a picture (or, for commands, any file of the model) into
                  <project>/.evani/tabs/emesh/requests/ under a name that carries the request:
                      <request id>~<command>~key=value~key=value.<ext>
                  commands: gen (the file is the picture), rig, exp, cancel, del, hello,
                  anim (j=<model>, a=<library clip ids, '.'-separated>, r=<ids to take out>),
                  code (j=<model>, t=<low|standard|high>, s=<seed>, r=1 to fit again): Convert to code
                  Several pictures of one object: the tab first copies each extra picture as
                      <request id>~view~i=<2..4>.<ext>
                  then the gen request with ~v=<how many extra>; the server waits for them, then moves
                  them into the model as view2, view3, view4. Unclaimed view files go after VIEW_TTL.
  server -> tab   The server writes <project>/.evani/tabs/emesh/status.json (its heartbeat, the answers
                  to requests and that project's models with their file paths), and keeps each model's
                  files in <project>/.evani/tabs/emesh/models/<id>/. Files bigger than the tab may read in
                  one go are also split into parts the tab joins again.

Projects are found under the configured project roots (EMESH_PROJECT_ROOTS) once their tab folder exists.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

from . import code_job
from .jobs import JobStore, Model, TaskQueue, _replace

TAB_ID = "emesh"
TAB_DIR = Path(".evani") / "tabs" / TAB_ID
MODEL_DIR = TAB_DIR / "models"
CATALOG = "saved-models.json"
PART_BYTES = 6 * 1024 * 1024        # the tab reads files of up to 8 MB; parts stay well under
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
REQ_RE = re.compile(r"^(?P<id>[A-Za-z0-9_-]{4,40})~(?P<cmd>[a-z]{2,8})(?P<rest>(~[a-z]{1,8}=[A-Za-z0-9_.-]{0,120})*)(?P<ext>\.[A-Za-z0-9]{1,5})$")
QUALITIES = {"fast", "standard", "high"}
MAX_VIEWS = 4          # pictures of one object per model
VIEW_WAIT = 60.0       # a gen request waits this long for its extra pictures to arrive
VIEW_TTL = 600.0       # extra pictures nobody asked for are removed after this
TEXTURES = {1024, 2048, 4096}


def parse_request(name: str) -> dict | None:
    m = REQ_RE.match(name)
    if not m:
        return None
    params = {}
    for part in m.group("rest").split("~")[1:]:
        k, _, v = part.partition("=")
        params[k] = v
    return {"id": m.group("id"), "cmd": m.group("cmd"), "params": params, "ext": m.group("ext").lower()}


def b64name(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def unb64name(value: str) -> str:
    try:
        pad = "=" * (-len(value) % 4)
        return base64.urlsafe_b64decode(value + pad).decode("utf-8", errors="replace")
    except (ValueError, TypeError):
        return ""


_PARTS_CACHE: dict[tuple, list[str]] = {}


def split_parts(path: Path, folder: Path | None = None) -> list[str]:
    """Split a large file into pieces that fit through the tab's file bridge."""
    st = path.stat()
    size = st.st_size
    if size <= PART_BYTES:
        return [path.name]
    folder = folder or path.parent
    key = (str(path), str(folder), st.st_mtime_ns, size)
    if key in _PARTS_CACHE:
        return _PARTS_CACHE[key]
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    with open(path, "rb") as f:
        i = 0
        while True:
            chunk = f.read(PART_BYTES)
            if not chunk:
                break
            part = folder / f"{path.name}.part{i:03d}"
            # Compare the bytes, not only the size: a file made again (Rig again, a colour match) keeps its
            # full-size parts the same size, and a stale part would hand the tab a mix of old and new.
            if not part.exists() or part.stat().st_size != len(chunk) or part.read_bytes() != chunk:
                part.write_bytes(chunk)
            names.append(part.name)
            i += 1
    # Parts left over from a longer earlier version.
    while (extra := folder / f"{path.name}.part{i:03d}").exists():
        extra.unlink()
        i += 1
    _PARTS_CACHE[key] = names
    return names


def read_catalog(project: Path) -> dict:
    try:
        catalog = json.loads((project / TAB_DIR / CATALOG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return catalog if isinstance(catalog, dict) else {}


def discover_project_models(store: JobStore, project: Path, extra_roots: list[str]) -> None:
    extras = extra_roots if isinstance(extra_roots, list) else []
    for rel in (MODEL_DIR, Path("outputs/jobs"), *extras):
        if not isinstance(rel, (str, Path)):
            continue
        folder = project / rel
        if _inside(folder, project):
            store.discover(folder, project / MODEL_DIR)


def model_entry(m: Model, project: Path, queue_position: int = 0) -> dict:
    d = m.public()
    files = {}
    for kind, name in m.files.items():
        if not isinstance(name, str):
            continue
        path = (m.path / name).resolve()
        if not _inside(path, m.path) or not path.is_file():
            continue
        st = path.stat()
        parts = [path]
        if st.st_size > PART_BYTES and (m.state not in ("queued", "running")
                                       or kind == "input" or kind.startswith("view")):
            parts = tab_parts(m, path, st, project)
        files[kind] = {"name": name, "path": path.relative_to(project).as_posix(), "size": st.st_size,
                       "parts": [part.relative_to(project).as_posix() for part in parts]}
    d.update(files=files, has_model="glb" in files, queue_position=queue_position)
    return d


def tab_parts(model: Model, path: Path, st, project: Path) -> list[Path]:
    # Older servers split files in the job folder. Reuse those pieces when the source has
    # not changed. Put new pieces in the tab's cache so indexing leaves job folders alone.
    parts = []
    for i, offset in enumerate(range(0, st.st_size, PART_BYTES)):
        part = path.with_name(f"{path.name}.part{i:03d}")
        try:
            info = part.stat()
            if (info.st_size != min(PART_BYTES, st.st_size - offset)
                    or info.st_mtime_ns < st.st_mtime_ns or part.is_symlink()):
                break
        except OSError:
            break
        parts.append(part)
    else:
        return parts
    if model.path.parent == project / MODEL_DIR:
        cache = model.path / ".parts"
    else:
        cache = project / TAB_DIR / "model-parts" / model.id
    cache /= path.parent.relative_to(model.path)
    return [cache / name for name in split_parts(path, cache)]


class TabBridge:
    def __init__(self, store: JobStore, tasks: TaskQueue, roots: list[Path], server_info, interval: float = 1.0,
                 anim_queue: TaskQueue | None = None, library=None, home: Path | None = None, on_stop=None):
        self.store = store
        self.tasks = tasks
        self.anim_queue = anim_queue      # library animations are fitted on this queue (the CPU one)
        self.library = library            # callable -> the animation library list (animlib.json in the tab)
        self.library_written: dict[str, tuple] = {}
        self.roots = [Path(r).resolve() for r in roots]
        self.home = home
        self.on_stop = on_stop              # callable: stops the whole server (the tab's Stop E.Mesh)
        self.server_info = server_info      # callable -> dict
        self.interval = interval
        self.projects: dict[str, Path] = {}  # folder key -> project path
        self.catalog_at: dict[str, float] = {}
        self.answers: dict[str, dict] = {}   # project key -> {request id: answer}
        self.dirty: set[str] = set()
        self.last_scan = 0.0
        self.last_beat = 0.0
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        store.listeners.append(self._on_model)
        self.thread = threading.Thread(target=self._loop, name="emesh-tab-bridge", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_flag.set()

    # ---------------------------------------------------------------- discovery
    def scan_projects(self) -> None:
        found = {_key(self.home): self.home} if self.home else {}
        for root in self.roots:
            try:
                for tab in root.glob(f"*/{TAB_DIR.as_posix()}"):
                    if tab.is_dir():
                        project = tab.parents[2]
                        found[_key(project)] = project
            except OSError:
                continue
        for key, project in found.items():
            catalog = read_catalog(project)
            discover_project_models(self.store, project, catalog.get("roots") or [])
            self.catalog_at[key] = catalog.get("at", 0)
        with self.lock:
            for k, p in found.items():
                if k not in self.projects:
                    self.projects[k] = p
                    self.dirty.add(k)
            for k in list(self.projects):
                if k not in found:
                    del self.projects[k]
                    self.catalog_at.pop(k, None)

    def add_project(self, project: Path) -> None:
        tab = Path(project) / TAB_DIR
        (tab / "requests").mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.projects[_key(project)] = Path(project)
            self.dirty.add(_key(project))

    # ---------------------------------------------------------------- loop
    def _loop(self) -> None:
        while not self.stop_flag.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self.stop_flag.wait(self.interval)

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        if now - self.last_scan > 5:
            self.last_scan = now
            self.scan_projects()
        for key, project in list(self.projects.items()):
            self._read_requests(key, project, now)
        beat = now - self.last_beat > 3
        if beat:
            self.last_beat = now
        with self.lock:
            keys = set(self.projects) if beat else set(self.dirty)
            self.dirty.clear()
        for key in keys:
            project = self.projects.get(key)
            if project:
                self.write_status(key, project)

    # ---------------------------------------------------------------- requests
    def _read_requests(self, key: str, project: Path, now: float) -> None:
        folder = project / TAB_DIR / "requests"
        try:
            files = list(folder.iterdir())
        except OSError:
            return
        for f in files:
            try:
                if not f.is_file() or now - f.stat().st_mtime < 0.6:
                    continue  # may still be copying
            except OSError:
                continue
            req = parse_request(f.name)
            if not req:
                _unlink(f)
                continue
            if req["cmd"] == "view":  # waits for its gen request (see handle)
                try:
                    if now - f.stat().st_mtime > VIEW_TTL:
                        _unlink(f)
                except OSError:
                    pass
                continue
            try:
                answer = self.handle(project, req, f, now)
                if answer is None:
                    continue  # still waiting for its extra pictures
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                answer = {"ok": False, "error": str(e)[:300]}
            answer["at"] = time.time()
            answer["cmd"] = req["cmd"]
            if f.exists():
                _unlink(f)
            with self.lock:
                bucket = self.answers.setdefault(key, {})
                bucket[req["id"]] = answer
                for old in sorted(bucket, key=lambda r: bucket[r]["at"])[:-60]:
                    del bucket[old]
                self.dirty.add(key)

    def handle(self, project: Path, req: dict, file: Path, now: float | None = None) -> dict | None:
        cmd, p = req["cmd"], req["params"]
        if cmd == "hello":
            return {"ok": True}
        if cmd == "stop":
            if not self.on_stop:
                return {"ok": False, "error": "This server can't be stopped from the tab."}
            self.on_stop()
            return {"ok": True, "stopping": True}
        if cmd == "gen":
            if req["ext"] not in IMAGE_EXT:
                return {"ok": False, "error": "That file is not a PNG, JPG or WebP picture."}
            extra = int(p["v"]) if p.get("v", "").isdigit() else 0
            if extra > MAX_VIEWS - 1:
                return {"ok": False, "error": f"Use at most {MAX_VIEWS} pictures of one object."}
            views = []
            for k in range(2, extra + 2):
                hits = [x for x in file.parent.glob(f"{req['id']}~view~i={k}.*")
                        if x.suffix.lower() in IMAGE_EXT and (now or time.time()) - x.stat().st_mtime >= 0.6]
                if not hits:
                    if (now or time.time()) - file.stat().st_mtime < VIEW_WAIT:
                        return None
                    return {"ok": False, "error": "Not all the pictures arrived. Please try again."}
                views.append(hits[0])
            settings = {
                "quality": p.get("q") if p.get("q") in QUALITIES else "standard",
                "seed": int(p["s"]) if p.get("s", "").isdigit() else 1,
                "texture_size": int(p["t"]) if p.get("t", "").isdigit() and int(p["t"]) in TEXTURES else 2048,
                "prompt": unb64name(p.get("p", "")),
            }
            if views:
                settings["views"] = 1 + len(views)
            name = unb64name(p.get("n", "")) or settings["prompt"] or "Picture"
            m = self.store.new_model(name, settings, source="tab:" + project.name,
                                     base_dir=project / MODEL_DIR, input_ext=req["ext"], request=req["id"])
            shutil.move(str(file), str(m.path / m.input))
            m.files["input"] = m.input
            for k, v in enumerate(views, start=2):
                shutil.move(str(v), str(m.path / f"view{k}{v.suffix.lower()}"))
                m.files[f"view{k}"] = f"view{k}{v.suffix.lower()}"
            self.store.save(m)
            self.tasks.submit(m, "generate")
            return {"ok": True, "model": m.id}
        mid = p.get("j", "")
        m = self.store.get(mid)
        if not m or not _inside(m.path, project):
            return {"ok": False, "error": "That model is not in this project."}
        if cmd == "rig":
            if "glb" not in m.files:
                return {"ok": False, "error": "Make the 3D model first."}
            self.tasks.submit(m, "rig", {"preset": p.get("a", "humanoid")})
            return {"ok": True, "model": m.id}
        if cmd == "exp":
            fmt = p.get("f", "fbx")
            if fmt not in {"fbx", "obj", "rigfbx"}:
                return {"ok": False, "error": "Unknown format."}
            self.tasks.submit(m, "export", {"format": fmt})
            return {"ok": True, "model": m.id}
        if cmd == "anim":
            if "rigged" not in m.files:
                return {"ok": False, "error": "Rig the model first."}
            if m.state in ("queued", "running"):
                return {"ok": False, "error": "This model is busy; try again when it is done."}
            if self.anim_queue is None:
                return {"ok": False, "error": "The animation library is not available."}
            ids = lambda v: [int(x) for x in v.split(".") if x.isdigit()][:20]
            add, remove = ids(p.get("a", "")), ids(p.get("r", ""))
            if not add and not remove:
                return {"ok": False, "error": "Pick an animation."}
            self.anim_queue.submit(m, "anim", {"add": add, "remove": remove})
            return {"ok": True, "model": m.id}
        if cmd == "code":
            answer = code_job.ask(self.store, self.anim_queue, m, p.get("t") or code_job.DEFAULT_TIER, p.get("s", "0"),
                                  refit=p.get("r") == "1")
            if not answer["ok"]:
                return {"ok": False, "error": answer["error"]}
            return {"ok": True, "model": m.id, "queued": answer["queued"]}
        if cmd == "cancel":
            q = self.anim_queue if self.anim_queue and m.task in self.anim_queue.tasks else self.tasks
            return {"ok": q.cancel(m.id), "model": m.id}
        if cmd == "del":
            ok = self.store.delete(m.id, project / MODEL_DIR)
            with self.lock:
                self.dirty.add(_key(project))
            return {"ok": ok, "model": m.id, **({} if ok else {"error": "It is still being made."})}
        return {"ok": False, "error": f"Unknown request {cmd}."}

    # ---------------------------------------------------------------- status
    def _on_model(self, m: Model) -> None:
        with self.lock:
            for key, project in self.projects.items():
                if _inside(m.path, project):
                    self.dirty.add(key)

    def final_status(self) -> None:
        """The last status.json for every project, saying the server stopped (the tab shows Start at once)."""
        self.stop_flag.set()
        with self.lock:
            projects = dict(self.projects)
        for key, project in projects.items():
            self.write_status(key, project, {"state": "stopped", "stopped_at": time.time(), "alive_at": 0})

    def write_status(self, key: str, project: Path, server_extra: dict | None = None) -> None:
        tab = project / TAB_DIR
        try:
            tab.mkdir(parents=True, exist_ok=True)
            ignore = tab / ".gitignore"
            if not ignore.exists():
                ignore.write_text("# E.Mesh tab files: generated models, never for git\n*\n", encoding="utf-8")
        except OSError:
            return
        self.write_library(key, tab)
        models = [model_entry(m, project, self.tasks.position(m.id) or
                              (self.anim_queue.position(m.id) if self.anim_queue else 0))
                  for m in self.store.list() if _inside(m.path, project)]
        with self.lock:
            answers = dict(self.answers.get(key, {}))
        status = {
            "server": {**self.server_info(), "alive_at": time.time(), **(server_extra or {})},
            "project": project.name,
            "requests": answers,
            "models": models,
            "catalog_at": self.catalog_at.get(key, 0),
        }
        tmp = tab / "status.json.tmp"
        try:
            tmp.write_text(json.dumps(status), encoding="utf-8")
            _replace(tmp, tab / "status.json")
        except OSError:
            pass

    def write_library(self, key: str, tab: Path) -> None:
        """The animation library's list for the tab (animlib.json), written again only when it changed."""
        if not self.library:
            return
        try:
            lib = self.library()
            stamp = (lib.get("ready"), lib.get("total"), len(json.dumps(lib)))
            if self.library_written.get(key) == stamp and (tab / "animlib.json").exists():
                return
            _write_json(tab / "animlib.json", lib)
            self.library_written[key] = stamp
        except (OSError, ValueError):
            pass


def _write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    _replace(tmp, path)


def _key(p: Path) -> str:
    return str(Path(p).resolve()).lower()


def _inside(path: Path, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def _unlink(f: Path) -> None:
    for _ in range(5):
        try:
            f.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.1)
