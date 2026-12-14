"""Portable motion templates. A template stores no mesh, textures or user paths.

The 22 named joints use Y-up world-space changes from bind orientation, plus
pelvis displacement. Conversion restores the receiving rig's pivots, bone axes
and limb lengths, even when the source and destination use different rest poses.
"""
from __future__ import annotations

import math
import re
from functools import cached_property, lru_cache

import numpy as np
from scipy.spatial.transform import Rotation as R

from .analysis import primitive_data, attributes, skin_batches, deformed
from .interactions import turn
from .motion import FPS, MAX_SECONDS, Rig, interpolate, unit

CENTRE=("Hips","Spine","Spine1","Spine2","Neck","Head")
LIMB=("Shoulder","Arm","ForeArm","Hand","UpLeg","Leg","Foot","ToeBase")
NAMES=CENTRE+tuple(side+part for side in ("Left","Right") for part in LIMB)
SLOT={name:i for i,name in enumerate(NAMES)}
REQUIRED={"Hips","Head"}|{s+p for s in ("Left","Right") for p in ("Arm","ForeArm","Hand","UpLeg","Leg","Foot")}
MIRROR=np.array([SLOT[n.replace("Left","Right") if n.startswith("Left") else n.replace("Right","Left")]
                 for n in NAMES])


def match(rig):
    raw={re.sub(r"[^a-z0-9]","",name.lower()):i for i,name in rig.names.items()}
    names={re.sub(r"^(mixamorig|armature|bip0*)[0-9]*","",name):i for name,i in raw.items()}
    def lookup(*keys):
        return next((names[k] for k in keys if k in names),None)
    meshy="spine02" in names and "spine" in names and "spine03" not in names and "spine1" not in names
    mapping={"Hips":lookup("hips","pelvis","hip"),"Head":lookup("head"),"Neck":lookup("neck","neck01")}
    if meshy:
        mapping.update(Spine=lookup("spine02"),Spine1=lookup("spine01"),Spine2=lookup("spine"))
    else:
        mapping.update(Spine=lookup("spine","spine01"),Spine1=lookup("spine1","spine02","chest"),
                       Spine2=lookup("spine2","spine03","upperchest"))
    for side in ["Left","Right"]:
        p=side.lower()
        s=p[0]
        for part,labels in {
            "Shoulder":("shoulder","clavicle","collar"),
            "Arm":("arm","upperarm"),"ForeArm":("forearm","lowerarm"),
            "Hand":("hand","wrist"),"UpLeg":("upleg","thigh","upperleg"),
            "Leg":("leg","lowerleg","shin","calf"),"Foot":("foot","ankle"),
            "ToeBase":("toebase","toes","ball","toe")
        }.items():
            mapping[side+part]=lookup(*(k for word in labels for k in (p+word,word+s,s+word,word+p)))
    found={k:v for k,v in mapping.items() if v is not None}
    missing=REQUIRED-set(found)
    if missing:
        raise ValueError("A biped with named limbs is required. Missing "+", ".join(sorted(missing))+".")
    if len(set(found.values()))!=len(found):
        raise ValueError("Ambiguous joint names. Use a single named biped.")
    return found


def direction(rest,name,next_name):
    return rest[SLOT[next_name]]-rest[SLOT[name]]


def leg_length(rest):
    return .5*sum(np.linalg.norm(direction(rest,s+a,s+b)) for s in ("Left","Right")
                  for a,b in (("UpLeg","Leg"),("Leg","Foot")))


def rotations(matrices):
    a=matrices[...,:3,:3]
    return R.from_matrix(a/np.maximum(np.linalg.norm(a,axis=-2,keepdims=True),1.e-10))


class Biped:
    def __init__(self,rig):
        self.rig=rig
        self.bones=match(rig)
        self.names={node:name for name,node in self.bones.items()}
        self.rest=np.zeros((len(NAMES),3))
        self.bind={}
        for name,j in self.bones.items():
            self.rest[SLOT[name]]=rig.rest_world[j][0,:3,3]
            self.bind[name]=rotations(rig.rest_world[j][0])
        self.legs=leg_length(self.rest)
        if self.legs<1.e-6 or self.rest[SLOT["Head"],1]<=self.rest[SLOT["Hips"],1]:
            raise ValueError("Use an upright, Y-up biped with distinct leg joints.")

    def capture(self,index):
        rig=self.rig
        duration=rig.duration(index)
        if duration>MAX_SECONDS+.00001 or (duration*FPS+1)*len(rig.order)>400000:
            raise ValueError("Use a template shorter than two minutes on a compatible rig.")
        times=np.linspace(0,duration,max(2,round(duration*FPS)+1))
        sampled=rig.world(rig.sample(index,times))
        q=np.zeros((len(times),len(NAMES),4))
        q[:,:,3]=1
        for name,j in self.bones.items():
            delta=rotations(sampled[j])*self.bind[name].inv()
            track=delta.as_quat()
            # Keep neighboring samples in one hemisphere for stable storage.
            sign=np.where((track[1:]*track[:-1]).sum(axis=1)<0,-1.,1.)
            track[1:]*=np.cumprod(sign)[:,None]
            q[:,SLOT[name]]=track
        travel=sampled[self.bones["Hips"]][:,:3,3]-self.rest[0]
        if not (np.isfinite(q).all() and np.isfinite(travel).all()):
            raise ValueError("Invalid source animation.")
        return dict(rest=self.rest.astype("<f4"),root=travel.astype("<f4"),duration=np.array(duration),
                    rotations=np.rint(q*32767).astype("<i2"))

    @cached_property
    def soles(self):
        # A small envelope of actual skinned vertices from both feet. This
        # keeps large boots above their own rest floor rather than the dummy's.
        rig=self.rig
        feet={rig.joints.index(j) for name,j in self.bones.items() if name.endswith(("Foot","ToeBase"))}
        groups=[]
        for _,_,attrs,p,_ in primitive_data(rig.glb):
            if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs or "JOINTS_1" in attrs:continue
            joints,weights=attributes(rig,attrs)
            mask=np.isin(joints[np.arange(len(p)),np.argmax(weights,axis=1)],list(feet))
            ids=np.flatnonzero(mask)
            if len(ids)<4:continue
            # Retain directional extremes even with a dense scanned model.
            chosen=[]
            for j in feet:
                owned=ids[np.any(joints[ids]==j,axis=1)]
                if not len(owned):continue
                vertices=p[owned]
                for angle in np.linspace(0,2*np.pi,12,endpoint=False):
                    x=vertices[:,0]*math.cos(angle)+vertices[:,2]*math.sin(angle)
                    for y in (-10,-1,0,1,10):
                        chosen.append(owned[np.argmin(x+y*vertices[:,1])])
            selected=np.unique(np.r_[ids[::max(1,len(ids)//240)],chosen]).astype(int)
            groups.append((skin_batches(p[selected],joints[selected],weights[selected]),len(selected)))
        return groups

    def ground(self,pose,translation):
        if not self.soles:return
        rig=self.rig
        rest=(np.stack([rig.rest_world[j][0] for j in rig.joints])@rig.bind).astype(np.float32)
        world=rig.world(pose)
        matrices=(np.stack([world[j] for j in rig.joints],axis=1)@rig.bind).astype(np.float32)
        def bottom(mat):
            return min(float(deformed(mat,g,n)[:,1].min()) for g,n in self.soles)
        floor=bottom(rest)
        lift=np.maximum(0.,floor-np.array([bottom(m) for m in matrices]))
        # A very large delta implies a mismatched model or a deliberate pose.
        if lift.max()>self.legs*.75:return
        translation[:,1]+=lift

    def fit(self,source,*,speed=1.,mirror=False,in_place=False):
        rig=self.rig
        duration=float(source["duration"])/speed
        n=max(2,round(duration*FPS)+1)
        if not 0<duration<=MAX_SECONDS+.00001 or n*len(rig.order)>400000:
            raise ValueError("Choose a shorter clip or a faster speed for this skeleton.")
        times=np.linspace(0,duration,n)
        src=np.asarray(source["rest"],float)
        q=unit(np.asarray(source["rotations"],float))
        travel=np.array(source["root"],float,copy=True)
        if (src.shape!=self.rest.shape or q.shape!=(len(travel),len(NAMES),4) or travel.shape!=(len(q),3)
            or not np.isfinite(src).all() or not np.isfinite(travel).all() or leg_length(src)<1.e-6):
            raise ValueError("Invalid biped template.")
        if mirror:
            src=src[MIRROR]*[-1,1,1]
            q=q[:,MIRROR]*[1,-1,-1,1]
            travel[:,0]*=-1
        if n!=len(travel):
            x,u=np.linspace(0,1,len(q)),np.linspace(0,1,n)
            travel=interpolate(x,travel,u,"translation")
            q=np.stack([interpolate(x,track,u) for track in q.transpose(1,0,2)],axis=1)
        if in_place:travel[:,[0,2]]=0
        ratio=self.legs/leg_length(src)
        travel*=ratio
        pose=rig.sample(None,times)
        changed=set()
        desired={name:R.from_quat(q[:,SLOT[name]]) for name in self.bones}
        same=np.allclose(src,self.rest,atol=2.e-5)
        for side in ("Left","Right"):
            # Rotate each rest direction into the source frame. Copying local
            # angles directly would lower an A-pose arm twice on a T-pose clip.
            for part,child in (("Arm","ForeArm"),("ForeArm","Hand"),("UpLeg","Leg"),("Leg","Foot")):
                joint,nxt=side+part,side+child
                a,b=direction(self.rest,joint,nxt),direction(src,joint,nxt)
                if min(np.linalg.norm(a),np.linalg.norm(b))<1.e-8:
                    raise ValueError("Template fitting needs non-zero limb lengths.")
                align=turn(a,b)
                desired[joint]=desired[joint]*align
                if part=="ForeArm":desired[nxt]=desired[nxt]*align
        world={}
        for j in rig.order:
            parent=world.get(rig.parents.get(j),R.identity())
            if j in self.names:
                name=self.names[j]
                world[j]=desired[name]*self.bind[name]
                pose[j]["rotation"]=(parent.inv()*world[j]).as_quat()
                changed.add((j,"rotation"))
            else:
                world[j]=parent*R.from_quat(pose[j]["rotation"])
        hip=self.bones["Hips"]
        parent=rig.parents.get(hip)
        basis=rig.rest_world[parent][0,:3,:3] if parent is not None else np.eye(3)
        inv=np.linalg.inv(basis)
        base=pose[hip]["translation"].copy()
        pose[hip]["translation"]=base+travel@inv.T
        if not same:
            self.ground(pose,travel)
            pose[hip]["translation"]=base+travel@inv.T
        changed.add((hip,"translation"))
        return times,pose,changed


@lru_cache(maxsize=2)
def target(path,mtime,size):
    return Biped(Rig(path))


def biped(path):
    stat=path.stat()
    return target(path,stat.st_mtime_ns,stat.st_size)
