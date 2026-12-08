"""E.Mesh local server: the web page, the HTTP API and the Evani tab's mailbox, on 127.0.0.1 only.

  emesh            (emesh.cmd start)  ->  http://127.0.0.1:8931
  python -m emesh.server --engine mock --port 8932   (a stand-in engine for tests, no graphics card)
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, anim_library, code_job, config, export, gpu, hardware, launcher
from .engines import make as make_engine
from .jobs import ACTIVE, JobStore, Model, TaskQueue
from .tab_bridge import IMAGE_EXT, MODEL_DIR, TabBridge, _write_json, discover_project_models, model_entry, read_catalog

WEB_DIR = config.REPO / "web"
MAX_VIEWS = 4   # pictures of one object per model (trellis2_multi.MAX_VIEWS)
MAX_UPLOAD = 25 * 1024 * 1024


class RigRequest(BaseModel):
    preset: str = "humanoid"


class AnimRequest(BaseModel):
    add: list[int] = []      # library clips to fit to this model and add to its animated downloads
    remove: list[int] = []   # picked clips to take out of them again


class ExportRequest(BaseModel):
    format: str = "fbx"


class CodeRequest(BaseModel):
    tier: str = code_job.DEFAULT_TIER   # low, standard or high
    seed: int = 0                       # the variant the program opens with; 0 is the model itself
    refit: bool = False                 # fit again even when this tier's program is already there


class InboxRequest(BaseModel):
    name: str
    views: list[str] = []      # more inbox pictures of the same object, other angles (up to 3)
    quality: str = "standard"
    seed: int = 1
    texture_size: int = 2048


class App:
    def __init__(self, settings: config.Settings, engine_name: str | None = None):
        self.settings = settings
        self.engine_name = engine_name or settings.engine
        self.engine = make_engine(self.engine_name, settings)
        self.project = (settings.project_dir or settings.outputs_dir).resolve()
        self.store = JobStore(settings.jobs_dir, model_root=self.project / MODEL_DIR)
        discover_project_models(self.store, self.project, read_catalog(self.project).get("roots"))
        for m in self.store.list():
            if m.state == "queued":
                self.prepare_model(m)
        self.store.listeners.append(self.save_viewer_record)
        self.queue = TaskQueue(self.store, {
            "generate": self.task_generate,
            "rig": self.task_rig,
            "export": self.task_export,
        }, cancel_hooks={"generate": self.engine.cancel}, prepare=self.prepare_model)
        # Library animations are fitted in Blender on the CPU, and "Convert to code" fits on the CPU too:
        # their own queue, so neither waits behind a model being made on the graphics card.
        self.code = code_job.Runner(settings)
        self.cpu_queue = TaskQueue(self.store, {"anim": self.task_anim, "code": self.code.task},
                                   cancel_hooks={"code": self.code.cancel}, name="emesh-cpu-queue",
                                   prepare=self.prepare_model)
        self.bridge = TabBridge(self.store, self.queue, settings.project_roots, self.info,
                                anim_queue=self.cpu_queue, library=lambda: anim_library.library(settings), home=self.project,
                                on_stop=self.stop_server)
        self._gpu_cache = (0.0, {})
        self._hardware: dict | None = None
        self.stopping = False

    def stop_server(self, delay: float = 0.2) -> None:
        """Stops E.Mesh at once (the tab's Stop, or POST /api/shutdown); running jobs end with it.

        The tab is told first (status.json says stopped), then everything this server started (the TRELLIS.2
        worker on the graphics card, Blender, the converter) is ended by PID, then the server itself."""
        if self.stopping:
            return
        self.stopping = True

        def run() -> None:
            time.sleep(delay)  # lets the answer to the request reach the tab
            try:
                launcher.mark_stopped(self.settings, "stopped", self.settings.port)
                launcher.clear_server_record(self.settings)
                self.bridge.final_status()
            finally:
                launcher.kill_tree(os.getpid(), include_root=False, wait=3)
                os._exit(0)

        threading.Thread(target=run, name="emesh-stop", daemon=True).start()

    def model_project(self, m: Model) -> Path:
        if m.path.parent.parts[-3:] == MODEL_DIR.parts[-3:]:
            return m.path.parents[4]
        bridge = getattr(self, "bridge", None)
        projects = list(bridge.projects.values()) if bridge else []
        containing = [p for p in projects if m.path.is_relative_to(p)]
        return max(containing, key=lambda p: len(p.parts), default=self.project)

    def prepare_model(self, m: Model) -> None:
        self.store.copy_for_work(m, self.model_project(m) / MODEL_DIR)

    def save_viewer_record(self, m: Model) -> None:
        project = self.model_project(m)
        if m.path.parent == project / MODEL_DIR and m.state not in ACTIVE and "glb" in m.files:
            _write_json(m.path / "viewer.json", model_entry(m, project))

    # ---------------------------------------------------------------- info
    def gpu_info(self) -> dict:
        at, info = self._gpu_cache
        if time.time() - at > 30:
            info = gpu.summary()
            self._gpu_cache = (time.time(), info)
        return info

    def hardware(self) -> dict:
        """The hardware verdict (hardware_spec.json), worked out once: the tab page shows it."""
        if self._hardware is None:
            v = hardware.check_this_pc(self.settings.models_dir)
            self._hardware = {"ok": v.ok, "problems": v.problems, "card": v.card, "checks": v.checks,
                              "tier": v.tier["words"] if v.tier else None, "summary": v.summary,
                              "vendor": v.vendor, "makes_models": v.makes_models, "note": v.note}
        return self._hardware

    def info(self) -> dict:
        g = self.gpu_info()
        card = g["cards"][0] if g.get("cards") else None
        return {
            "version": __version__,
            "engine": self.engine_name,
            "model": "TRELLIS.2-4B" if self.engine_name == "trellis2" else self.engine_name,
            "engine_loaded": self.engine.status().get("loaded", False),
            "gpu": card["name"] if card else None,
            "vram_total_mb": card["vram_total_mb"] if card else None,
            "vram_free_mb": card["vram_free_mb"] if card else None,
            "blender": self.settings.blender.exists(),
            "busy": self.queue.busy(),
            "anim_library": anim_library.library(self.settings)["ready"],
            "queued": self.queue.q.qsize(),
            "quality_default": self.settings.quality_default,
            "hardware": self.hardware(),
            "url": f"http://127.0.0.1:{self.settings.port}/",
            "pid": os.getpid(),
            "state": "stopping" if self.stopping else "running",
        }

    # ---------------------------------------------------------------- tasks
    def task_generate(self, m: Model, opts: dict, progress) -> dict:
        views = [str(m.path / v) for v in view_files(m)]
        result = self.engine.generate(str(m.path / m.input), str(m.path), m.settings, progress, views=views)
        glb = Path(result["glb"])
        m.files["glb"] = glb.name
        if (m.path / "prepared.png").exists():
            m.files["prepared"] = "prepared.png"
        surface = {"applied": False, "reason": "switched off (EMESH_COLOUR_MATCH=0)"}
        if self.settings.colour_match and self.engine_name != "mock":
            progress(0.99, "Painting the picture onto the model")
            surface = self.project_picture(m.path / "prepared.png", [glb])
        info = export.glb_info(glb)
        stats = export.mesh_stats(glb)
        progress(0.995, "Checking whether it is a character")
        self.check_character(m)
        return {"seconds": result.get("seconds"), "peak_vram_mb": result.get("peak_vram_mb"), "glb": info, "mesh": stats,
                "views": result.get("views", 1 + len(views)), "grid": result.get("grid"),
                "projection": surface,
                "offline": result.get("offline"), "network_blocked": result.get("network_blocked", [])}

    def project_picture(self, picture: Path, glbs: list[Path]) -> dict:
        """Paint the picture onto the parts of the model it shows (projection.py), in its own short process:
        it needs the graphics card for 10-20 s and its memory is given back as soon as it ends."""
        import json
        import os
        import subprocess
        env = os.environ.copy()
        env.update(config.offline_env(self.settings))
        env["PYTHONUNBUFFERED"] = "1"
        cmd = [sys.executable, "-m", "emesh.projection", str(picture), *[str(g) for g in glbs]]
        try:
            r = subprocess.run(cmd, cwd=str(Path(__file__).resolve().parents[1]), env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=600,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"applied": False, "reason": f"skipped: {e}"}
        for line in reversed(r.stdout.splitlines()):
            if line.startswith("@@"):
                try:
                    return json.loads(line[2:])
                except ValueError:
                    break
        tail = (r.stderr or "").strip().splitlines()[-1:] or ["no answer"]
        return {"applied": False, "reason": f"skipped: {tail[0][:200]}"}

    def task_rig(self, m: Model, opts: dict, progress) -> dict:
        from .rig import NotACharacter, rig_model
        picks = anim_library.picked(m)  # library clips picked earlier were fitted to the old skeleton
        try:
            result = rig_model(self.settings, m, opts, progress)
            if picks:
                try:
                    anim_library.add_clips(self.settings, m, picks, [],
                                           lambda p, s: progress(0.95 + 0.05 * p, "Fitting the picked library animations again"))
                except Exception as e:  # noqa: BLE001  the new rig stands; the old picks are dropped, not left stale
                    for aid in picks:
                        m.files.pop(f"clip{aid}", None)
                    anim_library.rebuild(self.settings, m)
                    result["library_note"] = f"Picked library animations were taken out: {e}"[:300]
        except NotACharacter as e:  # not a failure: the page shows a calm note and greys the button out
            m.result["character"] = {"standing": False, "reason": str(e)}
            return {"refused": str(e)}
        m.result["character"] = {"standing": True, "reason": None}
        return result

    def task_anim(self, m: Model, opts: dict, progress) -> dict:
        return anim_library.add_clips(self.settings, m, [int(x) for x in opts.get("add", [])],
                                      [int(x) for x in opts.get("remove", [])], progress)

    def check_character(self, m: Model) -> None:
        """Is the model a standing character? Saved as result.character, so the page can grey out
        "Rig and animate" for things rigging would refuse (a crate, a plate of food). On the CPU, about 10-20 s.
        Without Blender or on any error it says nothing, and the button stays as it was."""
        if not self.settings.blender.exists() or not m.files.get("glb"):
            return
        try:
            from .rig import assess
            a = assess(self.settings, m)
            m.result["character"] = {"standing": a["standing"], "reason": a["reason"]}
        except Exception as e:  # noqa: BLE001
            print(f"E.Mesh: character check skipped for {m.id}: {e}", flush=True)

    def backfill_characters(self) -> None:
        """Models made before the character check get it once, one at a time, in the background."""
        for m in list(self.store.list()):
            settled = m.state in ("done", "failed", "cancelled") and self.queue.current is None
            if (settled and m.path.parent == self.model_project(m) / MODEL_DIR and m.files.get("glb")
                    and not m.files.get("rigged") and "character" not in m.result):
                self.check_character(m)
                if "character" in m.result:
                    self.store.save(m)

    def task_export(self, m: Model, opts: dict, progress) -> dict:
        fmt = opts.get("format", "fbx")
        log = self.settings.outputs_dir / "logs" / "blender.log"
        if fmt == "obj":
            progress(0.2, "Writing OBJ with its textures")
            out = export.glb_to_obj_zip(m.path / m.files["glb"], m.path / "model_obj.zip")
            m.files["obj"] = out.name
        elif fmt == "fbx":
            progress(0.2, "Writing FBX in Blender")
            out = export.glb_to_fbx(self.settings.blender, m.path / m.files["glb"], m.path / "model.fbx", log)
            m.files["fbx"] = out.name
        elif fmt == "rigfbx" and "riglib" in m.files:
            # with library animations picked: the FBX of the animated GLB that holds them (a new file)
            progress(0.2, "Writing the animated FBX with its library animations in Blender")
            out = export.glb_to_fbx(self.settings.blender, m.path / m.files["riglib"], m.path / anim_library.LIB_FBX, log)
            m.files["riglibfbx"] = out.name
        elif fmt == "rigfbx":
            if "rigged" not in m.files:
                raise RuntimeError("Rig the model first.")
            progress(0.2, "Writing the animated FBX in Blender")
            out = export.glb_to_fbx(self.settings.blender, m.path / m.files["rigged"], m.path / "rigged.fbx", log)
            m.files["rigfbx"] = out.name
        else:
            raise RuntimeError(f"Unknown format {fmt}")
        return {"format": fmt, "bytes": out.stat().st_size}

    # ---------------------------------------------------------------- helpers
    def public(self, m: Model) -> dict:
        d = m.public()
        d["urls"] = {k: f"/api/models/{m.id}/files/{v}" for k, v in m.files.items() if (m.path / v).exists()}
        d["sizes"] = {k: (m.path / v).stat().st_size for k, v in m.files.items() if (m.path / v).exists()}
        d["queue_position"] = self.queue.position(m.id) or self.cpu_queue.position(m.id)
        return d

    def model_or_404(self, mid: str) -> Model:
        m = self.store.get(mid)
        if not m:
            raise HTTPException(404, "No such model")
        return m


def create_app(settings: config.Settings | None = None, engine: str | None = None, bridge: bool = True) -> FastAPI:
    settings = settings or config.load()
    state = App(settings, engine)
    @asynccontextmanager
    async def lifespan(_app):
        if bridge:
            state.bridge.start()
        yield
        state.bridge.stop()
        state.engine.shutdown()

    api = FastAPI(title="E.Mesh", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    api.state.emesh = state

    @api.get("/")
    def index():
        return RedirectResponse("/app/")

    @api.get("/api/health")
    def health():
        return state.info()

    @api.post("/api/shutdown")
    def shutdown(x_emesh: str | None = Header(default=None)):
        # Another web page can't send this header without a CORS check this server never passes.
        if x_emesh != "stop":
            raise HTTPException(403, "Stop needs the X-EMesh: stop header.")
        state.stop_server()
        return {"ok": True, "pid": os.getpid()}

    @api.get("/api/models")
    def list_models():
        return [state.public(m) for m in state.store.list()]

    @api.get("/api/models/{mid}")
    def get_model(mid: str):
        return state.public(state.model_or_404(mid))

    @api.post("/api/models")
    async def create_model(file: UploadFile = File(...), views: list[UploadFile] = File(default=[]),
                           name: str = Form(""), quality: str = Form("standard"),
                           seed: int = Form(1), texture_size: int = Form(2048)):
        if len(views) > MAX_VIEWS - 1:
            raise HTTPException(400, f"Use at most {MAX_VIEWS} pictures of one object.")
        pictures = []
        for up in [file, *views]:
            ext = Path(up.filename or "x.png").suffix.lower()
            if ext not in IMAGE_EXT:
                raise HTTPException(400, "Please give PNG, JPG or WebP pictures.")
            data = await up.read()
            if len(data) > MAX_UPLOAD:
                raise HTTPException(400, "That picture is over 25 MB.")
            _check_image(data)
            pictures.append((ext, data))
        m = state.store.new_model(name or Path(file.filename or "Picture").stem,
                                  _settings(quality, seed, texture_size, len(pictures)), input_ext=pictures[0][0])
        (m.path / m.input).write_bytes(pictures[0][1])
        m.files["input"] = m.input
        for i, (ext, data) in enumerate(pictures[1:], start=2):
            (m.path / f"view{i}{ext}").write_bytes(data)
            m.files[f"view{i}"] = f"view{i}{ext}"
        state.store.save(m)
        state.queue.submit(m, "generate")
        return state.public(m)

    @api.get("/api/inbox")
    def inbox():
        folder = settings.inbox_dir
        items = [p for p in folder.glob("*") if p.suffix.lower() in IMAGE_EXT] if folder.exists() else []
        items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return [{"name": p.name, "size": p.stat().st_size, "url": f"/api/inbox/{p.name}"} for p in items[:200]]

    @api.get("/api/inbox/{name}")
    def inbox_file(name: str):
        p = (settings.inbox_dir / name).resolve()
        if p.parent != settings.inbox_dir.resolve() or not p.exists():
            raise HTTPException(404, "No such picture")
        return FileResponse(p)

    @api.post("/api/inbox/generate")
    def inbox_generate(req: InboxRequest):
        if len(req.views) > MAX_VIEWS - 1:
            raise HTTPException(400, f"Use at most {MAX_VIEWS} pictures of one object.")
        found = []
        for name in [req.name, *req.views]:
            p = (settings.inbox_dir / name).resolve()
            if p.parent != settings.inbox_dir.resolve() or not p.exists() or p.suffix.lower() not in IMAGE_EXT:
                raise HTTPException(404, "No such picture in the inbox")
            found.append(p)
        p = found[0]
        m = state.store.new_model(p.stem, _settings(req.quality, req.seed, req.texture_size, len(found)),
                                  input_ext=p.suffix.lower())
        shutil.copyfile(p, m.path / m.input)
        m.files["input"] = m.input
        for i, extra in enumerate(found[1:], start=2):
            shutil.copyfile(extra, m.path / f"view{i}{extra.suffix.lower()}")
            m.files[f"view{i}"] = f"view{i}{extra.suffix.lower()}"
        state.store.save(m)
        state.queue.submit(m, "generate")
        return state.public(m)

    @api.post("/api/models/{mid}/rig")
    def rig(mid: str, req: RigRequest):
        m = state.model_or_404(mid)
        if "glb" not in m.files:
            raise HTTPException(400, "Make the 3D model first.")
        if m.state in ("queued", "running"):
            raise HTTPException(409, "This model is busy.")
        state.queue.submit(m, "rig", {"preset": req.preset})
        return state.public(m)

    @api.get("/api/animlib")
    def animlib():
        return anim_library.library(settings)

    @api.post("/api/models/{mid}/anims")
    def anims(mid: str, req: AnimRequest):
        m = state.model_or_404(mid)
        if "rigged" not in m.files:
            raise HTTPException(400, "Rig the model first.")
        if m.state in ("queued", "running"):
            raise HTTPException(409, "This model is busy.")
        if not req.add and not req.remove:
            raise HTTPException(400, "Pick an animation.")
        for aid in req.add:
            if not anim_library.find_clip(settings, aid):
                raise HTTPException(404, "That animation is not in the library.")
        state.cpu_queue.submit(m, "anim", {"add": req.add[:20], "remove": req.remove})
        return state.public(m)

    @api.post("/api/models/{mid}/code")
    def code(mid: str, req: CodeRequest):
        """Convert to code: fit this tier's program (a job on the CPU queue), or, when it is already
        there, just open it on another seed (done at once)."""
        m = state.model_or_404(mid)
        answer = code_job.ask(state.store, state.cpu_queue, m, req.tier, req.seed, req.refit)
        if not answer["ok"]:
            raise HTTPException(answer["status"], answer["error"])
        return {**state.public(m), "queued": answer["queued"]}

    @api.post("/api/models/{mid}/export")
    def export_model(mid: str, req: ExportRequest):
        m = state.model_or_404(mid)
        if req.format not in ("fbx", "obj", "rigfbx"):
            raise HTTPException(400, "Unknown format")
        if "glb" not in m.files:
            raise HTTPException(400, "Make the 3D model first.")
        if m.state in ("queued", "running"):
            raise HTTPException(409, "This model is busy.")
        state.queue.submit(m, "export", {"format": req.format})
        return state.public(m)

    @api.post("/api/models/{mid}/cancel")
    def cancel(mid: str):
        m = state.model_or_404(mid)
        q = state.cpu_queue if m.task in state.cpu_queue.tasks else state.queue
        return {"ok": q.cancel(m.id)}

    @api.delete("/api/models/{mid}")
    def delete(mid: str):
        m = state.model_or_404(mid)
        if not state.store.delete(m.id, state.model_project(m) / MODEL_DIR):
            raise HTTPException(409, "It is still being made.")
        return {"ok": True}

    @api.get("/api/models/{mid}/files/{name:path}")  # :path: fitted library clips sit in anims/
    def model_file(mid: str, name: str, download: int = 0):
        m = state.model_or_404(mid)
        if name not in m.files.values():
            raise HTTPException(404, "No such file")
        p = m.path / name
        if not p.exists():
            raise HTTPException(404, "No such file")
        nice = f"{_slug(m.name)}-{name}"
        nice = nice.replace("/", "-")
        return FileResponse(p, filename=nice if download else None,
                            media_type="model/gltf-binary" if name.endswith(".glb") else None)

    @api.middleware("http")
    async def _no_stale_page(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/app", "/api")):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @api.exception_handler(HTTPException)
    async def _http_error(_, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    api.mount("/app", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return api


def _settings(quality: str, seed: int, texture_size: int, views: int = 1) -> dict:
    out = {
        "quality": quality if quality in ("fast", "standard", "high") else "standard",
        "seed": max(0, int(seed)),
        "texture_size": texture_size if texture_size in (1024, 2048, 4096) else 2048,
    }
    if views > 1:
        out["views"] = views
    return out


def view_files(m: Model) -> list[str]:
    """The extra pictures of a several-picture model (files view2, view3, view4), in order."""
    return [m.files[k] for k in sorted(m.files) if k.startswith("view") and k[4:].isdigit()]


def _check_image(data: bytes) -> None:
    import io

    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "That file could not be read as a picture.")


def _slug(text: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-")
    while "--" in keep:
        keep = keep.replace("--", "-")
    return keep[:40] or "model"


def main() -> None:
    ap = argparse.ArgumentParser(description="E.Mesh local server")
    ap.add_argument("--port", type=int)
    ap.add_argument("--engine", help="trellis2 (default from setup) or mock")
    ap.add_argument("--no-bridge", action="store_true", help="don't serve the Evani tab's mailbox")
    args = ap.parse_args()
    settings = config.load()
    if args.port:
        settings.port = args.port
    if args.engine != "mock":
        verdict = hardware.check_this_pc(settings.models_dir)
        if not verdict.ok:  # E.Mesh is only offered on PCs that can run it (hardware_spec.json)
            print(verdict.message().replace("Nothing was installed or downloaded.", "The server was not started."), flush=True)
            sys.exit(3)
    if (settings.engine == "none" or not config.read_local().get("setup_done")) and args.engine != "mock":
        print("E.Mesh: setup has not finished on this PC; run 'emesh setup' first (or --engine mock to try the page).")
    import uvicorn
    app = create_app(settings, args.engine, bridge=not args.no_bridge)
    if args.engine != "mock":
        threading.Thread(target=app.state.emesh.backfill_characters, name="emesh-character-check", daemon=True).start()
    print(f"E.Mesh is running: http://127.0.0.1:{settings.port}/  (press Ctrl+C to stop)", flush=True)
    threading.current_thread().name = "emesh-main"
    launcher.write_server_record(settings, settings.port)  # how stop and status find this server, however it started
    try:
        uvicorn.run(app, host="127.0.0.1", port=settings.port, log_level="warning")
    finally:
        launcher.clear_server_record(settings)
        launcher.mark_stopped(settings, "stopped", settings.port)


if __name__ == "__main__":
    main()
