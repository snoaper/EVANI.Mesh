"""Topology and skinned motion diagnostics, plus a bounded biped-foot repair.

Measure the geometry in the GLB directly. Floor grid rendering has no effect on
these results. Revision outputs keep the input model and clip data intact.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .codegen.glbread import Glb, CT
from .colour_match import _write_glb
from .motion import FPS, Rig, display_name
from . import shoulder, elbows

MAX_FACES = 1_000_000


def topology(p, triangles):
    """Weld coincident UV-seam positions for topology counts only."""
    p=np.asarray(p,dtype=np.float32)
    if not np.isfinite(p).all():
        raise ValueError("This model has non-finite vertex positions.")
    if triangles.min()<0 or triangles.max()>=len(p):
        raise ValueError("An index is outside the vertex buffer.")
    scale=max(float(np.ptp(p,axis=0).max()),1e-8)
    q=np.round((p-p.min(0))*(1e6/scale)).astype(np.int32)
    _,inv=np.unique(q.view(np.dtype((np.void,12))).ravel(),return_inverse=True)
    welded=inv[triangles]
    a,b,c=p[triangles].transpose(1,0,2)
    area=np.linalg.norm(np.cross(b-a,c-a),axis=1)
    n=int(inv.max()+1)
    lhs=welded.ravel()
    rhs=welded[:,[1,2,0]].ravel()
    edges,counts=np.unique(np.minimum(lhs,rhs)*np.int64(n)+np.maximum(lhs,rhs),return_counts=True)
    rows,cols=edges//n,edges%n
    valid=rows!=cols
    graph=coo_matrix((np.ones(valid.sum(),np.uint8),(rows[valid],cols[valid])),shape=(n,n)).tocsr()
    parts,labels=connected_components(graph,directed=False)
    return {"vertices":len(p),"welded_vertices":n,"triangles":len(triangles),"parts":int(parts),
            "open_edges":int(((counts==1)&valid).sum()),"nonmanifold_edges":int(((counts>2)&valid).sum()),
            "degenerate_faces":int((area<=scale**2 * 1e-12).sum()),
            "bounds":np.ptp(p,axis=0).round(5).tolist()}


def primitive_data(glb):
    for mi,mesh in enumerate(glb.j.get("meshes",[])):
        for pi,prim in enumerate(mesh["primitives"]):
            if prim.get("mode",4)!=4:
                continue
            attrs=prim["attributes"]
            p=glb.accessor(attrs["POSITION"])
            ids=glb.accessor(prim["indices"]).reshape(-1) if "indices" in prim else np.arange(len(p))
            if len(ids)%3 or len(ids)==0 or len(ids)>MAX_FACES*3:
                raise ValueError("Analyze one triangle mesh of up to a million faces per primitive.")
            yield mi,pi,attrs,p,ids.reshape(-1,3).astype(np.int64)


def scan_mesh(glb):
    data=[]
    for mi,pi,attrs,p,f in primitive_data(glb):
        data.append(topology(p,f))
    if not data:
        raise ValueError("No uncompressed triangles to analyze.")
    return {**{k:sum(item[k] for item in data) for k in data[0] if k!="bounds"},
            "primitives":len(data),"materials":len(glb.j.get("materials",[])),
            "textures":len(glb.j.get("textures",[])), "bounds":data[0]["bounds"] if len(data)==1 else None}


def biped_indices(rig):
    names={re.sub(r"[^a-z0-9]","",name.lower()):i for i,name in enumerate(rig.names.values())}
    def bone(*labels):
        for label in labels:
            for name,index in names.items():
                if name in (label, "mixamorig"+label):
                    return index
        return None
    legs=[]
    for side in ("left","right"):
        hip=bone(side+"upleg",side+"thigh",side+"upperleg")
        knee=bone(side+"leg",side+"lowerleg",side+"shin")
        ankle=bone(side+"foot",side+"ankle")
        toe=bone(side+"toebase",side+"toes",side+"toe")
        if None in (hip,knee,ankle):
            return None
        if rig.parents.get(rig.joints[ankle])!=rig.joints[knee]:
            return None
        legs.append((hip,knee,ankle,toe))
    return legs


def ankle_masks(rig, pos, joints, weights):
    """Assign sides from rest-space ankle geometry, independent of vertex weights."""
    legs=biped_indices(rig)
    if not legs:
        return []
    bind=np.linalg.inv(rig.bind)[:,:3,3].astype(float)
    axes=bind[legs[0][2]]-bind[legs[1][2]]
    axes[1]=0
    axes[2]=0   # Evani's front faces +Z, while foot depth varies substantially.
    height=np.ptp(pos[:,1])
    if height < 1e-7 or np.linalg.norm(axes)<.045*height:
        return []
    axes/=np.linalg.norm(axes)
    # Use the main gap between the boots, as ankle locations can be far from their sole centres.
    knee_y=min(bind[l[1],1] for l in legs)
    if knee_y > pos[:,1].min()+.48*height:
        return []
    midpoint=.5*(bind[legs[0][2]]+bind[legs[1][2]])
    lateral=(pos-midpoint)@axes
    low=pos[:,1] < pos[:,1].min()+.075*height
    xs=np.sort(lateral[low])
    if len(xs)<40:
        return []
    centers=(xs[1:]+xs[:-1])*.5
    gap=np.where(np.abs(centers)<.10*height,np.diff(xs),-1.)
    if gap.max()<.002*height:
        return []
    divide=centers[gap.argmax()]
    masks=[]
    for i,(hip,knee,ankle,toe) in enumerate(legs):
        ankle_y=bind[ankle,1]
        shin=bind[knee,1]-ankle_y
        if shin<=.04*height or not 0 < (ankle_y-pos[:,1].min())/height < .24:
            return []
        own=(lateral>divide) if i==0 else (lateral<=divide)
        # Exclude an outstretched hand or held object alongside a knee.
        close=np.abs(pos[:,0]-bind[ankle,0])<.17*height
        below=own & close & (pos[:,1] < ankle_y+.98*shin)
        if below.sum()<24:
            return []
        opposite=[v for v in legs[1-i] if v is not None]
        across=(np.isin(joints,opposite)*weights).sum(1)
        masks.append({"side":("Left","Right")[i],"below":below,"across":across,
                      "affected":below & (across>.001),"foot":ankle,"toe":toe,
                      "leg":knee,"up":hip,"height":(pos[:,1]-ankle_y)/shin})
    return masks


def hand_masks(rig, pos, triangles, joints, weights):
    """Keep fingers from borrowing leg weights when the hands rest beside the hips.

    Split the welded surface just below the shoulder. Require a separate,
    predominantly arm-driven component with an actual hand on it. If the arm
    touches the torso or the pose is ambiguous, leave it alone.
    """
    legs=biped_indices(rig)
    if not legs:
        return []
    names={re.sub(r"[^a-z0-9]","",name.lower()).removeprefix("mixamorig"):i
           for i,name in enumerate(rig.names.values())}
    bind=np.linalg.inv(rig.bind)[:,:3,3]
    h=np.ptp(pos[:,1])
    if h < 1e-6:
        return []
    arms=[]
    for side in ("left","right"):
        ids=[names.get(side+n) for n in ("arm","forearm","hand")]
        if None in ids:
            return []
        arms.append(ids)
    y=min(bind[arm[0],1] for arm in arms)-h*.06
    welded,inv=np.unique(pos,axis=0,return_inverse=True)
    faces=inv[triangles]
    a,b=faces.ravel(),faces[:,[1,2,0]].ravel()
    keep=(welded[a,1]<y)&(welded[b,1]<y)
    graph=coo_matrix((np.ones(int(keep.sum()),np.uint8),(a[keep],b[keep])),shape=(len(welded),)*2)
    count,label=connected_components(graph,directed=False)
    components=label[inv]
    sizes=np.bincount(components,minlength=count)
    leg_ids=[j for leg in legs for j in leg if j is not None]
    leg=(np.isin(joints,leg_ids)*weights).sum(1)
    result=[]
    for arm in arms:
        own=(np.isin(joints,arm)*weights).sum(1)
        hand=((joints==arm[-1])*weights).sum(1)
        drive=np.bincount(components,weights=own,minlength=count)
        reach=np.bincount(components,weights=hand,minlength=count)
        region=((drive>sizes*.55)&(reach>12)&(sizes>35))[components] & (pos[:,1]<y)
        invalid=region & (leg>.001)
        if invalid.any():
            result.append((region,invalid,arm,leg_ids))
    return result


def attributes(rig, attrs):
    joints=rig.glb.accessor(attrs["JOINTS_0"],False).astype(np.int32)
    weights=rig.glb.accessor(attrs["WEIGHTS_0"]).astype(np.float32)
    if (joints.max()>=len(rig.joints) or joints.min()<0 or weights.min()<0 or
            not np.isfinite(weights).all() or joints.shape!=weights.shape):
        raise ValueError("Invalid skin joint indices or weights.")
    return joints,weights


def skin_batches(p,joints,weights):
    # Collect each joint's contributions once. Allocation per frame scales with vertices, not bones.
    groups=[]
    for j in np.unique(joints):
        w=(weights*(joints==j)).sum(1)
        idx=np.flatnonzero(w>1e-7)
        if len(idx):
            groups.append((int(j),idx,np.column_stack([p[idx],np.ones(len(idx),np.float32)])*w[idx,None]))
    return groups


def deformed(matrices,groups,n):
    out=np.zeros((n,3),np.float32)
    for j,idx,v in groups:
        out[idx]+=v @ matrices[j,:3,:].T
    return out


def motions(rig, mesh, pi, p, f, joints, weights, masks, selected=None):
    """Find severe edge stretches and ground crossings across the actual clip poses."""
    # Keep one representative of each undirected edge. Ignore almost zero-length edges.
    edges=np.column_stack([f.ravel(), f[:,[1,2,0]].ravel()])
    edges.sort(axis=1)
    e=np.unique(edges[:,0]*np.int64(len(p))+edges[:,1])
    a,b=e//len(p),e%len(p)
    height=max(float(np.ptp(p[:,1])),1e-6)
    rest=np.linalg.norm(p[a]-p[b],axis=1)
    keep=rest>height*.00025
    a,b,rest=a[keep],b[keep],rest[keep]
    if len(a)==0:
        return []
    # Bound scan time on high-resolution imports. Include all edges on a normal Evani output.
    step=max(1,math.ceil(len(a)/340000))
    a,b,rest=a[::step],b[::step],rest[::step]
    groups=skin_batches(p,joints,weights)
    ground=float(p[:,1].min())
    low=p[:,1] < ground+.015*height
    stats=[]
    arm_sections=elbows.sections(rig,p,f,joints,weights)
    choices=range(min(16,len(rig.clips))) if selected is None else [rig.clip_id(selected)]
    for ci in choices:
        if ci is None:
            continue
        duration=rig.duration(ci)
        frames=max(1,round(FPS*duration))
        samples=min(frames+1, 100 if len(p)<250000 else 48)
        times=np.linspace(0,duration,samples)
        world=rig.world(rig.sample(ci,times))
        matrices=(np.stack([world[j] for j in rig.joints],axis=1) @ rig.bind).astype(np.float32)
        maximum=0.
        worst_frame=0
        extreme=set()
        foot_extreme=set()
        ground_delta=0.
        max_ratio=0.
        hardest=[]
        for t,mat in zip(times,matrices):
            posed=deformed(mat,groups,len(p))
            dist=posed[a]-posed[b]
            length=np.sqrt(np.einsum("ij,ij->i",dist,dist))
            ratio=length/rest
            excess=length-rest
            significant=(ratio>2.5)&(excess>height*.008)
            bad=np.flatnonzero(significant)
            if len(bad):
                extreme.update(bad.tolist())
            foot_bad=bad[low[a[bad]]|low[b[bad]]]
            if len(foot_bad):
                foot_extreme.update(foot_bad.tolist())
            peak=float(excess.max()/height)
            max_ratio=max(max_ratio,float(ratio.max()))
            ground_delta=min(ground_delta,float((posed[:,1].min()-ground)/height))
            if peak>maximum:
                maximum=peak
                worst_frame=round(float(t)*FPS)
                pick=bad[np.argsort(-excess[bad])[:500]]
                hardest=np.unique(np.r_[a[pick],b[pick]]).tolist()
        elbow_checks=[check[0] for part in arm_sections if (check:=part.inspect(matrices,frames))]
        stats.append({"clip":display_name(rig.clips[ci],ci),"index":ci,"frames":frames,"samples":samples,"elbows":elbow_checks,
                      "worst_frame":worst_frame,"peak_growth_percent":round(maximum*100,3),
                      "max_ratio":round(max_ratio,2),"stretched_edges":len(extreme),
                      "sole_edges":len(foot_extreme),"floor_penetration_percent":round(abs(ground_delta)*100,3),
                      "mesh":mesh,"primitive":pi,"edge_stride":step,"hotspots":hardest})
    return stats


def analyze(path:Path, clip=None, scan=True):
    glb=Glb(path)
    geometry=scan_mesh(glb)
    report={"mesh":geometry,"clips":[],"skin":None,"can_repair":False,"issues":[]}
    for key,text in [("nonmanifold_edges","non-manifold edges"), ("open_edges","open edges"),
                     ("degenerate_faces","zero-area triangles")]:
        if geometry[key]:
            report["issues"].append(f"{geometry[key]:,} {text}")
    if not glb.j.get("skins"):
        return report
    if len(glb.j["skins"])!=1:
        report["issues"].append("Motion analysis requires one skeleton.")
        return report
    rig=Rig(path)
    info={"bones":len(rig.joints),"clips":len(rig.clips),"unweighted":0,"unnormalized":0,
          "opposite_leg_vertices":0,"hand_leg_vertices":0,"torso_arm_vertices":0,"feet":[],"overlays":[]}
    report["skin"]=info
    animated=[]
    for mi,pi,attrs,p,f in primitive_data(glb):
        if not {"JOINTS_0","WEIGHTS_0"} <= set(attrs):
            continue
        if "JOINTS_1" in attrs:
            report["issues"].append("Skipped a primitive with more than four weights per vertex.")
            continue
        j,w=attributes(rig,attrs)
        total=w.sum(1)
        info["unweighted"]+=int((total<.001).sum())
        info["unnormalized"]+=int((abs(total-1)>.002).sum())
        masks=ankle_masks(rig,p,j,w)
        for area in shoulder.regions(rig,p,j,w):
            affected=np.flatnonzero(area["affected"])
            info["torso_arm_vertices"]+=len(affected)
            info["overlays"].append({"mesh":mi,"primitive":pi,"vertices":affected[:4000].tolist()})
        for region,invalid,arm,_ in hand_masks(rig,p,f,j,w):
            affected=np.flatnonzero(invalid)
            info["hand_leg_vertices"]+=len(affected)
            info["overlays"].append({"mesh":mi,"primitive":pi,"vertices":affected[:4000].tolist()})
        for mask in masks:
            affected=np.flatnonzero(mask["affected"])
            count=len(affected)
            info["opposite_leg_vertices"]+=count
            info["feet"].append({"side":mask["side"],"vertices":int(mask["below"].sum()),
                                 "affected":count,"max_wrong_weight":round(float(mask["across"][mask["below"]].max()),4)})
            if count:
                info["overlays"].append({"mesh":mi,"primitive":pi,"vertices":affected[::max(1,math.ceil(count/4000))].tolist()})
        if scan:animated.append((mi,pi,p,f,j,w))
    if animated:
        # A shirt hem and a chin are not floors. Sample the whole character
        # in one bind space and map highlights back to the original primitives.
        count=0
        faces=[]
        ranges=[]
        for mesh,primitive,points,triangles,_,_ in animated:
            faces.append(triangles+count)
            ranges.append((mesh,primitive,count,count+len(points)))
            count+=len(points)
        p,j,w=(np.concatenate([part[k] for part in animated]) for k in (2,4,5))
        result=motions(rig,animated[0][0],animated[0][1],p,np.concatenate(faces),j,w,[],clip)
        for row in result:
            hot=np.asarray(row["hotspots"],int)
            groups=[]
            for mesh,primitive,start,stop in ranges:
                indices=hot[(hot>=start)&(hot<stop)]-start
                if len(indices):groups.append({"mesh":mesh,"primitive":primitive,"vertices":indices.tolist()})
            if groups:
                row.update(mesh=groups[0]["mesh"],primitive=groups[0]["primitive"],hotspots=groups[0]["vertices"])
            row["overlays"]=groups
        report["clips"]=result
    report["can_repair"]=info["opposite_leg_vertices"]+info["hand_leg_vertices"]+info["torso_arm_vertices"]>0
    if info["torso_arm_vertices"]:
        report["issues"].append(f'{info["torso_arm_vertices"]:,} torso vertices follow a separate arm')
    if info["opposite_leg_vertices"]:
        report["issues"].append(f'{info["opposite_leg_vertices"]:,} lower-leg vertices follow the opposite leg')
    if info["hand_leg_vertices"]:
        report["issues"].append(f'{info["hand_leg_vertices"]:,} vertices on separate arms follow the legs')
    if info["unweighted"]:
        report["issues"].append(f'{info["unweighted"]:,} unweighted vertices')
    if info["unnormalized"]:
        report["issues"].append(f'{info["unnormalized"]:,} vertices with unnormalized weights')
    for row in report["clips"]:
        for check in row.get("elbows",[]):
            report["issues"].append(f'{row["clip"]} shows a possible fold on the {check["side"].lower()} elbow '
                                    f'at frame {check["frame"]} ({check["affected"]} triangles).')
        if row["stretched_edges"]:
            report["issues"].append(f'{row["clip"]} has {row["stretched_edges"]:,} flagged edges. '
                                    f'Inspect frame {row["worst_frame"]}.')
        if row["floor_penetration_percent"]>.05:
            report["issues"].append(f'{row["clip"]} dips {row["floor_penetration_percent"]:.2f}% '
                                    'of model height below the rest floor.')
    if len(rig.clips)>16 and clip is None:
        report["issues"].append("The first 16 clips were sampled. Select another clip to scan it.")
    return report


def patch_accessor(glb,binary,index,values):
    a=glb.j["accessors"][index]
    if "sparse" in a or a["type"]!="VEC4":
        raise ValueError("Repair requires nonsparse joint and weight data.")
    v=glb.j["bufferViews"][a["bufferView"]]
    dtype=np.dtype(CT[a["componentType"]])
    target=np.ndarray((a["count"],4),dtype=dtype,buffer=binary,
                      offset=v.get("byteOffset",0)+a.get("byteOffset",0),
                      strides=(v.get("byteStride",4*dtype.itemsize),dtype.itemsize))
    if a.get("normalized") and dtype.kind=="u":
        limit=np.iinfo(dtype).max
        raw=np.rint(values*limit).astype(np.int64)
        raw[np.arange(len(values)),np.argmax(values,axis=1)]+=limit-raw.sum(1)
        values=raw
    target[:]=values
    if "min" in a:
        a["min"]=target.min(axis=0).tolist()
    if "max" in a:
        a["max"]=target.max(axis=0).tolist()


def stabilize_outline(rig,p,faces,joints,weights):
    """Keep broad chests on the spine instead of a nearby moving forearm.

    Limit this to our outline-fitted bipeds. At the shoulder seam blend by
    actual surface connectivity, including coincident vertices at UV cuts.
    """
    names={name:i for i,name in enumerate(rig.names.values())}
    needed=("LeftArm","RightArm","Spine2","Hips","LeftForeArm","RightForeArm")
    if not all(name in names for name in needed) or len(rig.joints)>32 or len(p)>400000:
        return 0
    bind=np.linalg.inv(rig.bind)[:,:3,3]
    center=bind[names["Hips"]]
    shoulders=bind[[names["LeftArm"],names["RightArm"]]]
    half=abs(shoulders[0,0]-shoulders[1,0])*.5
    if half<1e-5:
        return 0
    span=shoulders[:,1].mean()-center[1]
    if span<=0:
        return 0
    dist=np.abs(p[:,0]-center[0])/half
    level=(p[:,1]-center[1])/span
    arm_ids=[idx for name,idx in names.items() if name.endswith(("Arm","Hand"))]
    influences=np.zeros((len(p),len(names)),np.float32)
    np.add.at(influences,(np.arange(len(p))[:,None],joints),weights)
    blend=np.clip((.99-dist)/.27,0,1)*np.clip((level-.01)/.23,0,1)*np.clip((1.36-level)/.13,0,1)
    transfer=influences[:,arm_ids]*blend[:,None]
    influences[:,arm_ids]-=transfer
    influences[:,names["Spine2"]]+=transfer.sum(1)
    # Smooth nearby vertices along the welded surface only. No spatial
    # neighbours from other disconnected limbs can enter the average.
    points,inv=np.unique(p,axis=0,return_inverse=True)
    n=len(points)
    matrix=np.zeros((n,len(names)),np.float32)
    np.add.at(matrix,inv,influences)
    matrix/=np.maximum(1e-8,matrix.sum(1,keepdims=True))
    f=inv[faces]
    a,b=f.ravel(),f[:,[1,2,0]].ravel()
    graph=coo_matrix((np.ones(len(a),np.float32),(a,b)),shape=(n,n)).tocsr()
    graph=graph+graph.T
    graph.data[:]=1.
    denom=np.asarray(graph.sum(axis=1)).reshape(-1,1)
    at=points[:,1]>center[1]-.12*span
    for _ in range(9):
        averaged=(graph@matrix+matrix)/(denom+1)
        matrix[at]=matrix[at]*.35+averaged[at]*.65
    ix=at[inv]
    rows=matrix[inv[ix]]
    ids=np.argsort(-rows,axis=1)[:,:4]
    joints[ix]=ids
    weights[ix]=np.take_along_axis(rows,ids,axis=1)
    return int(np.count_nonzero(transfer.sum(1)>.001))


def center_ankles(rig, binary, p):
    """Recenter misplaced pivots on the shins of our oversized-boot template.

    An outline depth ray can hit the front of a hollow shoe. Change bind
    translations and all corresponding animation translations together.
    Never do this to arbitrary third-party skeletons or authored IK.
    """
    legs=biped_indices(rig)
    if not legs or "inverseBindMatrices" not in rig.skin:
        return []
    world=np.linalg.inv(rig.bind).astype(float)
    shifted=world.copy()
    h=float(np.ptp(p[:,1]))
    changed=[]
    for hip,knee,ankle,toe in legs:
        base=world[ankle,:3,3]
        above=world[knee,:3,3]
        shin=above[1]-base[1]
        mids=p[(np.abs(p[:,0]-base[0])<.078*h) & (np.abs(p[:,1]-(base[1]+.51*shin))<.021*h)]
        if len(mids)<24:continue
        depth=float(np.percentile(mids[:,2],[8,92]).mean())
        if abs(depth-base[2]) < .033*h:continue
        shifted[ankle,2,3]=depth
        cross=p[(np.abs(p[:,0]-above[0])<.061*h) & (np.abs(p[:,1]-above[1])<.012*h)]
        if len(cross)>24:
            shifted[knee,2,3]=float(np.percentile(cross[:,2],[8,92]).mean())
        if toe is not None:
            shifted[toe,2,3]=depth+(world[toe,2,3]-base[2])
        changed.append(rig.names[rig.joints[ankle]])
    if not changed:
        return []
    def data(index,n):
        a=rig.doc["accessors"][index]
        v=rig.doc["bufferViews"][a["bufferView"]]
        if a["componentType"]!=5126:
            raise ValueError("This rig needs floating-point bind and translation channels.")
        return np.ndarray((a["count"],n),dtype='<f4',buffer=binary,
               offset=v.get("byteOffset",0)+a.get("byteOffset",0),strides=(v.get("byteStride",n*4),4))
    data(rig.skin["inverseBindMatrices"],16)[:]=np.linalg.inv(shifted).transpose(0,2,1).reshape(-1,16)
    offsets={}
    for i,node in enumerate(rig.joints):
        parent=rig.parents.get(node)
        if parent not in rig.joints:continue
        parent_index=rig.joints.index(parent)
        before=np.linalg.inv(world[parent_index])@world[i]
        after=np.linalg.inv(shifted[parent_index])@shifted[i]
        offset=after[:3,3]-before[:3,3]
        if np.linalg.norm(offset)<1e-8:continue
        n=rig.nodes[node]
        n["translation"]=(np.asarray(n.get("translation",[0,0,0]))+offset).tolist()
        offsets[node]=offset
    seen={}
    for clip in rig.clips:
        for ch in clip["channels"]:
            j=ch["target"].get("node")
            if j not in offsets or ch["target"]["path"]!="translation": continue
            sampler=clip["samplers"][ch["sampler"]]
            ix=sampler["output"]
            if ix in seen:
                if seen[ix]!=j:
                    raise ValueError("Shared translation data needs manual calibration.")
                continue
            seen[ix]=j
            rows=data(ix,3)
            if sampler.get("interpolation")=="CUBICSPLINE":rows=rows[1::3]
            rows+=offsets[j]
            for bound in ["min","max"]:
                if bound in rig.doc["accessors"][ix]:
                    rig.doc["accessors"][ix][bound]=getattr(rows,bound)(axis=0).tolist()
    return changed


def repair_weights(path:Path, target:Path, *, outline=False):
    """Isolate clearly separated feet and hands that have cross-limb influences.

    Preserve the original accessor layout, topology, textures, bind transforms
    and all clips. A smooth shin transition avoids a rigid cut at the ankle.
    """
    if path.resolve()==target.resolve():
        raise ValueError("A repair requires a separate target.")
    rig=Rig(path)
    binary=bytearray(rig.glb.bin)
    corrected=0
    fingers=0
    stabilized=0
    centered=[]
    adjusted=0
    for mi,pi,attrs,p,f in primitive_data(rig.glb):
        if not {"JOINTS_0","WEIGHTS_0"} <= set(attrs) or "JOINTS_1" in attrs:
            continue
        joints,weights=attributes(rig,attrs)
        masks=ankle_masks(rig,p,joints,weights)
        hands=hand_masks(rig,p,f,joints,weights)
        feet=any(mask["affected"].any() for mask in masks)
        sides=shoulder.regions(rig,p,joints,weights)
        if not feet and not hands and not sides:
            continue
        for region,invalid,arm,leg_ids in hands:
            fingers+=int(invalid.sum())
            good=weights[invalid] * (~np.isin(joints[invalid],leg_ids))
            lost=good.sum(1)<.01
            good[lost,:]=0
            good[lost,0]=1
            joints[np.flatnonzero(invalid)[lost],0]=arm[-1]
            weights[invalid]=good/good.sum(1,keepdims=True)
        for mask in masks if feet else []:
            below=mask["below"]
            height=mask["height"][below]
            ix=np.flatnonzero(below)
            corrected+=int(mask["affected"].sum())
            # For oversized boots fit the heel, sole and cuff to one rigid foot.
            # Conventional characters retain their toe bend and a shorter cuff.
            onset, end=(.13,.97) if outline else (-.18,.55)
            t=np.clip((height-onset)/(end-onset),0,1)
            shin=t*t*(3-2*t)
            if not outline and mask["toe"] is not None:
                toe=(weights[below]*(joints[below]==mask["toe"])).sum(1)*(1-shin)
            else:
                toe=np.zeros(len(ix))
            own=[mask["foot"],mask["leg"],mask["toe"] or mask["foot"],mask["up"]]
            w=np.column_stack([1-shin-toe, shin, toe, np.zeros(len(ix))])
            # Blend into the existing, same-side shin weights before leaving the mask.
            outer=np.clip((height-.49)/.49,0,1)[:,None]
            old=np.column_stack([(weights[below]*(joints[below]==bone)).sum(1) for bone in own])
            if mask["toe"] is None:
                old[:,2]=0
            den=old.sum(1,keepdims=True)
            w=w*(1-outer)+np.where(den>1e-5,old/np.maximum(den,1e-9),w)*outer
            w=np.clip(w,0,1)
            w/=w.sum(1,keepdims=True)
            order=np.argsort(-w,axis=1)
            joints[below]=np.asarray(own)[order]
            weights[below]=np.take_along_axis(w,order,axis=1)
            adjusted+=len(ix)
        if sides:
            stabilized+=shoulder.stabilize(p,f,joints,weights,sides)
        if outline and not sides:
            stabilized+=stabilize_outline(rig,p,f,joints,weights)
        if outline:
            if feet and not centered:
                centered=center_ankles(rig,binary,p)
        kind=rig.doc["accessors"][attrs["WEIGHTS_0"]]["componentType"]
        cutoff=(.5 / np.iinfo(CT[kind]).max) if kind!=5126 else 1e-7
        weights[weights<=cutoff]=0
        joints[weights==0]=0
        weights/=np.maximum(1e-12,weights.sum(1,keepdims=True))
        patch_accessor(rig.glb,binary,attrs["JOINTS_0"],joints)
        patch_accessor(rig.glb,binary,attrs["WEIGHTS_0"],weights)
    if not corrected and not fingers and not stabilized:
        raise ValueError("No cross-limb weights were detected on clearly separated feet or arms.")
    _write_glb(target,rig.doc,bytes(binary))
    return {"opposite_leg_vertices_corrected":corrected, "lower_leg_vertices_adjusted":adjusted,
            "arm_vertices_corrected":fingers,"chest_vertices_stabilized":stabilized,"ankles_recentered":centered}


def protect_new_rig(path:Path, *, outline=False):
    """Isolate separated limbs and center off-axis joints on our own Blender output."""
    import tempfile
    from .pivots import relocate
    rig=Rig(path)
    if len(rig.doc["meshes"])!=1:
        return {}
    for _,_,attrs,p,faces in primitive_data(rig.glb):
        if not {"JOINTS_0","WEIGHTS_0"} <= attrs.keys() or "JOINTS_1" in attrs:
            continue
        j,w=attributes(rig,attrs)
        sides=shoulder.regions(rig,p,j,w)
        feet=any(mask["affected"].any() for mask in ankle_masks(rig,p,j,w))
        if not sides and not feet and not hand_masks(rig,p,faces,j,w):
            continue
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            candidate=Path(tmp)/"candidate.glb"
            changes=shoulder.center_pivots(p,sides)
            report=repair_weights(path,candidate,outline=outline)
            if changes:
                report["arm_pivots"]=relocate(candidate,candidate,changes)["moved"]
            if sides:
                report["elbows"]=elbows.check_new_arms(Rig(candidate),candidate)
            fresh=Rig(candidate)
            if fresh.joints!=rig.joints or len(fresh.clips)!=len(rig.clips):
                raise ValueError("Arm correction failed to retain the original rig.")
            candidate.replace(path)
            return report
    return {}


def correct_floor(path:Path,target:Path,clip_name=None):
    """Apply a common root lift only on frames where the soles dip below bind height."""
    rig=Rig(path)
    roots=[j for j in rig.joints if rig.parents.get(j) not in rig.joints]
    if len(roots)!=1 or not biped_indices(rig):
        raise ValueError("Floor correction needs a single upright biped root and named feet.")
    if not rig.clips or (len(rig.clips)>20 and not clip_name):
        raise ValueError("Choose one clip for floor correction on a rig with more than 20 clips.")
    selected_clip=rig.clip_id(clip_name) if clip_name else None
    if clip_name and selected_clip is None:
        raise ValueError("Choose an animation for floor correction.")
    root=roots[0]
    groups=[]
    floor=float("inf")
    for _,_,attrs,p,f in primitive_data(rig.glb):
        if "JOINTS_0" not in attrs or "JOINTS_1" in attrs:
            continue
        joints,weights=attributes(rig,attrs)
        masks=ankle_masks(rig,p,joints,weights)
        if not masks:
            continue
        selected=np.logical_or.reduce([m["below"] for m in masks])
        selected &= p[:,1] < p[:,1].min()+.055*np.ptp(p[:,1])
        if not selected.any():
            continue
        floor=min(floor,float(p[selected,1].min()))
        groups.append((skin_batches(p[selected],joints[selected],weights[selected]),int(selected.sum())))
    if not groups:
        raise ValueError("Could not isolate two soles for the floor measurement.")
    binary=bytearray(rig.glb.bin)
    doc=rig.doc
    counts={}

    def append(a,kind):
        a=np.asarray(a,dtype="<f4")
        binary.extend(b"\0"*((-len(binary))%4))
        doc["bufferViews"].append({"buffer":0,"byteOffset":len(binary),"byteLength":a.nbytes})
        binary.extend(a.tobytes())
        acc={"componentType":5126,"bufferView":len(doc["bufferViews"])-1,"count":len(a),"type":kind}
        if kind=="SCALAR":
            acc.update(min=[float(a.min())],max=[float(a.max())])
        doc["accessors"].append(acc)
        return len(doc["accessors"])-1

    for ci,clip in enumerate(rig.clips):
        if selected_clip is not None and ci!=selected_clip:
            continue
        duration=rig.duration(ci)
        n=round(duration*FPS)+1
        if duration>30 or n*len(rig.order)>120000:
            raise ValueError("Use shorter clips for floor correction.")
        times=np.linspace(0,duration,n)
        local=rig.sample(ci,times)
        world=rig.world(local)
        transforms=(np.stack([world[j] for j in rig.joints],axis=1)@rig.bind).astype(np.float32)
        delta=np.zeros((n,3))
        for i,mat in enumerate(transforms):
            low=min(float(deformed(mat,g,count)[:,1].min()) for g,count in groups)
            delta[i,1]=max(0,floor-low)
        if delta.max()<1e-5*rig.height:
            continue
        if delta.max()>.25*rig.height:
            raise ValueError("Floor mismatch too large for an automatic lift.")
        counts[display_name(clip,ci)]=int((delta[:,1]>1e-5*rig.height).sum())
        if root in rig.parents:
            parent=world[rig.parents[root]]
            delta=np.einsum("nij,nj->ni",np.linalg.inv(parent[:,:3,:3]),delta)
        track={"input":append(times,"SCALAR"),
               "output":append(local[root]["translation"]+delta,"VEC3"),
               "interpolation":"LINEAR"}
        channel=next((c for c in clip["channels"] if c["target"].get("node")==root
                      and c["target"]["path"]=="translation"),None)
        if channel is None:
            channel={"target":{"node":root,"path":"translation"}}
            clip["channels"].append(channel)
        if ("sampler" in channel and
                sum(c.get("sampler")==channel["sampler"] for c in clip["channels"])==1):
            clip["samplers"][channel["sampler"]]=track
        else:
            channel["sampler"]=len(clip["samplers"])
            clip["samplers"].append(track)
    if not counts and path.resolve()!=target.resolve():
        raise ValueError("No floor crossings were detected.")
    doc["buffers"][0]["byteLength"]=len(binary)
    _write_glb(target,doc,bytes(binary))
    return {"frames_lifted":counts}
