"""Fit one more GLB to a kit without duplicating its armature or animations."""
from __future__ import annotations

import copy
import math
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from .codegen.glbread import Glb
from .mix import Kit, MAX_FILE, clean
from .motion import Rig


def _world(doc):
    nodes=doc["nodes"]
    roots=doc["scenes"][doc.get("scene",0)]["nodes"]
    poses={}
    todo=[(n,np.eye(4)) for n in roots]
    while todo:
        n,parent=todo.pop()
        if n in poses:raise ValueError("A part needs a valid tree of nodes.")
        node=nodes[n]
        if "matrix" in node:m=np.array(node["matrix"],float).reshape(4,4).T
        else:
            m=np.eye(4)
            m[:3,:3]=Rotation.from_quat(node.get("rotation",[0,0,0,1])).as_matrix()*node.get("scale",[1,1,1])
            m[:3,3]=node.get("translation",[0,0,0])
        poses[n]=parent@m
        todo.extend((c,poses[n]) for c in node.get("children",[]))
    return poses


def _points(p,m):
    return p@m[:3,:3].T+m[:3,3]


def transfer_weights(tree,samples,ids,weights,count):
    """Use four nearest surface vertices. Combine duplicate bones before truncating."""
    dist,near=tree.query(samples,k=min(4,len(ids)))
    if dist.ndim==1:dist,near=dist[:,None],near[:,None]
    influence=1/np.maximum(dist,1.e-7)**2
    influence/=influence.sum(axis=1,keepdims=True)
    total=np.zeros((len(samples),count),np.float32)
    rows=np.arange(len(samples))
    for k in range(near.shape[1]):
        neighbors=near[:,k]
        for j in range(4):
            np.add.at(total,(rows,ids[neighbors,j]),weights[neighbors,j]*influence[:,k])
    if count<4:total=np.pad(total,((0,0),(0,4-count)))
    out=np.argpartition(-total,3,axis=1)[:,:4]
    w=np.take_along_axis(total,out,axis=1)
    if np.any(w.sum(1)<1.e-7):raise ValueError("The reference has unweighted vertices.")
    out[w<1.e-7]=0
    w[w<1.e-7]=0
    return out,w/w.sum(1,keepdims=True)


def attach(kit:Kit,base_path:Path,part_path:Path,part,chosen):
    """Copy the selected asset's visible mesh into one new option on the receiving skeleton."""
    slot,style=clean(part.slot),clean(part.choice)
    if style.casefold()=="none" or style in kit.options.get(slot,[]):raise ValueError("Choose a new part name in this group.")
    if max(map(abs,part.offset))>10 or max(map(abs,part.rotation))>360:
        raise ValueError("Limit offsets to ten model heights and rotations to one turn.")
    doc=kit.doc
    base=Glb(base_path)
    src=Glb(part_path)
    if len(doc.get("skins",[]))>1:raise ValueError("Use a base with a single skeleton.")
    rig=Rig(base_path) if doc.get("skins") else None
    if part.joint is not None and not rig:raise ValueError("A joint attachment needs a rigged base.")
    if part.fit=="surface" and not rig:raise ValueError("Clothing fit requires a skinned reference garment.")
    joint=rig.index(part.joint) if rig and part.joint is not None else None
    if rig and joint is None:joint=next(j for j in rig.joints if rig.parents.get(j) not in rig.joints)
    if rig:
        basis=rig.rest_world[rig.joints[0]][0]@rig.bind[0]
        if any(not np.allclose(rig.rest_world[j][0]@rig.bind[i],basis,atol=.002) for i,j in enumerate(rig.joints)):
            raise ValueError("The rig has incompatible bind spaces. Apply transforms before importing.")
        center=_points(rig.rest_world[joint][0,:3,3],np.linalg.inv(basis))
    else:center=np.zeros(3)
    reference=part.reference or chosen.get(slot)
    points=[];refs=[];indices=[];weights=[]
    visible=kit.active({**kit.defaults,**chosen})
    world=_world(doc)
    for it in kit.nodes:
        i=it["node"]
        if i not in world:continue
        node=doc["nodes"][i]
        needed=part.fit=="surface" and it["slot"]==slot and it["choice"]==reference
        if not needed and i not in visible:continue
        for primitive in doc["meshes"][node["mesh"]]["primitives"]:
            attrs=primitive["attributes"]
            p=base.accessor(attrs["POSITION"])
            if "skin" not in node:p=_points(p,world[i])
            points.extend([p.min(0),p.max(0)])
            if needed:
                if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs or "skin" not in node:
                    raise ValueError("Choose a reference part attached to the skeleton.")
                refs.append(p)
                indices.append(base.accessor(attrs["JOINTS_0"],False).astype(np.int32))
                weights.append(base.accessor(attrs["WEIGHTS_0"]))
    if not points:raise ValueError("The receiving asset needs visible geometry.")
    height=max(np.ptp(points,axis=0))
    if height<1.e-7:raise ValueError("The receiving mesh has zero size.")
    if not rig:center=(np.max(points,axis=0)+np.min(points,axis=0))*.5
    if part.fit=="surface":
        if not refs:raise ValueError("Choose a skinned style in the destination group as the fitting reference.")
        ref=np.concatenate(refs)
        ids=np.concatenate(indices)
        w=np.concatenate(weights)
        if ids.max()>=len(rig.joints) or ids.min()<0:raise ValueError("Invalid reference weights.")
        tree=cKDTree(ref)

    pieces=[]
    total=0
    for i,matrix in _world(src.j).items():
        node=src.j["nodes"][i]
        if "mesh" not in node:continue
        for p in src.j["meshes"][node["mesh"]]["primitives"]:
            if p.get("mode",4)!=4 or p.get("targets") or p.get("extensions"):
                raise ValueError("Use an uncompressed triangle GLB without morph targets as a new part.")
            attrs=p["attributes"]
            total+=src.j["accessors"][attrs["POSITION"]]["count"]
            if total>750000:raise ValueError("Use a new part below 750,000 vertices.")
            pos=src.accessor(attrs["POSITION"])
            if "skin" in node:
                if part.fit=="authored" and not rig:raise ValueError("A skinned part requires a matching rig.")
                matrix=np.eye(4)
            pieces.append((p,matrix,_points(pos,matrix),node.get("skin")))
    if not pieces:raise ValueError("No visible geometry in that part.")
    verts=np.concatenate([p for _,_,p,_ in pieces])
    limits=np.ptp(verts,axis=0)
    if not np.isfinite(verts).all() or limits.max()<1.e-7:raise ValueError("Invalid geometry in that part.")
    move=height*np.asarray(part.offset)
    pivot=(verts.min(0)+verts.max(0))*.5
    if part.fit=="surface":
        extent=np.ptp(ref,axis=0)
        stretch=np.where(limits>limits.max()*.01,extent/np.maximum(limits,1.e-9),extent.max()/limits.max())
        stretch=np.maximum(stretch,.00001)*part.scale
        target=(ref.min(0)+ref.max(0))*.5+move
    elif part.fit=="anchor":
        stretch=part.scale*height*part.size/limits.max()
        target=center+move
    else:
        stretch=part.scale
        target=pivot+move
    linear=Rotation.from_euler("xyz",part.rotation,degrees=True).as_matrix()*stretch
    output=[]
    data=bytearray(kit.buf)
    materials={};textures={};images={};samplers={}

    def append(key,value):
        array=doc.setdefault(key,[])
        array.append(value)
        return len(array)-1

    def add_view(bytes_):
        if len(data)+len(bytes_)>MAX_FILE:raise ValueError("This kit would exceed 128 MiB.")
        data.extend(bytes(-len(data)%4))
        index=append("bufferViews",dict(buffer=0,byteOffset=len(data),byteLength=len(bytes_)))
        data.extend(bytes_)
        return index

    def put(values,kind,component=5126,bounds=False):
        a=np.asarray(values,dtype={5126:"<f4",5125:"<u4",5123:"<u2"}[component])
        if not np.isfinite(a).all():raise ValueError("A part has invalid mesh data.")
        acc=dict(bufferView=add_view(a.tobytes()),type=kind,count=len(a),componentType=component)
        if bounds:acc.update(min=a.min(0).tolist(),max=a.max(0).tolist())
        return append("accessors",acc)

    def tex(k):
        if k not in textures:
            t=copy.deepcopy(src.j["textures"][k])
            if "source" not in t or "extensions" in t:raise ValueError("Use embedded JPEG or PNG textures.")
            i=t["source"]
            if i not in images:
                im=copy.deepcopy(src.j["images"][i])
                im["bufferView"]=add_view(src.view_bytes(im["bufferView"]))
                images[i]=append("images",im)
            t["source"]=images[i]
            if "sampler" in t:
                s=t["sampler"]
                if s not in samplers:samplers[s]=append("samplers",copy.deepcopy(src.j["samplers"][s]))
                t["sampler"]=samplers[s]
            textures[k]=append("textures",t)
        return textures[k]

    def material(k):
        if k not in materials:
            m=copy.deepcopy(src.j["materials"][k]) if k is not None else {}
            def visit(o):
                for key,val in o.items():
                    if not isinstance(val,dict):continue
                    if key.lower().endswith("texture") and "index" in val:val["index"]=tex(val["index"])
                    elif key!="extras":visit(val)
            visit(m)
            label=f"{style[:36]} {len(materials)+1}"
            m["extras"]={"evaniTint":label}
            m["name"]=label
            materials[k]=append("materials",m)
        return materials[k]

    for p,matrix,original,skin in pieces:
        old=p["attributes"]
        xyz=(original-pivot)@linear.T+target
        attrs={"POSITION":put(xyz,"VEC3",bounds=True)}
        xform=linear@matrix[:3,:3]
        for name,idx in old.items():
            if name in ("NORMAL","TANGENT"):
                a=src.accessor(idx)
                v=a[:,:3]@(np.linalg.inv(xform) if name=="NORMAL" else xform.T)
                v/=np.maximum(np.linalg.norm(v,axis=1,keepdims=True),1.e-10)
                if name=="TANGENT":v=np.column_stack([v,a[:,3]*np.sign(np.linalg.det(xform))])
                attrs[name]=put(v,"VEC"+str(v.shape[1]))
            elif name.startswith(("TEXCOORD_","COLOR_")):
                arr=src.accessor(idx)
                attrs[name]=put(arr,"VEC"+str(arr.shape[1]))
        if rig:
            if part.fit=="surface":
                pairs=[transfer_weights(tree,b,ids,w,len(rig.joints)) for b in np.array_split(xyz,max(1,math.ceil(len(xyz)/4000)))]
                joints,values=(np.concatenate(seq) for seq in zip(*pairs))
            elif skin is not None and part.fit=="authored":
                source_rig=Rig(part_path)
                remap=np.array([rig.joints.index(rig.index(source_rig.names[j])) for j in source_rig.joints])
                if not np.allclose(source_rig.bind,rig.bind[remap],atol=1.e-4):
                    raise ValueError("The bind poses differ. Fit to a reference instead.")
                joints=remap[src.accessor(old["JOINTS_0"],False)]
                values=src.accessor(old["WEIGHTS_0"])
            else:
                joints=np.zeros((len(xyz),4),int);joints[:,0]=rig.joints.index(joint)
                values=np.zeros((len(xyz),4));values[:,0]=1.
            attrs["JOINTS_0"]=put(joints,"VEC4",5123)
            attrs["WEIGHTS_0"]=put(values,"VEC4")
        triangles=src.accessor(p["indices"],False).reshape(-1,3) if "indices" in p else np.arange(len(xyz)).reshape(-1,3)
        if np.max(triangles)>=len(xyz):raise ValueError("A triangle index lies beyond the supplied part.")
        if np.linalg.det(xform)<0:triangles=triangles[:,::-1]
        output.append(dict(attributes=attrs,indices=put(triangles.ravel(),"SCALAR",5125 if len(xyz)>=65535 else 5123),
                           material=material(p.get("material"))))
    for name in src.j.get("extensionsUsed",[]):
        if name.startswith("KHR_materials_") or name=="KHR_texture_transform":
            extensions=doc.setdefault("extensionsUsed",[])
            if name not in extensions:extensions.append(name)
    name=slot+"::"+style
    node={"name":name,"mesh":append("meshes",dict(name=name,primitives=output)),"extras":{"evaniPart":dict(slot=slot,choice=style)}}
    if rig:node["skin"]=0
    doc["scenes"][doc.get("scene",0)]["nodes"].append(append("nodes",node))
    if slot not in kit.options:kit.meta["slots"].append(dict(name=slot,optional=True,colors=[]))
    doc.setdefault("extras",{})["evaniKit"]={**kit.meta,"look":dict(parts=kit.defaults,colors=kit.initial)}
    doc["buffers"][0]["byteLength"]=len(data)
    return Kit(doc,data,kit.name)
