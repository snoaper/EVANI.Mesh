"""Versioned motion edits, diagnostics and the local half of the Codex handoff."""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import config, export
from .jobs import ACTIVE

NUMBER = Annotated[float, Field(allow_inf_nan=False)]
Key = tuple[NUMBER, NUMBER, NUMBER, NUMBER]
Node = Annotated[int, Field(ge=0, le=1_000_000)]
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,60}$")]
Ticket = Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]


class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")


class Track(Strict):
    bone: Node | Annotated[str,Field(min_length=1,max_length=140)]
    space: Literal["model","local"] = "model"
    keys: list[Key] = Field(min_length=1,max_length=300)


class Keyframe(Strict):
    node: Node
    frame: int = Field(ge=0,le=3600)
    rotation: Key
    blend: int = Field(default=8,ge=0,le=3600)
    owner: Node | None = None
    mode: Literal["rotate","move","pin","translate"] | None = None
    scope: Literal["clip","from","range","nearby"] | None = None
    start: int | None = Field(default=None,ge=0,le=3600)
    stop: int | None = Field(default=None,ge=0,le=3600)
    tip: Node | None = None
    upper: Key | None = None
    translation: tuple[NUMBER, NUMBER, NUMBER] | None = None


class Timing(Strict):
    node: Node
    shift: int = Field(default=0,ge=-3600,le=3600)
    points: list[tuple[int, NUMBER]] = Field(default_factory=list,max_length=3600)


class Clip(Strict):
    name: str = Field(min_length=1,max_length=72)
    source: str | int | None = None
    seconds: NUMBER | None = None
    tracks: list[Track] = Field(default_factory=list,max_length=128)
    keys: list[Keyframe] = Field(default_factory=list,max_length=5000)
    timing: list[Timing] = Field(default_factory=list,max_length=512)
    travel: list[Key] = Field(default_factory=list,max_length=300)
    revision: int | None = None
    request_id: Ticket | None = None


class Fix(Strict):
    revision: int | None = None
    weights: bool | None = None
    floor: bool = False
    elbows: bool = False
    clip: str | None = Field(default=None,min_length=1,max_length=256)


class Template(Strict):
    key: str = Field(pattern=r"^[a-z0-9_-]{1,48}$")
    name: str | None = Field(default=None,min_length=1,max_length=72)
    speed: float = Field(default=1.,ge=.5,le=2.)
    mirror: bool = False
    in_place: bool = False
    revision: int | None = None
    preview: bool = False


class SaveTemplate(Strict):
    source: str | int
    name: str | None = Field(default=None,min_length=1,max_length=72)
    revision:int | None = None


class Contact(Strict):
    kind: Literal["stairs","door","car_door"]
    name: str = Field(min_length=1,max_length=72)
    side: Literal["left","right"] = "right"
    steps: int = Field(default=3,ge=1,le=8)
    rise: float = Field(default=.075,ge=.02,le=.2)
    depth: float | None = Field(default=None,ge=.08,le=.65)
    gait: Literal["auto","alternate","together"]="auto"
    angle: float = Field(default=58,ge=10,le=110)
    direction: Literal["push","pull"]="pull"
    handle_height: float|None = Field(default=None,ge=.15,le=.95)
    reach: float|None = Field(default=None,ge=.05,le=.55)
    seconds: float|None = Field(default=None,ge=1.,le=24.)
    revision:int|None = None
    request_id: Ticket | None = None
    preview:bool=False
    keys:list[Keyframe]=Field(default_factory=list,max_length=5000)
    timing:list[Timing]=Field(default_factory=list,max_length=512)


class Prompt(Strict):
    kind: Literal["image","motion"]
    prompt: str = Field(min_length=1,max_length=1600)
    model_id: Identifier | None = None
    source: str | None = Field(default=None,max_length=180)
    quality: Literal["fast","standard","high"] = "fast"
    texture_size: Literal[1024,2048,4096] = 1024
    seed: int = Field(default=42,ge=0,le=2147483647)
    engine: Literal["gguf","existing","auto"] = "auto"
    project: bool = True


class Requests:
    """Prompts live locally until the user chooses a Codex draft or pastes a request."""
    def __init__(self):
        self.home = config.data_home() / "requests"
        self.lock=threading.RLock()

    def create(self, req, rev):
        if not req.prompt.strip():
            raise HTTPException(422,"Enter a description.")
        key=secrets.token_hex(12)
        data={**req.model_dump(), "request_id":key, "state":"pending", "revision":rev, "created":time.time()}
        config.save_json(self.home/(key+".json"),data)
        return data

    def get(self,key,kind=None):
        if not re.fullmatch(r"[a-f0-9]{24}",key):
            raise HTTPException(400,"Invalid request ID.")
        data=config.read_json(self.home/(key+".json"))
        if data.get("request_id")!=key:
            raise HTTPException(404,"Request not found in this local Evani Mesh workspace.")
        if kind and (data["kind"]!=kind or data["state"]!="pending"):
            raise HTTPException(409,"This request has already been handled or has a different type.")
        return data

    def finish(self,key,model=None):
        with self.lock:
            data=self.get(key)
            if data["state"]!="pending":
                raise HTTPException(409,"This request is already closed.")
            data["state"]="done" if model else "cancelled"
            if model:
                data.update(model_id=model.id, revision=revision(model))
            config.save_json(self.home/(key+".json"),data)
            return data


def revision(m):
    return int(m.result.get("revision",0))


def source_key(m):
    return next((k for k in ("riglib","edited","rigged","glb") if k in m.files),"glb")


def publish(m, store, path, operation, details):
    """Commit a complete, validated new GLB. Keep previous files intact."""
    info=export.glb_info(path)
    if not info["skins"]:
        raise ValueError("The edited model lost its skin.")
    if "kit" in m.files and "index" in details:
        # Keep the downloadable kit synchronized, including newly authored clips.
        from .mix import current_motion,encode
        from .colour_match import _read_glb
        master=_read_glb(m.path/m.files["kit"])
        doc,blob=current_motion(*master,path)
        updated=path.with_name(path.stem+"-kit.glb")
        updated.write_bytes(encode(doc,blob))
        export.glb_info(updated)
    else:
        updated=None
    if "index" in details:
        from .scene_export import scene_file
        scene=path.with_name(path.stem+"-scene.glb")
        if scene_file(path,scene,details["index"]):
            export.glb_info(scene)
            key="scene_"+str(details["index"])
            m.files[key]=scene.relative_to(m.path).as_posix()
            m.result.setdefault("scenes",{})[details["name"]]=key
            details["scene_key"]=key
    previous=source_key(m)
    if previous=="riglib":
        m.files.pop("riglib",None)
        for k in list(m.files):
            if k.startswith("clip"):
                m.files.pop(k)
    m.files.pop("editfbx",None)
    m.files.pop("riglibfbx",None)
    m.files.pop("web",None)
    m.files.pop("mobile",None)
    m.files["edited"]=path.relative_to(m.path).as_posix()
    if updated is not None:m.files["kit"]=updated.relative_to(m.path).as_posix()
    m.result["revision"]=revision(m)+1
    m.result["latest_edit"]={"operation":operation, "details":details, "glb":info}
    m.state,m.task,m.stage,m.error,m.progress="done",operation,"Saved",None,1.
    m.finished=time.time()
    store.save(m)


def install(api,ws,safe_file):
    import functools

    def guard_edit(req,m):
        if req.revision is not None and req.revision != revision(m):
            raise HTTPException(409,"A newer version exists. Reopen it to keep both sets of edits.")

    lock=threading.Lock()
    ws.tickets=Requests()

    def source(m):
        p=safe_file(m,source_key(m))
        if not p:
            raise HTTPException(409,"This model has no mesh yet.")
        return p

    def execute(fn):
        try:
            return fn()
        except OSError as e:
            raise HTTPException(422,"A local file is unavailable. Refresh the workspace.") from e
        except (ValueError,TypeError,KeyError,IndexError,NotImplementedError,OverflowError,RuntimeError) as e:
            raise HTTPException(422,str(e)[:320] or "This model could not be processed.") from e

    @functools.lru_cache(maxsize=12)
    def scan(path,identity,clip):
        from .analysis import analyze
        with lock:
            return analyze(path,clip)

    @api.post("/api/requests")
    def new_prompt(req:Prompt):
        rev=None
        if req.kind=="motion":
            from .motion import Rig
            m=ws.get(req.model_id,writable=True)
            rev=revision(m)
            execute(lambda:Rig(source(m)))
        return ws.tickets.create(req,rev)

    @api.get("/api/requests/{key}")
    def get_prompt(key:str):
        return ws.tickets.get(key)

    @api.get("/api/requests")
    def pending():
        files=sorted(ws.tickets.home.glob("*.json"), key=lambda f:f.stat().st_mtime,reverse=True)
        return {"pending":[data for f in files[:100] if (data:=config.read_json(f)).get("state")=="pending"][:10]}

    @api.post("/api/requests/{key}/cancel")
    def cancel_prompt(key:str):
        return ws.tickets.finish(key)

    @api.get("/api/models/{mid}/analysis")
    def analysis(mid:str, clip:str|None=None):
        m=ws.get(mid,writable=True)
        path=source(m)
        st=path.stat()
        result=execute(lambda:scan(path,(st.st_size,st.st_mtime_ns),clip))
        return {**result,"revision":revision(m),"source":source_key(m)}

    @api.get("/api/models/{mid}/sizes")
    def sizes(mid:str):
        from .versions import estimate
        m=ws.get(mid,writable=True)
        return estimate(source(m),config.load().blender.is_file())

    @api.get("/api/models/{mid}/skeleton")
    def skeleton(mid:str,clip:str|None=None,seconds:float=0):
        from .motion import Rig
        m=ws.get(mid,writable=True)
        rig=execute(lambda:Rig(source(m)))
        result=execute(rig.summary)
        if clip is not None:
            result.update(execute(lambda:rig.pose_sample(clip,seconds)))
        return {**result,"revision":revision(m),"source":source_key(m)}

    def edit(mid,req,action,callback):
        with lock:
            with ws.store.lock:
                m=ws.get(mid,writable=True)
                guard_edit(req,m)
                rev=revision(m)
                src=source(m)
            out=m.path/"edits"/f"{rev+1:04d}-{secrets.token_hex(4)}.glb"
            out.parent.mkdir(parents=True,exist_ok=True)
            try:
                report=execute(lambda:callback(m,src,out))
                with ws.store.lock:
                    if m.state in ACTIVE or revision(m)!=rev or source(m)!=src:
                        raise HTTPException(409,"This model changed during editing. Reopen it before saving.")
                    execute(lambda:publish(m,ws.store,out,action,report))
                    return ws.public(m)
            except Exception:
                if not m.files.get("edited") or (m.path/m.files["edited"])!=out:
                    out.unlink(missing_ok=True)
                raise

    @api.get("/api/templates")
    def templates(query:str="",category:str="",source:str="",limit:int=1000,offset:int=0):
        from .templates import search
        return execute(lambda: search(query,category,source,min(1000,max(1,limit)),max(0,offset)))

    @api.post("/api/models/{mid}/template")
    def apply_template(mid:str,req:Template):
        from .templates import fit
        opts=req.model_dump()
        if req.preview:
            m=ws.get(mid,writable=True)
            guard_edit(req,m)
            return execute(lambda:fit(source(m),opts))
        return edit(mid,req,"template",lambda m,src,out:fit(src,opts,out))

    @api.post("/api/models/{mid}/save_template")
    def save_template(mid:str,req:SaveTemplate):
        from .templates import capture
        with lock:
            m=ws.get(mid,writable=True)
            guard_edit(req,m)
            return execute(lambda:capture(source(m),req.source,req.name))

    @api.post("/api/models/{mid}/motion")
    def motion(mid:str,req:Clip):
        from .motion import Rig
        def run(m,src,out):
            rig=Rig(src)
            return rig.save_clip(out,**req.model_dump(exclude={"revision","request_id"}))
        if not req.request_id:
            return edit(mid,req,"motion",run)
        with ws.tickets.lock:
            ticket=ws.tickets.get(req.request_id,"motion")
            if ticket["model_id"]!=mid:
                raise HTTPException(409,"This request is for another model.")
            req.revision=ticket["revision"]
            result=edit(mid,req,"motion",run)
            ws.tickets.finish(req.request_id,ws.get(mid))
            return result

    @api.post("/api/models/{mid}/repair")
    def repair(mid:str,req:Fix):
        from .analysis import repair_weights, correct_floor
        def run(m,src,out):
            report={}
            if req.weights or (req.weights is None and not req.floor and not req.elbows):
                outline=m.result.get("rig",{}).get("joints_from")=="outline"
                report.update(repair_weights(src,out,outline=outline))
            if req.elbows:
                from . import elbows
                if not req.clip:
                    raise ValueError("Choose the clip with a pinched elbow.")
                report.update(elbows.repair(out if report else src,out,req.clip))
            if req.floor:
                report.update(correct_floor(out if report else src,out,req.clip))
            if not report:
                raise ValueError("Choose a correction.")
            if req.clip:
                report["name"]=req.clip
            return report
        return edit(mid,req,"repair",run)

    @api.post("/api/models/{mid}/interaction")
    def interaction(mid:str,req:Contact):
        from .interactions import Interaction
        opts=req.model_dump()
        if req.kind=="stairs" and req.seconds and req.seconds<req.steps*.55:
            raise HTTPException(422,"Allow at least 0.55 seconds per step.")
        if req.preview:
            m=ws.get(mid,writable=True)
            guard_edit(req,m)
            return execute(lambda:Interaction(source(m),opts).preview())
        def create(m,src,out):
            return Interaction(src,opts).write(out)
        if not req.request_id:
            return edit(mid,req,"interaction",create)
        with ws.tickets.lock:
            ticket=ws.tickets.get(req.request_id,"motion")
            if ticket["model_id"]!=mid:
                raise HTTPException(409,"This request is for another model.")
            req.revision=ticket["revision"]
            result=edit(mid,req,"interaction",create)
            ws.tickets.finish(req.request_id,ws.get(mid))
            return result
