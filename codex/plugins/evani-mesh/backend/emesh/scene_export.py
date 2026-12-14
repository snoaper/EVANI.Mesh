"""Emit a standard GLB with one character clip and its matching scene objects."""
from __future__ import annotations

import math
from pathlib import Path
import re

import numpy as np
from scipy.spatial.transform import Rotation

from .colour_match import _read_glb, _write_glb


def scene_file(source:Path, target:Path, index:int):
    doc,data=_read_glb(source)
    clip=doc["animations"][index]
    spec=clip.get("extras",{}).get("evaniInteraction")
    if not spec or spec.get("baked"):
        return False
    import trimesh
    parts=spec["parts"]
    if len(parts)>128 or len(spec["times"])>4000:
        raise ValueError("Interaction scene exceeds the supported size.")
    doc["animations"]=[clip]
    spec["baked"]=True
    buf=bytearray(data)
    def accessor(values,kind,bounds=False):
        a=np.array(values,dtype="<f4")
        if not np.isfinite(a).all():
            raise ValueError("Invalid interaction data.")
        buf.extend(b"\0"*((-len(buf))%4))
        doc["bufferViews"].append({"buffer":0, "byteOffset":len(buf),"byteLength":a.nbytes})
        buf.extend(a.tobytes())
        item={"bufferView":len(doc["bufferViews"])-1, "componentType":5126,"count":len(a),"type":kind}
        if bounds:
            item["min"]=np.atleast_1d(a.min(axis=0)).tolist()
            item["max"]=np.atleast_1d(a.max(axis=0)).tolist()
        doc["accessors"].append(item)
        return len(doc["accessors"])-1
    nodes=doc["nodes"]
    roots=doc["scenes"][doc.get("scene",0)]["nodes"]
    pivot=len(nodes)
    tracks=spec["kind"]!="stairs"
    if tracks:
        nodes.append({"name":"Door hinge", "translation":spec["pivot"],"children":[]})
        roots.append(pivot)
    geometry={}
    meshes={}
    for i,part in enumerate(parts):
        shape,color=part["shape"],part["c"]
        if shape not in geometry:
            obj={"cylinder":lambda:trimesh.creation.cylinder(.5,1,sections=32),
                 "round":lambda:trimesh.creation.icosphere(subdivisions=2,radius=.5),
                 "box":lambda:trimesh.creation.box()}[shape]()
            pos=obj.vertices[obj.faces].reshape(-1,3)
            normals=(obj.vertex_normals[obj.faces].reshape(-1,3) if shape=="round"
                     else np.repeat(obj.face_normals,3,axis=0))
            geometry[shape]={"POSITION":accessor(pos,"VEC3",True),"NORMAL":accessor(normals,"VEC3")}
        key=(shape,color)
        if key not in meshes:
            if not re.fullmatch(r"#[a-fA-F0-9]{6}",color):
                raise ValueError("Expected RGB colour.")
            rgb=np.array([int(color[i:i+2],16)/255 for i in (1,3,5)])
            linear=np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4)
            material={"name":color,"pbrMetallicRoughness":{"baseColorFactor":[*linear.tolist(),1.],
                                                            "metallicFactor":.18,"roughnessFactor":.55}}
            doc.setdefault("materials",[]).append(material)
            primitive={"attributes":geometry[shape],"material":len(doc["materials"])-1,"mode":4}
            meshes[key]=len(doc["meshes"])
            doc["meshes"].append({"name":f"Reference {shape}", "primitives":[primitive]})
        node={"name":f"Reference {i+1}", "mesh":meshes[key],"translation":part["p"],"scale":part["s"]}
        if any(part["r"]):
            node["rotation"]=Rotation.from_euler("XYZ",part["r"],degrees=True).as_quat().tolist()
        if tracks and part["g"]=="hinge":
            nodes[pivot]["children"].append(len(nodes))
        else:
            roots.append(len(nodes))
        nodes.append(node)
    if tracks:
        angle=np.asarray(spec["angles"],float)
        rotations=Rotation.from_euler("y",angle[:,None]).as_quat()
        clip["channels"].append({"target":{"node":pivot,"path":"rotation"},"sampler":len(clip["samplers"])})
        clip["samplers"].append({"interpolation":"LINEAR","input":accessor(spec["times"],"SCALAR",True),
                                 "output":accessor(rotations,"VEC4")})
    doc["buffers"][0]["byteLength"]=len(buf)
    _write_glb(target,doc,bytes(buf))
    return True
