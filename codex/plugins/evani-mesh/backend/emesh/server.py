"""The local Evani Mesh workspace. Only loopback clients can access its files."""
from __future__ import annotations

import io
import mimetypes
import os
import re
import secrets
import shutil
import socket
import time
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from . import __version__, anim_library, code_job, config, export
from .engines.generate import Generator, QUALITY
from .jobs import ACTIVE, JobStore, Model, TaskQueue
from . import studio

MAX_IMAGE = 25 * 1024**2
MAX_GLB = 128 * 1024**2
PRODUCT = "Evani Mesh"
WEB = config.PLUGIN / "web"
SAMPLE = config.PLUGIN / "assets/scout.glb"
APP_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' blob: data:; connect-src 'self' blob:; frame-src 'self' blob:; "
           "font-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExportRequest(Body):
    format: Literal["fbx", "obj", "rigfbx", "web", "mobile"]


class RigRequest(Body):
    setup_only: bool = False


class AnimationRequest(Body):
    add: list[int] = Field(default_factory=list, max_length=32)
    remove: list[int] = Field(default_factory=list, max_length=32)


class CodeRequest(Body):
    tier: Literal["low", "standard", "high"] = "standard"
    seed: int = Field(default=0, ge=0, le=4294967295)
    refit: bool = False


def png(data: bytes) -> bytes:
    if len(data) > MAX_IMAGE:
        raise HTTPException(413, "Use images up to 25 MiB each.")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as img:
            if img.width * img.height > 32_000_000 or min(img.size) < 16:
                raise ValueError()
            rgba = ImageOps.exif_transpose(img).convert("RGBA")
            if not rgba.getchannel("A").getbbox():
                raise ValueError()
            rgba.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            rgba.save(out, format="PNG")
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(400, "Choose a readable PNG, JPG or WebP under 32 megapixels with visible content.")


def safe_file(m: Model, key: str) -> Path | None:
    if key not in m.files:
        return None
    path = (m.path / m.files[key]).resolve()
    return path if path.is_relative_to(m.path.resolve()) and path.is_file() else None


def slug(name: str):
    return re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "model"


class Workspace:
    def __init__(self, instance, secret):
        s = config.load()
        self.instance = instance
        self.secret = secret
        self.stop = lambda: None
        self.codex = bool(os.environ.get("CODEX_THREAD_ID") or os.environ.get("PLUGIN_ROOT") or os.environ.get("EVANI_MESH_CODEX"))
        self.store = JobStore(s.jobs_dir)
        self.generator = Generator()
        self.code = code_job.Runner()
        self.queue = TaskQueue(self.store, {"generate": self.generator.task}, {"generate": self.generator.cancel})
        self.cpu = TaskQueue(self.store, {"export": self.export, "rig": self.rig, "anim": self.anim,
                                          "code": self.code.task}, {"code": self.code.cancel}, name="evani-mesh-tools")
        if SAMPLE.is_file() and not self.store.get("scout"):
            folder = s.jobs_dir / "scout"
            folder.mkdir(exist_ok=True)
            out = folder / "model.glb"
            shutil.copyfile(SAMPLE, out)
            model = Model("scout", "Scout", str(folder), source="sample", created=0, state="done",
                          input="model.glb", files={"glb": out.name}, stage="Sample", progress=1.0,
                          task="import", result={"import": export.glb_info(out)})
            bundled=SAMPLE.with_name("scout-motion.glb")
            if bundled.is_file():
                rig=folder/"sample-rig.glb"
                shutil.copyfile(bundled,rig)
                model.files["rigged"]=rig.name
                model.result["rig"]={"kind":"biped","joints_from":"outline",
                                     "clips":export.glb_info(rig)["animations"]}
            self.store.models[model.id] = model
            self.store.save(model)

    def state(self):
        s = config.load()
        engines = s.available()
        return {"app": PRODUCT, "version": __version__, "instance": self.instance, "codex": self.codex,
                "engines": engines, "engine": s.engine if s.engine in engines else next(iter(engines), None),
                "precision": s.precision if "gguf" in engines else None,
                "gpu_index": s.gpu_index, "blender": s.blender.is_file(),
                "pose": (s.models_dir / "rtmpose").is_dir(),
                "library": anim_library.library(s)["ready"],
                "busy": any(m.state in ACTIVE for m in self.store.list())}

    def public(self, model):
        with self.store.lock:
            data = model.public()
            data["active_glb"] = studio.source_key(model)
            data["revision"] = studio.revision(model)
            data["settings"].pop("_task_opts", None)
            files = {k: path for k in data["files"] if (path := safe_file(model, k))}
            data["urls"] = {k: f"/api/models/{model.id}/files/{k}" for k in files}
            data["sizes"] = {k: path.stat().st_size for k, path in files.items()}
            data["queue_position"] = self.queue.position(model.id) or self.cpu.position(model.id)
            return data

    def get(self, mid, *, writable=False):
        m = self.store.get(mid)
        if not m:
            raise HTTPException(404, "No such model.")
        if writable:
            if m.state in ACTIVE:
                raise HTTPException(409, "Wait for the current task on this model.")
            if not safe_file(m, "glb"):
                raise HTTPException(400, "This job has no GLB yet.")
        return m

    def export(self, m, opts, progress):
        s = config.load()
        fmt = opts["format"]
        if fmt in ("web","mobile"):
            from .versions import build
            return build(s,m,safe_file(m,studio.source_key(m)),fmt,progress)
        source = safe_file(m, "glb")
        key = fmt
        if fmt == "obj":
            progress(.20, "Packing the OBJ, material and textures")
            out = export.glb_to_obj_zip(source, m.path / "model_obj.zip")
        else:
            progress(.20, "Exporting in Blender")
            if fmt == "rigfbx":
                source = safe_file(m, studio.source_key(m))
                if not source:
                    raise ValueError("Rig this model first.")
                if "riglib" in m.files:
                    key = "riglibfbx"
                elif "edited" in m.files:
                    key = "editfbx"
            out = export.glb_to_fbx(s.blender, source, m.path / (key + ".fbx"), s.job_log / "blender.log")
        m.files[key] = out.name
        return {"format": fmt, "bytes": out.stat().st_size}

    def rig(self, m, opts, progress):
        from .rig import NotACharacter, rig_model
        s = config.load()
        try:
            result = rig_model(s, m, opts, progress)
        except NotACharacter as exc:
            m.result["character"] = {"standing": False, "reason": str(exc)}
            raise
        m.result["character"] = {"standing": True}
        if result.get("kind")=="biped":
            from .analysis import repair_weights
            src=m.path / m.files["rigged"]
            clean=m.path / "rigged_clean.glb"
            try:
                details=repair_weights(src,clean,outline=result.get("joints_from")=="outline")
                export.glb_info(clean)
                m.files["rawrig"]=m.files["rigged"]
                m.files["rigged"]=clean.name
                result["weights_corrected"]=details
            except ValueError as exc:
                result["weights_note"]=str(exc)
        m.result["revision"]=studio.revision(m)+1
        for key in list(m.files):
            if key.startswith("clip") or key in ("riglib", "riglibfbx"):
                m.files.pop(key)
        return result

    def anim(self, m, opts, progress):
        result=anim_library.add_clips(config.load(), m, opts["add"], opts["remove"], progress)
        m.result["revision"]=studio.revision(m)+1
        return result


def create_app(instance=None, secret=None):
    state = Workspace(instance or secrets.token_hex(16), secret or secrets.token_hex(32))
    api = FastAPI(title=PRODUCT, version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    api.state.workspace = state
    studio.install(api,state,safe_file)
    from . import mix
    mix.install(api,state,safe_file)
    from . import pivots
    pivots.install(api,state,safe_file)

    @api.middleware("http")
    async def local_only(req: Request, next_response):
        host = req.headers.get("host", "")
        origin = req.headers.get("origin")
        navigation = req.method=="GET" and req.headers.get("sec-fetch-mode")=="navigate" and req.url.path in ("/","/app/")
        if (not re.fullmatch(r"127\.0\.0\.1:\d{1,5}", host) or (not navigation and origin and origin != "http://" + host)
                or not navigation and req.headers.get("sec-fetch-site", "none") not in {"none", "same-origin"}
                or req.method not in {"HEAD", "GET"} and req.headers.get("x-evani-mesh") != "1"):
            return JSONResponse({"error": "Use the local Evani Mesh page."}, 403)
        if req.method == "POST":
            try:
                length = int(req.headers.get("content-length", "-1"))
            except ValueError:
                length = -1
            if length < 0 or "transfer-encoding" in req.headers:
                return JSONResponse({"error": "A fixed request length is required."}, 411)
            if length > MAX_GLB + 1024**2:
                return JSONResponse({"error": "Upload is too large."}, 413)
        response = await next_response(req)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = APP_CSP
        if req.url.path.startswith("/api/models/") and "/files/code_" in req.url.path:
            response.headers["Content-Security-Policy"] = ("sandbox allow-scripts; default-src 'none'; "
                "script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'")
        return response

    @api.exception_handler(HTTPException)
    async def problem(_request, exc):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @api.get("/")
    def root():
        return RedirectResponse("/app/")

    @api.get("/api/health")
    def health():
        return state.state()

    @api.post("/api/shutdown")
    def shutdown(request: Request):
        if not secrets.compare_digest(request.headers.get("x-evani-admin", ""), state.secret):
            raise HTTPException(403, "Use the local launcher to stop the server.")
        if state.state()["busy"]:
            raise HTTPException(409, "Wait for active work or cancel the job first.")
        state.stop()
        return {"stopping": True}

    @api.get("/api/models")
    def models():
        return [state.public(m) for m in state.store.list()]

    @api.get("/api/models/{mid}")
    def model(mid: str):
        return state.public(state.get(mid))

    @api.post("/api/import")
    def import_glb(file: UploadFile = File(...), name: str = Form("", max_length=180)):
        data = file.file.read(MAX_GLB + 1)
        if len(data) > MAX_GLB:
            raise HTTPException(413, "Use a GLB up to 128 MiB.")
        try:
            info = export.inspect_glb(data)
            # Restore the inactive alternatives in Evani kits, exposing the
            # selected look to regular editing, exporting and rig tools.
            kit_bytes=None
            if b'"evaniKit"' in data[:16*1024**2]:
                import tempfile
                with tempfile.TemporaryDirectory(dir=state.store.root) as temp:
                    raw=Path(temp)/"kit.glb"
                    raw.write_bytes(data)
                    doc,buf=mix.open_source(raw)
                    if isinstance(doc.get("extras"),dict) and doc["extras"].get("evaniKit"):
                        kit=mix.Kit(doc,buf)
                        look=kit.plan(mix.Mix(locks=kit.locks,seed=kit.seed))[0]
                        kit_bytes=data
                        data=kit.compile(look)
                        info=export.inspect_glb(data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except (KeyError, TypeError, IndexError, AttributeError, RecursionError, OverflowError) as exc:
            raise HTTPException(400, "Malformed GLB. Use a self-contained glTF 2.0 binary.") from exc
        with state.store.lock:
            m = state.store.new_model(name or Path(file.filename or "model").stem, {}, source="import")
            m.input = m.files["glb"] = "model.glb"
            (m.path / m.input).write_bytes(data)
            m.state, m.task, m.stage, m.progress = "done", "import", "Imported", 1.0
            m.result["import"] = info
            if kit_bytes is not None:
                m.files["kit"]="editable-kit.glb"
                (m.path/m.files["kit"]).write_bytes(kit_bytes)
                m.result["mix"]={"kit":kit.name,"look":look,"count":1}
            state.store.save(m)
        return state.public(m)

    @api.post("/api/models")
    def generate(file: UploadFile = File(...), views: list[UploadFile] = File(default=[]),
                 name: str = Form("", max_length=180), quality: str = Form("fast"), engine: str = Form("auto"),
                 seed: int = Form(42, ge=0, le=2147483647), texture_size: int = Form(1024),
                 project: bool = Form(True), request_id: str = Form("")):
        current = state.state()
        if request_id:
            ticket=state.tickets.get(request_id,"image")
            engine,quality,seed=ticket["engine"],ticket["quality"],ticket["seed"]
            texture_size,project=ticket["texture_size"],ticket["project"]
            name=name or ticket["prompt"][:70]
        if engine == "auto":
            engine = current["engine"]
        if engine not in current["engines"]:
            raise HTTPException(409, "Set up an image-to-3D engine first. You can already import GLB models.")
        if len(views) > 3 or (views and engine != "existing"):
            raise HTTPException(400, "Use one image with GGUF or up to four angles with EVANI.Mesh.")
        if quality not in QUALITY or texture_size not in (1024, 2048, 4096):
            raise HTTPException(400, "Choose Fast, Standard or High and a 1024, 2048 or 4096 texture.")
        pictures = [png(f.file.read(MAX_IMAGE + 1)) for f in [file, *views]]
        settings = {"engine": engine, "quality": quality, "seed": seed,
                    "texture_size": texture_size, "project": project}
        with state.tickets.lock, state.store.lock:
            if request_id:
                state.tickets.get(request_id,"image")
            m = state.store.new_model(name or Path(file.filename or "image").stem, settings)
            for i, contents in enumerate(pictures, start=1):
                key = "input" if i == 1 else f"view{i}"
                (m.path / f"{key}.png").write_bytes(contents)
                m.files[key] = f"{key}.png"
            state.queue.submit(m, "generate")
            if request_id:
                state.tickets.finish(request_id,m)
        return state.public(m)

    @api.post("/api/models/{mid}/export")
    def export_model(mid: str, req: ExportRequest):
        with state.store.lock:
            m = state.get(mid, writable=True)
            if req.format in ("fbx","rigfbx") and not config.load().blender.is_file():
                raise HTTPException(409, "FBX needs Blender 4.5 LTS.")
            if req.format == "rigfbx" and "rigged" not in m.files and "edited" not in m.files and not m.result.get("import",{}).get("animations"):
                raise HTTPException(409, "Rig this model first.")
            state.cpu.submit(m, "export", req.model_dump())
        return state.public(m)

    @api.post("/api/models/{mid}/rig")
    def rig(mid: str, req:RigRequest|None=None):
        with state.store.lock:
            m = state.get(mid, writable=True)
            if not config.load().blender.is_file():
                raise HTTPException(409, "Rigging needs Blender 4.5 LTS.")
            if "rigged" in m.files or "edited" in m.files or m.result.get("import",{}).get("skins"):
                raise HTTPException(409, "This model is already rigged.")
            state.cpu.submit(m, "rig",req.model_dump() if req else {})
        return state.public(m)

    @api.get("/api/library")
    def library():
        return anim_library.library(config.load())

    @api.post("/api/models/{mid}/anims")
    def animate(mid: str, req: AnimationRequest):
        with state.store.lock:
            m = state.get(mid, writable=True)
            if "rigged" not in m.files:
                raise HTTPException(409, "Rig this model first.")
            if not (req.add or req.remove) or set(req.add).intersection(req.remove):
                raise HTTPException(400, "Specify which clips to add or remove.")
            state.cpu.submit(m, "anim", req.model_dump())
        return state.public(m)

    @api.post("/api/models/{mid}/code")
    def code(mid: str, req: CodeRequest):
        with state.store.lock:
            m = state.get(mid, writable=True)
            answer = code_job.ask(state.store, state.cpu, m, req.tier, req.seed, req.refit)
            if not answer["ok"]:
                raise HTTPException(answer["status"], answer["error"])
        return {**state.public(m), "queued": answer["queued"]}

    @api.post("/api/models/{mid}/cancel")
    def cancel(mid: str):
        with state.store.lock:
            m = state.get(mid)
            if m.state == "running" and m.task not in ("generate", "code"):
                raise HTTPException(409, "This export or rig has already started. Wait for it to finish.")
            q = state.queue if m.task == "generate" else state.cpu
            return {"cancel_requested": q.cancel(mid)}

    @api.get("/api/models/{mid}/files/{key}")
    def get_file(mid: str, key: str, download: int = 0):
        m = state.get(mid)
        path = safe_file(m, key)
        if not path:
            raise HTTPException(404, "No such file.")
        ext = path.suffix.lower()
        mime = {".glb": "model/gltf-binary", ".fbx": "application/octet-stream",
                ".html": "text/html", ".json": "application/json"}.get(ext) or mimetypes.guess_type(path.name)[0]
        nice = f"{slug(m.name)}-{m.files[key].replace('/', '-')}"
        return FileResponse(path, filename=nice if download else None, media_type=mime)

    @api.get("/assets/cube.svg")
    def cube():
        return FileResponse(config.PLUGIN / "assets/cube.svg", media_type="image/svg+xml")

    api.mount("/app", StaticFiles(directory=WEB, html=True), name="web")
    return api


def serve():
    settings = config.load()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind(("127.0.0.1", settings.port))
    except OSError:
        sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    api = create_app()
    state = api.state.workspace
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port, log_level="warning",
                                           access_log=False, proxy_headers=False, ws="none"))
    state.stop = lambda: setattr(server, "should_exit", True)
    record = settings.home / "server.json"
    config.save_json(record, {"port": port, "instance": state.instance, "secret": state.secret, "pid": os.getpid()})
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
        if config.read_json(record).get("instance") == state.instance:
            record.unlink(missing_ok=True)
