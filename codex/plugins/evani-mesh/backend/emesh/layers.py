"""Joint timing and additive adjustments shared by baked and procedural clips.

The editor shows 30 fps. Times in this module are frame coordinates. Each row
maps presentation time back to its own source without moving sibling tracks.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial.transform import Rotation

from .motion import correction_curve, display_name, slerp, unit


def timing_maps(rig, rows, end):
    result={}
    if sum(len(r.get("points",[])) for r in rows or ()) > 10000:
        raise ValueError("This clip contains too many timing points.")
    for row in rows or ():
        j=rig.index(row["node"])
        shift=row.get("shift",0)
        if j in result or type(shift) is not int or abs(shift)>=end:
            raise ValueError("Use one timing track per joint and a shift shorter than the clip.")
        pairs=np.asarray([(0,0),*row.get("points",[]),(end,end)],float)
        if (pairs.ndim!=2 or pairs.shape[1]!=2 or not np.isfinite(pairs).all()
                or np.any(np.diff(pairs,axis=0)<=0) or np.any(pairs[:,0]%1)):
            raise ValueError("Timing points must be in order and inside the clip.")
        result[j]=np.interp(np.arange(end+1)-shift,pairs[:,0],pairs[:,1])
    return result


def _ease(t):
    t=np.clip(t,0.,1.)
    return (t*t*(3.-2.*t))[:,None]


def offsets(keys,frames,end,position=False):
    """Match web/src/motion.js. Held keys stay active across the source motion."""
    frames=np.asarray(frames,float)
    ordered=sorted(keys,key=lambda k:k["frame"])
    global_keys=[]
    local=[]
    for k in ordered:
        f=k["frame"]
        if not 0<=f<=end or not 0<=k.get("blend",8)<=3600:
            raise ValueError("A key falls outside the clip or has an invalid blend.")
        scope=k.get("scope")
        if scope=="clip":
            global_keys.append({**k,"blend":0,"scope":None})
        elif scope in ("from","range","nearby"):
            local.append(k)
        else:
            raise ValueError("Use one duration setting for each adjustment key.")
    # Interpolate distant whole-clip keys directly, holding the first and last poses.
    if not position:
        out=correction_curve(global_keys,frames,end)
    elif not global_keys:
        out=np.zeros((len(frames),3))
    else:
        ts=np.array([k["frame"] for k in global_keys])
        values=np.array([k["translation"] for k in global_keys],float)
        if len(ts)==1:
            out=np.tile(values[0],(len(frames),1))
        else:
            i=np.clip(np.searchsorted(ts,frames,side="right")-1,0,len(ts)-2)
            weight=_ease((frames-ts[i])/(ts[i+1]-ts[i]))
            out=values[i]+(values[i+1]-values[i])*weight
    previous=-1
    for k in local:
        f=k["frame"]
        a=b=f
        if k["scope"]=="range":
            a,b=k.get("start"),k.get("stop")
            if a is None or b is None or not 0<=a<=f<=b<=end:
                raise ValueError("The held range must include its key and stay inside the clip.")
        elif k["scope"]=="from":
            b=end
        fade=k.get("blend",8)
        # Later corrections can overlap, but must never erase the preceding key.
        left=max(previous,a-fade)
        a=max(a,previous+1)
        right=b+fade
        mask=(frames>left if left<a else frames>=a) & (frames<right if right>b else frames<=b)
        x=frames[mask]
        w=np.ones_like(x)
        if a>left:
            w=np.minimum(w,(x-left)/(a-left))
        if right>b:
            w=np.minimum(w,(right-x)/(right-b))
        if position:
            out[mask]+=(np.asarray(k["translation"],float)-out[mask])*_ease(w)
        else:
            q=unit(np.asarray(k["rotation"],float))
            out[mask]=slerp(out[mask],q,_ease(w))
        previous=f
    return out


def _swivel(pose,upper,middle,tip,local):
    # A swivel is an angle about the current upper-to-tip line. Recompute that
    # axis at each sample. A fixed pair of bone offsets would let the tip drift.
    a,b,c=pose[upper],pose[middle],pose[tip]
    elbow=Rotation.from_quat(b["rotation"])
    axis=a["scale"]*(b["translation"]+elbow.apply(b["scale"]*c["translation"]))
    length=np.linalg.norm(axis,axis=1,keepdims=True)
    axis=axis/np.maximum(length,1.e-10)
    if np.max(abs(local[:,1:3]))>1.e-6:
        raise ValueError("A swivel key needs a single bend angle.")
    angle=2*np.arctan2(local[:,0],local[:,3])
    swivel=Rotation.from_rotvec(axis*angle[:,None])
    a["rotation"]=(Rotation.from_quat(a["rotation"])*swivel).as_quat()
    # Preserve the orientation of a waving hand, planted foot or gripping palm.
    c["rotation"]=(elbow.inv()*swivel.inv()*elbow*Rotation.from_quat(c["rotation"])).as_quat()


def apply_offsets(rig,pose,keys,end):
    changed=set()
    groups={}
    seen=set()
    for k in keys or ():
        j=rig.index(k["node"])
        if not k.get("scope"):
            if k.get("owner") is not None or k.get("mode"):
                raise ValueError("Choose where to apply the adjustment.")
            group=(0,j,j,-1)
        else:
            owner=rig.index(k["owner"])
            mode=k.get("mode")
            if mode not in ("rotate","move","pin","translate"):
                raise ValueError("Choose a joint edit mode.")
            kind=("rotate","move","pin","translate").index(mode)
            if (kind in (0,3) and owner!=j) or (kind in (1,2) and rig.parents.get(owner)!=j):
                raise ValueError("This adjustment does not match the joint's parent.")
            if kind==3 and (rig.parents.get(j) in rig.joints or k.get("translation") is None):
                raise ValueError("Position keys require a root joint and a translation.")
            if k.get("upper") is not None and (kind!=1 or rig.parents.get(j) not in rig.joints):
                raise ValueError("An articulated move requires a two-bone chain.")
            tip=-1
            if kind==2:
                tip=rig.index(k["tip"])
                if rig.parents.get(tip)!=owner:
                    raise ValueError("The pin must be the next joint on this limb.")
            group=(kind,j,owner,tip)
        index=group+(k["frame"],)
        if index in seen:
            raise ValueError("Two corrections occupy the same key. Move one by a frame.")
        seen.add(index)
        groups.setdefault(group,[]).append(k)

    frames=np.arange(end+1)
    for (kind,j,owner,tip),items in sorted(groups.items()):
        if kind==3:
            pose[j]["translation"]+=offsets(items,frames,end,position=True)
            changed.add((j,"translation"))
            continue
        if kind==1 and any(k.get("upper") is not None for k in items):
            upper=rig.parents[j]
            additional=[{**k,"rotation":k.get("upper") or [0.,0.,0.,1.]} for k in items]
            pose[upper]["rotation"]=(Rotation.from_quat(pose[upper]["rotation"])*
                                    Rotation.from_quat(offsets(additional,frames,end))).as_quat()
            changed.add((upper,"rotation"))
        delta=correction_curve(items,frames,end)
        if kind==2:
            _swivel(pose,j,owner,tip,delta)
            changed.add((tip,"rotation"))
        else:
            pose[j]["rotation"]=(Rotation.from_quat(pose[j]["rotation"])*Rotation.from_quat(delta)).as_quat()
        changed.add((j,"rotation"))
    return changed


def edit_info(rig,source,keys,timing,end):
    """Portable optional metadata. Unaware viewers just play the baked animation."""
    if not (timing or keys) or any(not k.get("scope") for k in keys or ()):
        return None
    return {"version":1,"source":source,"frames":end,
            "sourceName":display_name(rig.clips[source],source) if source is not None else None,
            "keys":[{k:v for k,v in item.items() if v is not None} for item in keys or ()],
            "timing":timing or []}
