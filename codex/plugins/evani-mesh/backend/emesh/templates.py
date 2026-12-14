"""Search, fit, preview and save local animation templates for a named biped."""
from __future__ import annotations

import functools
import json
import re
import secrets

import numpy as np

from . import anim_library, config
from .biped import Biped, biped
from .interactions import Interaction
from .motion import Rig, display_name

PACK=config.PLUGIN/"assets/templates"
SCENES={"stairs":("Climb stairs",3.87),"door":("Open door",3.2),"car_door":("Open car door",3.2)}
LOCAL_CATEGORIES={"WalkAndRun":"Locomotion","BodyMovements":"Agility","DailyActions":"Everyday",
                  "Dancing":"Dance","Fighting":"Action"}
FEATURED=("q1-036","q1-108","friendly-wave","evani-4","q2-065","scene-stairs","scene-door",
          "scene-car_door","q2-103","q1-001","q1-118","q1-002","evani-3","evani-1")
FIELDS=("rest","root","duration","rotations")


@functools.lru_cache(maxsize=1)
def bundled():
    data=json.loads((PACK/"catalog.json").read_text(encoding="utf-8"))
    return {entry["key"]:entry for entry in data}


def mine():
    folder=config.data_home()/"templates"
    items=[]
    for f in folder.glob("mine-*.json"):
        if (not re.fullmatch(r"mine-[0-9a-f]{16}",f.stem) or not f.with_suffix(".npz").is_file()
                or f.is_symlink() or f.with_suffix(".npz").is_symlink()):
            continue
        data=config.read_json(f)
        if isinstance(data.get("name"),str) and isinstance(data.get("seconds"),(int,float)):
            items.append(dict(key=f.stem,name=data["name"][:72],category="Saved",source="My templates",
                              seconds=data["seconds"],tags="",loop=False))
    return sorted(items,key=lambda item:item["name"].casefold())


def catalog():
    local=anim_library.library(config.load())["clips"]
    items=[dict(c,name="Scout wave") if c["key"]=="evani-3" else c for c in bundled().values()]+mine()
    items.append(dict(key="friendly-wave",name="Friendly wave",seconds=2.,source="Evani",category="Gestures",
                      tags="hello greeting hand elbow palm friendly wave",loop=True))
    for kind,(name,duration) in SCENES.items():
        items.append(dict(key="scene-"+kind,name=name,seconds=duration,source="Evani",category="Interactions",
                          tags="steps walking stairs climb" if kind=="stairs" else "open hinge vehicle" if kind=="car_door" else "open hinge room",
                          loop=False))
    for clip in local:
        if clip["rig"]!="biped":continue
        items.append(dict(key="local-"+str(clip["id"]),name=clip["name"] or "Motion "+str(clip["id"]),
                          seconds=clip.get("dur"),category=LOCAL_CATEGORIES.get(clip["cat"],clip["catName"] or "Everyday"),
                          source="Local library",tags=clip["group"],loop=False))
    priority={k:i for i,k in enumerate(FEATURED)}
    for entry in items:
        if entry["source"]=="Local library" and "wave" in entry["name"].casefold():
            priority[entry["key"]]=-1
            break
    return {c["key"]:c for c in sorted(items,key=lambda c:(priority.get(c["key"],99),c["name"].casefold()))}


def search(query="",category="",source="",limit=1000,offset=0):
    items=catalog()
    results=[]
    words=query.casefold().split()
    for c in items.values():
        if category and c["category"].casefold()!=category.casefold():continue
        if source and c["source"].casefold()!=source.casefold():continue
        txt=" ".join(str(c.get(k,"")) for k in ("key","name","tags","category","source")).casefold()
        if all(word in txt for word in words):results.append(c)
    return dict(total=len(items),matches=len(results),items=results[offset:offset+limit],
                sources=sorted({c["source"] for c in items.values()}),
                categories=sorted({c["category"] for c in items.values()}))


def plain_name(name):
    name=" ".join(str(name).split())
    if not name or len(name)>72 or name.casefold()=="rest" or any(c in name for c in "/\\<>"):
        raise ValueError("Choose a plain name of up to 72 characters.")
    return name


def capture(path,source,name):
    actor=biped(path)
    index=actor.rig.clip_id(source)
    if index is None:
        raise ValueError("Choose a motion clip to save as a template.")
    title=plain_name(name or display_name(actor.rig.clips[index],index))
    data=actor.capture(index)
    key="mine-"+secrets.token_hex(8)
    folder=config.data_home()/"templates"
    folder.mkdir(exist_ok=True,parents=True,mode=0o700)
    with (folder/(key+".npz")).open("xb") as f:
        np.savez_compressed(f,**data)
    record=dict(key=key,name=title,source="My templates",category="Saved",seconds=round(float(data["duration"]),4))
    config.save_json(folder/(key+".json"),record)
    return record


@functools.lru_cache(maxsize=96)
def _load(path,mtime,size,key):
    if key.startswith("local-"):
        source=Biped(Rig(path))
        if not source.rig.clips:raise ValueError("No motion in this local template.")
        return source.capture(0)
    prefix=key+"_" if key in bundled() else ""
    with np.load(path,allow_pickle=False) as data:
        return {field:data[prefix+field] for field in FIELDS}


def load(key):
    if key in bundled():
        p=PACK/"bipeds.npz"
    elif re.fullmatch(r"mine-[a-f0-9]{16}",key):
        p=config.data_home()/"templates"/(key+".npz")
        if p.is_symlink():raise ValueError("Expected a local motion template.")
    elif re.fullmatch(r"local-[0-9]{1,5}",key):
        settings=config.load()
        item=anim_library.find_clip(settings,int(key.split("-")[-1]))
        if not item or item.get("rig","biped")!="biped":raise ValueError("Local biped template unavailable.")
        p=settings.anim_library/item["file"]
    else:
        raise ValueError("Unknown template. Refresh the library.")
    stat=p.stat()
    return _load(p,stat.st_mtime_ns,stat.st_size,key)


def _title(rig,record,name):
    if len(rig.clips)>=128:raise ValueError("This character already has 128 clips. Start from another copy.")
    used={display_name(c,i).casefold() for i,c in enumerate(rig.clips)}
    if name:
        name=plain_name(name)
        if name.casefold() in used:raise ValueError("Use a new name to preserve the existing clip.")
        return name
    base=plain_name(re.sub(r"[/\\<>]"," ",record["name"])[:65])
    title=base
    i=1
    while title.casefold() in used:
        i+=1
        title=base+" · "+str(i)
    return title


def _preview(times,pose,changed,actor):
    # A compact skeleton-only response. The viewer already owns the target mesh.
    return {"seconds":float(times[-1]),"frames":len(times)-1,
            "hip":actor.bones["Hips"],
            "tracks":[dict(node=j,path=attr,values=pose[j][attr].round(7).ravel().tolist())
                      for j,attr in sorted(changed)]}


def fit(path,options,out=None):
    key=options["key"]
    entry=catalog().get(key)
    if not entry:raise ValueError("This motion is unavailable. Refresh the template library.")
    actor=biped(path)
    rig=actor.rig
    title=_title(rig,entry,options.get("name"))
    if key=="friendly-wave":
        from .greeting import wave
        times,pose,changed,recipe=wave(actor,speed=options.get("speed",1.),mirror=options.get("mirror",False))
        if out is None:return _preview(times,pose,changed,actor)
        result=rig.write_pose(out,title,None,times,pose,changed,edits=recipe)
    elif key.startswith("scene-"):
        kind=key.removeprefix("scene-")
        solver=Interaction(path,dict(name=title,kind=kind,side="left" if options.get("mirror") else "right",
                                   seconds=entry["seconds"]/options.get("speed",1.)))
        if out is None:
            return {**_preview(solver.times,solver.pose,solver.changes,actor),"scene":solver.scene}
        result=solver.write(out)
    else:
        times,pose,changed=actor.fit(load(key),speed=options.get("speed",1.),
                                     mirror=options.get("mirror",False),in_place=options.get("in_place",False))
        if out is None:return _preview(times,pose,changed,actor)
        result=rig.write_pose(out,title,None,times,pose,changed)
    result["template"]=key
    return result
