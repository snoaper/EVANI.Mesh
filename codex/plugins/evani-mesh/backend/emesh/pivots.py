"""Non-destructive changes to the pivot locations of an existing skin."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import threading
import shutil

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import export
from .colour_match import _write_glb
from .motion import Rig
from .studio import source_key,revision


class Pivot(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    node:int|str
    position:tuple[float,float,float]


class Edit(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str|None=Field(default=None,max_length=72)
    revision:int|None=Field(default=None,ge=0)
    joints:list[Pivot]=Field(default_factory=list,max_length=512)
    presets:bool=False


def relocate(path:Path,out:Path,changes,*,presets=False):
    """Place joints in model-space metres. Keep unedited children at their rest points.

    B' = inverse(W') W B, so the bind-pose skinning transform W' B' is
    unchanged. Apply the local translation change to animated samples as well
    as the node. Cubic-spline derivatives, rotations and weights are preserved.
    """
    r=Rig(path)
    doc=r.doc
    delta={}
    for entry in changes:
        j=r.index(entry["node"])
        if j in delta:raise ValueError("Move each joint once per edit.")
        p=np.asarray(entry["position"],float)
        if p.shape!=(3,) or not np.isfinite(p).all():raise ValueError("Use three finite coordinates per joint.")
        offset=p-r.rest_world[j][0,:3,3]
        if np.linalg.norm(offset)>2*r.height:raise ValueError("A pivot is too far outside this skeleton.")
        delta[j]=offset
    delta={j:d for j,d in delta.items() if np.linalg.norm(d)>1.e-9}
    if not delta and not presets:raise ValueError("Move a joint before saving a rig copy.")
    if presets and r.clips:raise ValueError("Starter motions are for a rig with no clips. Use Templates to add more.")
    zero=np.zeros(3)
    shifted=r.bind.copy()
    offsets={}
    for i,j in enumerate(r.joints):
        w=r.rest_world[j][0]
        if j in delta:
            moved=w.copy()
            moved[:3,3]+=delta[j]
            shifted[i]=np.linalg.inv(moved)@w@r.bind[i]
        parent=r.parents.get(j)
        d=delta.get(j,zero)-delta.get(parent,zero)
        if np.linalg.norm(d)<1.e-10:continue
        parent_matrix=r.rest_world[parent][0] if parent is not None else np.eye(4)
        d=np.linalg.solve(parent_matrix[:3,:3],d)
        new=r.rest[j]["translation"][0]+d
        if parent in r.joints and np.linalg.norm(new)<1.e-6*r.height and np.linalg.norm(r.rest[j]["translation"])>1.e-6:
            raise ValueError(f"{r.names[j]} cannot collapse onto its parent.")
        offsets[j]=d
        node=r.nodes[j]
        if "matrix" in node:
            node["matrix"][12:15]=new.tolist()
        else:node["translation"]=new.tolist()

    buf=bytearray(r.glb.bin)
    def append(data,kind):
        values=np.asarray(data,dtype="<f4")
        if not np.isfinite(values).all():raise ValueError("The rest pose contains an invalid transform.")
        buf.extend(bytes(-len(buf)%4))
        doc["bufferViews"].append({"buffer":0,"byteOffset":len(buf),"byteLength":values.nbytes})
        buf.extend(values.tobytes())
        doc["accessors"].append({"bufferView":len(doc["bufferViews"])-1,"componentType":5126,
                                 "count":len(values),"type":kind})
        return len(doc["accessors"])-1

    r.skin["inverseBindMatrices"]=append(shifted.transpose(0,2,1).reshape(-1,16),"MAT4")
    moved_outputs={}
    for clip in r.clips:
        new_samplers=[]
        used={}
        for channel in clip["channels"]:
            old=channel["sampler"]
            target=channel["target"]
            j=target.get("node") if target["path"]=="translation" else None
            if j not in offsets:j=None
            key=(old,j)
            if key not in used:
                sampler=copy.copy(clip["samplers"][old])
                if j is not None:
                    source=sampler["output"]
                    cubic=sampler.get("interpolation")=="CUBICSPLINE"
                    cache=(source,j,cubic)
                    if cache not in moved_outputs:
                        values=r.glb.accessor(source).astype(float)
                        if cubic:values[1::3]+=offsets[j]
                        else:values+=offsets[j]
                        moved_outputs[cache]=append(values,"VEC3")
                    sampler["output"]=moved_outputs[cache]
                used[key]=len(new_samplers)
                new_samplers.append(sampler)
            channel["sampler"]=used[key]
        clip["samplers"]=new_samplers
        extras=clip.get("extras",{})
        recipe=extras.get("evaniEdits") if isinstance(extras,dict) else None
        if isinstance(recipe,dict) and recipe.get("interaction"):
            # A procedural reach generated for the former proportions must not
            # replace the adjusted, baked action when this file is reopened.
            extras.pop("evaniEdits",None)
    doc["buffers"][0]["byteLength"]=len(buf)
    _write_glb(out,doc,buf)
    if presets:
        from .biped import Biped
        from .templates import load
        for i,name in enumerate(("Idle","Jump","Walk")):
            actor=Biped(Rig(out))
            times,pose,changed=actor.fit(load(f"evani-{i}"))
            actor.rig.write_pose(out,name,None,times,pose,changed)
        from .greeting import add_starter
        add_starter(out)
    fresh=Rig(out)
    error=max(float(np.abs(fresh.rest_world[j][0]@fresh.bind[i]-r.rest_world[j][0]@r.bind[i]).max()) for i,j in enumerate(r.joints))
    if error>max(1.e-5,r.height*1.e-5):raise ValueError("The bind pose changed. Try a smaller adjustment.")
    return {"moved":[r.names[j] for j in delta],"bind_error":round(error,10),
            "clips":[c.get("name") for c in fresh.clips],"presets":presets}


def install(api,ws,safe_file):
    lock=threading.Lock()

    @api.post("/api/models/{mid}/rig_edit")
    def save_rig(mid:str,req:Edit):
        from .mix import current_motion, encode
        def check():
            m=ws.get(mid,writable=True)
            if req.revision is not None and revision(m)!=req.revision:
                raise HTTPException(409,"The model changed. Reopen Edit rig to keep the newer version.")
            return m
        with lock,tempfile.TemporaryDirectory(dir=ws.store.root) as tmp:
            with ws.store.lock:
                m=check()
                rev=revision(m)
                src=safe_file(m,source_key(m))
                kit=safe_file(m,"kit")
            path=Path(tmp)/"rig.glb"
            edits=[e.model_dump() for e in req.joints]
            try:
                result=relocate(src,path,edits,presets=req.presets)
                info=export.glb_info(path)
                if kit:
                    from .colour_match import _read_glb
                    kitout=Path(tmp)/"editable-kit.glb"
                    original,memory=_read_glb(kit)
                    original,memory=current_motion(original,memory,src)
                    kitout.write_bytes(encode(original,memory))
                    relocate(kitout,kitout,edits,presets=req.presets)
                    export.glb_info(kitout)
            except (ValueError,TypeError,KeyError,IndexError,NotImplementedError,RuntimeError,OverflowError,np.linalg.LinAlgError) as e:
                raise HTTPException(422,str(e)[:250] or "This rig cannot be updated.") from e
            with ws.store.lock:
                if revision(check())!=rev or safe_file(m,source_key(m))!=src:
                    raise HTTPException(409,"The model changed while saving.")
                made=ws.store.new_model(req.name or m.name+" · rig",{},source="rig")
                made.input=made.files["glb"]=path.name
                shutil.copyfile(path,made.path/path.name)
                made.result={"import":info,"rig_edit":result}
                if kit:
                    made.files["kit"]=kitout.name
                    shutil.copyfile(kitout,made.path/kitout.name)
                    made.result["mix"]=copy.deepcopy(m.result.get("mix",{}))
                    made.result["mix"]["count"]=1
                if m.result.get("rig",{}).get("kind")=="quadruped":
                    made.result["rig"]={"kind":"quadruped"}
                made.state,made.task,made.stage,made.progress="done","rig_edit","Rig saved",1.
                ws.store.save(made)
                return ws.public(made)
