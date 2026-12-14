"""Build editable part kits and standalone GLBs from ordinary glTF scenes.

Only visible geometry ships in a look. A kit GLB stores the *other* choices
as dormant mesh references so an ordinary viewer still shows one clean look.
Node IDs stay stable for rig joints, animation channels and saved editor keys.
"""
from __future__ import annotations

import copy
import io
import hashlib
import json
import math
import random
import re
import struct
import tempfile
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import config, export
from .colour_match import _read_glb

DEFAULT="everyday"
STARTER=config.PLUGIN/"assets/mix/streetwear.glb"
REAL=config.PLUGIN/"assets/mix/everyday.glb"
STARTERS={"streetwear":STARTER,"everyday":REAL}
MAX_FILE=128*1024**2
MAX_BATCH=1024**3
COLOR=re.compile(r"^#[0-9a-fA-F]{6}$")
PALETTE=["#ff591d","#2959da","#ff518f","#ffd43b","#b6f23a","#6d39c5","#007e60","#233456","#7a543e","#fbf1dc","#302745","#ffffff"]
Label=Annotated[str,Field(min_length=1,max_length=64)]
Id=Annotated[str,Field(pattern=r"^[a-z0-9-]{1,60}$")]
Vec=tuple[float,float,float]


class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)


class Assignment(Strict):
    node:int=Field(ge=0,le=1_000_000)
    slot:Label | None=None
    choice:Label | None=None


class Piece(Strict):
    model:Id
    slot:Label
    choice:Label
    fit:Literal["anchor","surface","authored"]="anchor"
    joint:str | int | None=None
    reference:str|None=Field(default=None,max_length=64)
    size:float=Field(default=.19,ge=.001,le=10.)
    scale:float=Field(default=1.,ge=.001,le=100.)
    offset:Vec=(0.,0.,0.)
    rotation:Vec=(0.,0.,0.)


class Mix(Strict):
    source:Id=DEFAULT
    name:str|None=Field(default=None,max_length=72)
    revision:int|None=Field(default=None,ge=0)
    parts:dict[Label,Label]=Field(default_factory=dict,max_length=128)
    colors:dict[Label,str]=Field(default_factory=dict,max_length=128)
    locks:list[Label]=Field(default_factory=list,max_length=256)
    seed:int=Field(default=42,ge=0,le=2147483647)
    count:int=Field(default=1,ge=1,le=125)
    shuffle:bool=False
    vary_colors:bool=False
    groups:list[Assignment]=Field(default_factory=list,max_length=512)
    piece:Piece|None=None


def encode(doc,binary):
    js=json.dumps(doc,separators=(",",":"),allow_nan=False).encode()
    js+=b" "*(-len(js)%4)
    data=bytes(binary)
    if len(data)%4:data+=b"\x00"*(-len(data)%4)
    if len(data)+len(js)+28>MAX_FILE:raise ValueError("This kit exceeds 128 MiB. Use smaller parts.")
    return (struct.pack("<4sIIII",b"glTF",2,28+len(js)+len(data),len(js),0x4e4f534a)+js+
            struct.pack("<II",len(data),0x004e4942)+data)


def hex_of(rgb):
    c=np.clip(np.asarray(rgb[:3],float),0,1)
    c=np.where(c<=.0031308,12.92*c,1.055*c**(1/2.4)-.055)
    return "#"+"".join(f"{round(float(t)*255):02x}" for t in c)


def linear(color):
    if not COLOR.fullmatch(color):raise ValueError("Choose a six-digit hex color.")
    c=np.array([int(color[k:k+2],16)/255 for k in (1,3,5)])
    return np.where(c<=.04045,c/12.92,((c+.055)/1.055)**2.4).tolist()


def clean(name):
    if not isinstance(name,str):raise ValueError("Use plain text for a part name.")
    value=" ".join(name.split())
    if (not value or len(value)>64 or value.casefold() in {"__proto__","constructor","prototype"}
            or any(t in value for t in ("::","<",">","\x00"))):
        raise ValueError("Use short, plain names for groups and parts.")
    return value


def _check(i,items):
    if type(i) is not int or not 0<=i<len(items):raise ValueError("A part refers to a missing GLB element.")
    return i


def _order(indices,objects):
    return {i:n for n,i in enumerate(sorted(set(_check(i,objects) for i in indices)))}


def repack(doc,blob):
    """Prune the meshes, material sets, images, accessors and binary ranges no longer used."""
    nodes=doc["nodes"]
    meshes=doc["meshes"]
    mapping=_order((n["mesh"] for n in nodes if "mesh" in n),meshes)
    if not mapping:raise ValueError("This combination hides the entire model. Keep a base or choose a part.")
    doc["meshes"]=[meshes[i] for i in mapping]
    for node in nodes:
        if "mesh" in node:node["mesh"]=mapping[node["mesh"]]
    # Unknown extension-specific indices must never be silently renumbered.
    supported={"KHR_materials_unlit","KHR_texture_transform","KHR_mesh_quantization","KHR_materials_emissive_strength",
               "KHR_materials_clearcoat","KHR_materials_specular","KHR_materials_sheen","KHR_materials_transmission",
               "KHR_materials_ior","KHR_materials_volume","KHR_lights_punctual","KHR_materials_anisotropy"}
    if set(doc.get("extensionsUsed",[]))-supported:
        return blob
    attrs=[]
    primitives=[p for m in doc["meshes"] for p in m["primitives"]]
    mats=doc.get("materials",[])
    remap=_order((p["material"] for p in primitives if "material" in p),mats)
    for p in primitives:
        if "material" in p:p["material"]=remap[p["material"]]
        for a in [p["attributes"],*p.get("targets",[])]:attrs.extend((a,k) for k in a)
        if "indices" in p:attrs.append((p,"indices"))
    if mats:doc["materials"]=[mats[i] for i in remap]
    used_textures=[]
    def visit(value):
        if not isinstance(value,dict):return
        for key,x in value.items():
            if key.lower().endswith("texture") and isinstance(x,dict) and "index" in x:used_textures.append((x,"index"))
            elif key!="extras":visit(x)
    for mat in doc.get("materials",[]):visit(mat)
    def compact(field,refs):
        objects=doc.get(field,[])
        indices=_order((o[k] for o,k in refs),objects)
        for obj,k in refs:obj[k]=indices[obj[k]]
        if indices:doc[field]=[objects[i] for i in indices]
        else:doc.pop(field,None)
    compact("textures",used_textures)
    for field,name in (("images","source"),("samplers","sampler")):
        compact(field,[(tex,name) for tex in doc.get("textures",[]) if name in tex])
    if not doc.get("materials"):doc.pop("materials",None)
    for anim in doc.get("animations",[]):
        for s in anim["samplers"]:attrs.extend(((s,"input"),(s,"output")))
    for skin in doc.get("skins",[]):
        if "inverseBindMatrices" in skin:attrs.append((skin,"inverseBindMatrices"))
    compact("accessors",attrs)
    views=[]
    for a in [*doc["accessors"],*doc.get("images",[])]:
        if "bufferView" in a:views.append((a,"bufferView"))
        if "sparse" in a:views.extend((a["sparse"][name],"bufferView") for name in ("indices","values"))
    compact("bufferViews",views)
    data=bytearray()
    for v in doc["bufferViews"]:
        start=v.get("byteOffset",0)
        data.extend(bytes(-len(data)%4))
        v["byteOffset"]=len(data)
        data.extend(blob[start:start+v["byteLength"]])
    doc["buffers"][0]["byteLength"]=len(data)
    return data


def open_source(path):
    doc,buf=_read_glb(path)
    if not doc.get("nodes") or not doc.get("meshes"):raise ValueError("Choose a model with mesh nodes.")
    for node in doc["nodes"]:
        extras=node.get("extras",{})
        if not isinstance(extras,dict):continue
        disabled=extras.pop("evaniHidden",None)
        if disabled is not None:
            if "mesh" in node or not isinstance(disabled,dict):raise ValueError("Invalid dormant part.")
            node["mesh"]=_check(disabled["mesh"],doc["meshes"])
            if "skin" in disabled:node["skin"]=_check(disabled["skin"],doc.get("skins",[]))
    return doc,buf


_fabric_cache={}
_fabric_lock=threading.Lock()


def fabric_map(data,tone):
    """Keep texture detail and fold contrast when replacing a garment's original dye."""
    from PIL import Image
    k=(hashlib.sha256(data).digest(),int(tone))
    with _fabric_lock:
        if k in _fabric_cache:return _fabric_cache[k]
        with Image.open(io.BytesIO(data)) as tex:
            if tex.width*tex.height>17_000_000:raise ValueError("Choose a fabric map up to 4096 pixels per side.")
            curve=[round(min(253,172*(v/max(18,tone))**.81)) for v in range(256)]
            albedo=tex.convert("L").point(curve)
            stream=io.BytesIO()
            albedo.save(stream,format="JPEG",quality=90)
        if len(_fabric_cache)>=24:_fabric_cache.pop(next(iter(_fabric_cache)))
        _fabric_cache[k]=stream.getvalue()
        return _fabric_cache[k]


def current_motion(doc,buf,new_path):
    """Bring clips added to a saved outfit back to its editable source kit."""
    newer,more=_read_glb(new_path)
    for skin in doc.get("skins",[]):
        for index in skin["joints"]:
            if doc["nodes"][index].get("name")!=newer["nodes"][index].get("name"):
                raise ValueError("The skeleton changed. Start a new kit from the new rig.")
    existing=doc.get("animations",[])
    if len(newer.get("animations",[]))<=len(existing):return doc,buf
    data=bytearray(buf)
    mapping={}
    def accessor(i):
        if i not in mapping:
            a=copy.deepcopy(newer["accessors"][i])
            if "sparse" in a:raise ValueError("Re-export sparse motion before combining it with a kit.")
            v=copy.deepcopy(newer["bufferViews"][a["bufferView"]])
            start=v.get("byteOffset",0)
            data.extend(bytes(-len(data)%4));v["byteOffset"]=len(data)
            data.extend(more[start:start+v["byteLength"]])
            a["bufferView"]=len(doc["bufferViews"])
            doc["bufferViews"].append(v)
            mapping[i]=len(doc["accessors"])
            doc["accessors"].append(a)
        return mapping[i]
    for clip in newer["animations"][len(existing):]:
        for s in clip["samplers"]:
            for key in ("input","output"):s[key]=accessor(s[key])
        doc.setdefault("animations",[]).append(clip)
    doc["buffers"][0]["byteLength"]=len(data)
    return doc,data


def _nodes(doc,groups):
    edits={a.node:a for a in groups}
    if len(edits)!=len(groups):raise ValueError("Each node needs one assignment.")
    nodes=[]
    for i,node in enumerate(doc["nodes"]):
        if "mesh" not in node:continue
        label=node.get("name") or doc["meshes"][node["mesh"]].get("name") or f"Mesh {i}"
        extras=node.get("extras")
        if not isinstance(extras,dict):extras={}
        part=extras.get("evaniPart")
        if i in edits:
            rule=edits.pop(i)
            part={"slot":rule.slot,"choice":rule.choice} if rule.slot else None
            if not part:extras["evaniFixed"]=True
        elif not part and not extras.get("evaniFixed") and "::" in label:
            slot,choice=label.split("::")[:2]
            part={"slot":slot,"choice":choice}
        if part:
            slot,choice=clean(part["slot"]),clean(part["choice"])
            if choice.casefold()=="none":raise ValueError("Choose a name other than None for a mesh part.")
            extras["evaniPart"]={"slot":slot,"choice":choice}
            extras.pop("evaniFixed",None)
        else:
            slot=choice=None
            extras.pop("evaniPart",None)
        if extras:node["extras"]=extras
        nodes.append(dict(node=i,name=str(label)[:110],slot=slot,choice=choice))
    if edits:raise ValueError("This group references a missing mesh node.")
    return nodes


class Kit:
    def __init__(self,doc,buf,title="My kit",groups=()):
        self.doc=doc
        self.buf=buf
        raw=doc.get("extras")
        meta=raw.get("evaniKit",{}) if isinstance(raw,dict) else {}
        if not isinstance(meta,dict):raise ValueError("Invalid kit metadata.")
        self.name=str(meta.get("name") or title)[:64]
        self.nodes=_nodes(doc,groups)
        self.slots={}
        self.options={}
        self.palette={}
        self.tints={}
        self.initial={}
        self.defaults={}
        previous=meta.get("look",{})
        specs={s["name"]:s for s in meta.get("slots",[])}
        slots={}
        for node in self.nodes:
            if node["slot"]:
                choices=slots.setdefault(node["slot"],[])
                if node["choice"] not in choices:choices.append(node["choice"])
        for name in dict.fromkeys([*specs,*slots]):
            if name not in slots:continue
            rule=specs.get(name,{})
            choices=slots[name]
            if rule.get("optional"):choices=["None",*choices]
            self.options[name]=choices
            self.slots[name]=dict(name=name,choices=choices,colors=[],samples={})
            current=previous.get("parts",{}).get(name,rule.get("default"))
            self.defaults[name]=current if current in choices else choices[0]
        if len(slots)>64:raise ValueError("Use at most 64 swap groups.")
        mats=doc.setdefault("materials",[])
        # Give unpainted geometry a real PBR material so even a plain GLB can be tinted.
        missing=None
        for m in doc["meshes"]:
            for p in m["primitives"]:
                if "material" not in p:
                    if missing is None:
                        missing=len(mats);mats.append({"name":"Finish"})
                    p["material"]=missing
        uses={}
        for item in self.nodes:
            for p in doc["meshes"][doc["nodes"][item["node"]]["mesh"]]["primitives"]:
                uses.setdefault(p["material"],set()).add(item["slot"])
        explicit=bool(meta.get("onlyTagged"))
        for index,m in enumerate(mats):
            if index not in uses:continue
            extra=m.get("extras",{})
            if isinstance(extra,dict) and extra.get("evaniOriginal") is not None:
                pbr=m["pbrMetallicRoughness"]
                pbr["baseColorTexture"]["index"]=_check(extra["evaniOriginal"],doc["textures"])
                pbr["baseColorFactor"]=[1.,1.,1.,1.]
            key=extra.get("evaniTint") if isinstance(extra,dict) else None
            if not key:
                if explicit:continue
                key=re.sub(r"[^\w .-]"," ",m.get("name",""),flags=re.UNICODE).strip()[:50] or f"Color {index+1}"
                if key in self.tints:key+=f" {index+1}"
            key=clean(key)
            rgb=hex_of(m.get("pbrMetallicRoughness",{}).get("baseColorFactor",[1,1,1,1]))
            self.tints.setdefault(key,[]).append(index)
            self.initial.setdefault(key,rgb)
            saved=previous.get("colors",{}).get(key,rgb)
            if not COLOR.fullmatch(saved):raise ValueError("Invalid saved color.")
            colors=meta.get("palettes",{}).get(key,[rgb,*PALETTE])
            self.palette[key]=list(dict.fromkeys([rgb,*[c.lower() for c in colors if COLOR.fullmatch(c)]]))[:24]
            self.initial[key]=saved.lower()
            if len(uses[index])==1:
                slot=next(iter(uses[index]))
                if slot and key not in self.slots[slot]["colors"]:self.slots[slot]["colors"].append(key)
        for name,slot in self.slots.items():
            cfg=specs.get(name,{})
            slot["colors"]=list(dict.fromkeys([k for k in cfg.get("colors",[]) if k in self.tints]+slot["colors"]))
            for entry in self.nodes:
                if entry["slot"]!=name:continue
                mesh=doc["meshes"][doc["nodes"][entry["node"]]["mesh"]]
                for primitive in mesh["primitives"]:
                    extra=mats[primitive["material"]].get("extras",{})
                    sample=extra.get("evaniSample") if isinstance(extra,dict) else None
                    if sample and COLOR.fullmatch(sample):
                        slot["samples"][entry["choice"]]=sample
        if len(self.tints)>128:raise ValueError("Use a kit with at most 128 color channels.")
        self.locks=[x for x in previous.get("locks",[]) if x in self.tints or x in self.slots]
        self.seed=previous.get("seed",42)
        self.fabric=any(m.get("extras",{}).get("evaniFabric") for m in mats if isinstance(m.get("extras",{}),dict))
        self.meta={"version":1,"name":self.name,"onlyTagged":explicit,
                   "slots":[dict(name=name,colors=slot["colors"],optional="None" in self.options[name])
                            for name,slot in self.slots.items()],"palettes":self.palette}
        self.geometries=math.prod(len(opts) for opts in self.options.values())

    def catalog(self):
        skins=self.doc.get("skins",[])
        joints=skins[0]["joints"] if len(skins)==1 else []
        return dict(name=self.name,slots=list(self.slots.values()),palettes=self.palette,fabric=self.fabric,
                    nodes=self.nodes,parts=self.defaults,colors=self.initial,locks=self.locks,seed=self.seed,
                    combinations=min(self.geometries,2**53-1),animations=[a.get("name") for a in self.doc.get("animations",[])],
                    joints=[dict(node=n,name=self.doc["nodes"][n].get("name",f"Joint {n}")) for n in joints])

    def plan(self,request):
        parts={**self.defaults,**request.parts}
        colors={**self.initial,**request.colors}
        locks=set(request.locks)
        for name,part in parts.items():
            if part not in self.options.get(name,()):raise ValueError(f"Unknown choice for {name}. Refresh the kit.")
        for name,code in colors.items():
            if name not in self.palette:raise ValueError(f"Unknown color channel {name}.")
            linear(code)
        if locks-(set(self.options)|set(self.tints)):raise ValueError("Choose existing groups or colors to lock.")
        blocked=set(locks)
        for slot in locks.intersection(self.slots):blocked.update(self.slots[slot]["colors"])
        free=[(k,v) for k,v in self.options.items() if k not in locks and len(v)>1]
        shapes=math.prod(len(v) for _,v in free)
        rng=random.Random(request.seed)
        start=rng.randrange(shapes)
        stride=rng.randrange(1,shapes+1)
        while math.gcd(stride,shapes)!=1:stride=stride%shapes+1
        tints=[k for k,v in self.palette.items() if k not in blocked and len(v)>1]
        if request.count>shapes and not (request.vary_colors and tints):
            raise ValueError(f"Only {shapes} unique combinations remain. Unlock parts or vary colors.")
        plans=[]
        used=set()
        vary=request.shuffle or request.count>1
        for i in range(request.count*32+4):
            choose=parts.copy()
            palette=colors.copy()
            if vary:
                n=(start+i*stride)%shapes
                for name,opts in free:
                    n,option=divmod(n,len(opts));choose[name]=opts[option]
                if request.vary_colors:
                    for k in tints:palette[k]=rng.choice(self.palette[k])
            identity=self.identity(choose,palette)
            if identity in used:continue
            if request.shuffle and request.count==1 and identity==self.identity(parts,colors):
                if i<request.count*32+3:continue
            used.add(identity)
            plans.append({"parts":choose,"colors":palette,"locks":sorted(locks),"seed":request.seed})
            if len(plans)==request.count:return plans
        raise ValueError("There are too few distinct looks. Unlock another part or color.")

    def identity(self,parts,colors):
        active=self.active(parts)
        used={p["material"] for i in active for p in self.doc["meshes"][self.doc["nodes"][i]["mesh"]]["primitives"]}
        return (tuple(sorted(parts.items())),tuple((name,colors[name].lower()) for name,ids in self.tints.items() if used.intersection(ids)))

    def active(self,parts):
        return {entry["node"] for entry in self.nodes if not entry["slot"] or entry["choice"]==parts.get(entry["slot"])}

    def compile(self,look,editable=False):
        doc=copy.deepcopy(self.doc)
        active=self.active(look["parts"])
        if not active:raise ValueError("Choose a part to display.")
        for item in self.nodes:
            node=doc["nodes"][item["node"]]
            if item["node"] not in active:
                hidden={k:node.pop(k) for k in ("mesh","skin") if k in node}
                if editable:node.setdefault("extras",{})["evaniHidden"]=hidden
                elif "extras" in node:node["extras"].pop("evaniPart",None)
        srcbuf=self.buf
        used={p["material"] for i in active for p in doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"]}
        for key,ids in self.tints.items():
            for i in ids:
                if i not in used:continue
                pbr=doc["materials"][i].setdefault("pbrMetallicRoughness",{})
                rgba=pbr.get("baseColorFactor",[1,1,1,1])
                extra=doc["materials"][i].get("extras",{})
                if not isinstance(extra,dict):extra={}
                if extra.get("evaniFabric") and "baseColorTexture" in pbr and look["colors"][key].lower()!="#ffffff":
                    ix=pbr["baseColorTexture"]["index"]
                    if "evaniNeutral" not in extra:
                        tex=doc["textures"][ix]
                        v=doc["bufferViews"][doc["images"][tex["source"]]["bufferView"]]
                        start=v.get("byteOffset",0)
                        image=fabric_map(self.buf[start:start+v["byteLength"]],min(255,max(1,int(extra["evaniFabric"]))))
                        if srcbuf is self.buf:srcbuf=bytearray(self.buf)
                        srcbuf.extend(bytes(-len(srcbuf)%4))
                        doc["bufferViews"].append({"buffer":0,"byteOffset":len(srcbuf),"byteLength":len(image)})
                        srcbuf.extend(image)
                        doc["buffers"][0]["byteLength"]=len(srcbuf)
                        doc["images"].append(dict(bufferView=len(doc["bufferViews"])-1,mimeType="image/jpeg"))
                        doc["textures"].append({**tex,"source":len(doc["images"])-1})
                        extra["evaniNeutral"]=len(doc["textures"])-1
                    extra["evaniOriginal"]=ix
                    pbr["baseColorTexture"]["index"]=_check(extra["evaniNeutral"],doc["textures"])
                if not editable:
                    for field in ("evaniOriginal","evaniNeutral","evaniFabric"):extra.pop(field,None)
                if hex_of(rgba)!=look["colors"][key].lower():
                    pbr["baseColorFactor"]=[*linear(look["colors"][key]),rgba[3]]
        if not isinstance(doc.get("extras"),dict):doc["extras"]={}
        extra=doc["extras"]
        extra.pop("evaniKit",None)
        extra["evaniLook"]={"name":self.name,**look}
        if editable:
            extra["evaniKit"]={**self.meta,"look":look}
            return encode(doc,srcbuf)
        blob=repack(doc,srcbuf)
        return encode(doc,blob)


def build_files(kit,request,folder):
    """Write all outputs to a temporary directory before publishing a history item."""
    plans=kit.plan(request)
    sample=kit.compile(plans[0])
    info=export.inspect_glb(sample)
    (folder/"look.glb").write_bytes(sample)
    editable=kit.compile(plans[0],editable=True)
    export.inspect_glb(editable)
    (folder/"editable-kit.glb").write_bytes(editable)
    manifest={"format":"Evani Mesh looks","version":1,"kit":kit.name,"seed":request.seed,"looks":[]}
    for i,plan in enumerate(plans):
        manifest["looks"].append({"file":f"look-{i+1:03d}.glb" if len(plans)>1 else "look.glb",**plan})
    (folder/"recipes.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    files={"glb":"look.glb","kit":"editable-kit.glb","recipes":"recipes.json"}
    if len(plans)>1:
        filename=folder/"variations.zip"
        size=0
        with zipfile.ZipFile(filename,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
            for i,plan in enumerate(plans):
                b=sample if i==0 else kit.compile(plan)
                size+=len(b)
                if size>MAX_BATCH:raise ValueError("This batch exceeds 1 GiB. Choose fewer looks or smaller parts.")
                export.inspect_glb(b)
                z.writestr(manifest["looks"][i]["file"],b)
            z.write(folder/"recipes.json","recipes.json")
        files["variations"]=filename.name
    return files,{"import":info,"mix":{"kit":kit.name,"look":plans[0],"count":len(plans)}}


def install(api,ws,safe_file):
    from .studio import source_key,revision
    # Keep heavy batch builds off the event loop, with a single writer.
    writer=threading.Lock()

    def inputs(req):
        if req.source in STARTERS:
            path=active=STARTERS[req.source]
            name=req.source.capitalize()
            rev=0
        else:
            m=ws.get(req.source,writable=True)
            active=safe_file(m,source_key(m))
            path=safe_file(m,"kit") or active
            rev=revision(m)
            name=m.name
            if not path or not active:raise ValueError("Choose a model with a completed GLB.")
        if req.revision is not None and req.revision!=rev:
            raise HTTPException(409,"The base changed. Reopen Mix & Match to use its latest motion.")
        doc,buf=open_source(path)
        if path!=active:doc,buf=current_motion(doc,buf,active)
        kit=Kit(doc,buf,name,req.groups)
        if req.piece:
            from .mixparts import attach
            piece=ws.get(req.piece.model,writable=True)
            part=safe_file(piece,source_key(piece))
            if not part:raise ValueError("Import the new part as a GLB first.")
            kit=attach(kit,path,part,req.piece,req.parts)
        return kit,rev

    def run(fn):
        try:return fn()
        except (ValueError,TypeError,IndexError,AttributeError,KeyError,OverflowError,
                NotImplementedError,RecursionError,RuntimeError,np.linalg.LinAlgError,struct.error) as error:
            raise HTTPException(422,str(error)[:220] or "Check the selected model and part settings.") from error
        except OSError as error:
            raise HTTPException(422,"A local kit file is unavailable.") from error

    def catalog(req):
        kit,rev=inputs(req)
        return {**kit.catalog(),"source":req.source,"revision":rev}

    @api.get("/api/mix")
    def mix_info(source:Id=DEFAULT):
        return run(lambda:catalog(Mix(source=source)))

    @api.post("/api/mix/info")
    def mix_info_post(req:Mix):
        return run(lambda:catalog(req))

    @api.post("/api/mix/plan")
    def mix_plan(req:Mix):
        def plan():
            kit,rev=inputs(req)
            return {"revision":rev,"looks":kit.plan(req),"combinations":min(kit.geometries,2**53-1)}
        return run(plan)

    @api.post("/api/mix/preview")
    def preview(req:Mix):
        def render():
            kit,_=inputs(req)
            b=kit.compile(kit.plan(req)[0])
            export.inspect_glb(b)
            return Response(b,media_type="model/gltf-binary")
        return run(render)

    @api.post("/api/mix")
    def save(req:Mix):
        def build():
            with writer:
                kit,rev=inputs(req)
                with tempfile.TemporaryDirectory(dir=ws.store.root) as tmp:
                    folder=Path(tmp)
                    files,result=build_files(kit,req,folder)
                    with ws.store.lock:
                        if req.source not in STARTERS and revision(ws.get(req.source,writable=True))!=rev:
                            raise HTTPException(409,"The source changed during export. Reopen the kit.")
                        name=req.name or (kit.name+(" · "+str(req.count)+" looks" if req.count>1 else " · look"))
                        model=ws.store.new_model(name,{"seed":req.seed},source="mix")
                        for file in files.values():shutil.copyfile(folder/file,model.path/file)
                        model.input=files["glb"]
                        model.files=files
                        model.result=result
                        model.state,model.task,model.stage,model.progress="done","mix","Ready",1.
                        ws.store.save(model)
                        return ws.public(model)
        return run(build)
