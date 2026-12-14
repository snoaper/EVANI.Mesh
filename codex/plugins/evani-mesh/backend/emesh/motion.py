"""Read, sample and non-destructively extend a glTF skeleton and its motion clips.

Quaternions use glTF order (x, y, z, w). The browser sends post-multiplied local
rotation offsets. Codex may also author key poses in the model's XYZ axes.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .codegen.glbread import Glb
from .colour_match import _write_glb

FPS = 30
MAX_SECONDS = 120
IDENTITY = [0., 0., 0., 1.]


def display_name(animation, index):
    return animation.get("name") or f"Clip {index + 1}"


def unit(q):
    length = np.linalg.norm(q, axis=-1, keepdims=True)
    if np.any(length < 1e-10) or not np.isfinite(q).all():
        raise ValueError("Invalid rotation.")
    return q / length


def slerp(a, b, t):
    dot = (a*b).sum(-1, keepdims=True)
    b = np.where(dot < 0, -b, b)
    angle = np.arccos(np.clip(abs(dot), 0, 1))
    sine = np.maximum(1e-12, np.sin(angle))
    mix = np.where(angle < 1e-5, a*(1-t) + b*t,
                   (a*np.sin((1-t)*angle)+b*np.sin(t*angle))/sine)
    return unit(mix)


def interpolate(keys, values, times, path="rotation", method="LINEAR"):
    keys = np.asarray(keys, dtype=float)
    values = np.asarray(values, dtype=float)
    if len(keys) == 0 or np.any(np.diff(keys) <= 0):
        raise ValueError("Clip times must increase.")
    if len(keys) == 1:
        row = values[1] if method == "CUBICSPLINE" else values[0]
        return np.tile(row, (len(times),1))
    i = np.clip(np.searchsorted(keys, times, side="right")-1, 0, len(keys)-2)
    span = (keys[i+1]-keys[i])[:,None]
    t = np.clip((np.asarray(times)[:,None]-keys[i,None]) / span, 0, 1)
    if method == "STEP":
        return values[np.clip(np.searchsorted(keys,times,side="right")-1,0,len(keys)-1)]
    if method == "CUBICSPLINE":
        p, q = values[3*i+1], values[3*i+4]
        m, n = values[3*i+2] * span, values[3*i+3] * span
        result = (2*t**3-3*t**2+1)*p+(t**3-2*t**2+t)*m+(-2*t**3+3*t**2)*q+(t**3-t**2)*n
        return unit(result) if path == "rotation" else result
    if method != "LINEAR":
        raise ValueError("Unsupported glTF interpolation.")
    if path == "rotation":
        return slerp(values[i], values[i+1], t)
    return values[i]*(1-t)+values[i+1]*t


def correction_curve(keys, frames, end):
    """Keep legacy radial keys compatible with previously opened editor tabs."""
    if any(k.get("scope") for k in keys):
        from .layers import offsets
        return offsets(keys,frames,end)
    by_frame = {k["frame"]: k for k in keys}
    items = sorted(by_frame.items())
    if not items:
        return np.tile(IDENTITY,(len(frames),1))
    points = {}
    for i, (f,k) in enumerate(items):
        radius = k.get("blend",8)
        if f < 0 or f > end or radius < 0:
            raise ValueError("A key falls outside the clip or has an invalid blend.")
        if radius:
            for d in (-1,1):
                neighbor = i + d
                if 0 <= neighbor < len(items):
                    other, item = items[neighbor]
                    if item.get("blend",8)==0 or abs(other-f) <= radius + item.get("blend",8):
                        continue
                boundary = max(0, min(end, f+d*radius))
                points.setdefault(boundary, IDENTITY)
        points[f] = k["rotation"]
    ordered = sorted(points)
    values = unit(np.array([points[t] for t in ordered],float))
    if len(ordered)==1:
        return np.tile(values[0],(len(frames),1))
    x = np.asarray(ordered)
    i = np.clip(np.searchsorted(x,frames,side="right")-1,0,len(x)-2)
    t = np.clip((frames-x[i])/(x[i+1]-x[i]),0,1)[:,None]
    return slerp(values[i],values[i+1],t*t*(3-2*t))


class Rig:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.glb = Glb(path)
        self.doc = self.glb.j
        self.nodes = self.doc.get("nodes",[])
        skins = self.doc.get("skins",[])
        if not skins:
            raise ValueError("This mesh has no skeleton. Rig it first.")
        if len(skins) != 1:
            raise ValueError("The motion editor needs a single skeleton.")
        self.skin = skins[0]
        self.joints = self.skin["joints"]
        if not 1 <= len(self.joints) <= 512:
            raise ValueError("This editor supports up to 512 joints.")
        self.clips = self.doc.get("animations",[])
        self.parents = {child:parent for parent,node in enumerate(self.nodes) for child in node.get("children",[])}
        self.order = []
        def visit(i, seen):
            if i in seen:
                raise ValueError("Cycle in the skeleton.")
            if i in self.order:
                return
            if i in self.parents:
                visit(self.parents[i],seen|{i})
            self.order.append(i)
        for index in self.joints:
            visit(index,set())
        if len(self.order)>1024:
            raise ValueError("Skeleton hierarchy too large.")
        self.names = {i:self.nodes[i].get("name") or f"Joint {i}" for i in self.joints}
        self.bind = (self.glb.accessor(self.skin["inverseBindMatrices"]).reshape(-1,4,4).transpose(0,2,1)
                     if "inverseBindMatrices" in self.skin else np.tile(np.eye(4),(len(self.joints),1,1)))
        self.rest = self.sample(None,np.array([0.]))
        self.rest_world = self.world(self.rest)
        self.height = max(1e-6,float(np.ptp([self.rest_world[j][0,1,3] for j in self.joints])))

    def index(self, name):
        if type(name) is int and name in self.joints:
            return name
        matches = [i for i,n in self.names.items() if n.casefold()==str(name).casefold()]
        if len(matches)!=1:
            raise ValueError(f"Unknown or ambiguous bone {name}. Get node IDs with evani_skeleton.")
        return matches[0]

    def clip_id(self, value):
        if value is None or value == "Rest":
            return None
        if type(value) is int and 0 <= value < len(self.clips):
            return value
        exact = [i for i,c in enumerate(self.clips) if display_name(c,i).casefold()==str(value).casefold()]
        if len(exact)!=1:
            raise ValueError(f"Unknown or ambiguous clip {value}. Choose a name or index from evani_skeleton.")
        return exact[0]

    def duration(self, index):
        if index is None:
            return 2.
        times = {s["input"] for s in self.clips[index]["samplers"]}
        duration = max(float(self.glb.accessor(i)[-1,0]) for i in times)
        if not math.isfinite(duration) or duration<=0:
            raise ValueError("Clip duration is invalid.")
        return duration

    def summary(self):
        return {"fps":FPS,"axes":"glTF Y up, +Z front for Evani rigs. Rotation keys use degrees.",
                "joints":[{"node":j,"name":self.names[j],"parent":self.parents.get(j),
                           "rest":self.rest_world[j][0,:3,3].round(5).tolist()} for j in self.joints],
                "clips":[{"index":i,"name":display_name(a,i),"seconds":round(self.duration(i),6),
                          "frames":round(self.duration(i)*FPS)} for i,a in enumerate(self.clips)]}

    def sample(self, index, times, node_times=None):
        n = len(times)
        pose = {}
        for j in self.order:
            node = self.nodes[j]
            if "matrix" in node:
                mat = np.asarray(node["matrix"],float).reshape(4,4).T
                t, s = mat[:3,3], np.linalg.norm(mat[:3,:3],axis=0)
                r = Rotation.from_matrix(mat[:3,:3]/np.maximum(s,1e-9)).as_quat()
            else:
                t = node.get("translation",[0,0,0])
                r = node.get("rotation",IDENTITY)
                s = node.get("scale",[1,1,1])
            pose[j] = {key:np.tile(np.asarray(value,float),(n,1))
                       for key,value in (("translation",t),("rotation",r),("scale",s))}
        if index is not None:
            clip = self.clips[index]
            for ch in clip["channels"]:
                node, path = ch["target"].get("node"), ch["target"]["path"]
                if node not in pose or path not in pose[node]:
                    continue
                sampler=clip["samplers"][ch["sampler"]]
                pose[node][path] = interpolate(self.glb.accessor(sampler["input"]).reshape(-1),
                                               self.glb.accessor(sampler["output"]),(node_times or {}).get(node,times),path,
                                               sampler.get("interpolation","LINEAR"))
        return pose

    def world(self, pose):
        out={}
        for node in self.order:
            data=pose[node]
            m=np.tile(np.eye(4), (len(data["rotation"]),1,1))
            m[:,:3,:3] = Rotation.from_quat(data["rotation"]).as_matrix() * data["scale"][:,None,:]
            m[:,:3,3] = data["translation"]
            out[node] = out[self.parents[node]] @ m if node in self.parents else m
        return out

    def pose_at(self, clip, seconds):
        return self.pose_sample(clip,seconds)["pose"]

    def pose_sample(self,clip,seconds):
        index=self.clip_id(clip)
        if not 0 <= seconds <= self.duration(index)+1e-5:
            raise ValueError("Sample time is outside this clip.")
        sampled=self.sample(index,np.array([seconds]))
        world=self.world(sampled)
        return {"pose":{self.names[j]: world[j][0,:3,3].round(5).tolist() for j in self.joints},
                "local_rotations_xyzw":{self.names[j]:unit(sampled[j]["rotation"][0]).round(7).tolist()
                                        for j in self.joints}}

    def save_clip(self, target:Path, *, name:str, source=None, seconds=None, tracks=None, keys=None, travel=None,
                  timing=None):
        """Bake explicit Codex poses or the exact joint offsets previewed by the browser."""
        index = self.clip_id(source)
        name = " ".join(name.split())
        if not name or len(name)>72 or name.casefold()=="rest" or any(c in name for c in "/\\<>"):
            raise ValueError("Choose a short, plain clip name other than Rest.")
        if any(display_name(a,i).casefold()==name.casefold() for i,a in enumerate(self.clips)):
            raise ValueError("That name is already in use. Choose a new clip name.")
        if len(self.clips) >= 128:
            raise ValueError("Start a new model copy before adding more clips.")
        duration = float(seconds) if seconds is not None else self.duration(index)
        if not 1/FPS <= duration <= MAX_SECONDS+.00001:
            raise ValueError("Use a duration between one frame and 120 seconds.")
        end = max(1, round(duration*FPS))
        if (end+1)*len(self.order) > 400000:
            raise ValueError("Choose a shorter clip for this skeleton.")
        times=np.linspace(0,duration,end+1)
        from .layers import apply_offsets, timing_maps, edit_info
        maps=timing_maps(self,timing,end)
        if maps and index is None:
            raise ValueError("A rest pose has no source keys to retime.")
        duration_source=self.duration(index)
        pose=self.sample(index, times*(duration_source/duration),
                         {j:t*(duration_source/end) for j,t in maps.items()})
        changed=set()
        if maps:
            for channel in self.clips[index]["channels"]:
                j,path=channel["target"].get("node"),channel["target"]["path"]
                if j in maps and path in pose[j]:
                    changed.add((j,path))
            if set(maps)-{j for j,_ in changed}:
                raise ValueError("Only a joint with a source track can be retimed.")
        rotations=apply_offsets(self,pose,keys,end)
        changed.update(rotations)

        # Local deltas use the animated bone's axes. Model deltas turn about global axes
        # while following any parent animation. Siblings never depend on input ordering.
        authored = {}
        for track in tracks or []:
            j = self.index(track["bone"])
            if j in authored or (j,"rotation") in rotations:
                raise ValueError("Use one rotation track per joint.")
            authored[j] = track

        def curve(values,rot):
            arr = np.asarray(values,float)
            if arr.ndim != 2 or arr.shape[1]!=4 or not 1 <= len(arr) <= 300 or not np.isfinite(arr).all():
                raise ValueError("Expected a sequence of [seconds, x, y, z] keys.")
            if arr[0,0]<0 or arr[-1,0]>duration+1e-4:
                raise ValueError("Keep all keys within the requested duration.")
            if np.abs(arr[:,1:]).max()>(360 if rot else 5):
                raise ValueError("Rotation or movement is outside the supported range.")
            data=Rotation.from_euler("xyz",arr[:,1:],degrees=True).as_quat() if rot else arr[:,1:]
            return interpolate(arr[:,0],data,times,"rotation" if rot else "translation")

        rotation={}
        for j in self.order:
            parent=rotation.get(self.parents.get(j),Rotation.identity())
            local=Rotation.from_quat(pose[j]["rotation"])
            if j in authored:
                spec=authored[j]
                q=Rotation.from_quat(curve(spec["keys"],True))
                if spec.get("space","model")=="model":
                    local=parent.inv()*q*parent*local
                elif spec["space"]=="local":
                    local=local*q
                else:
                    raise ValueError("Use model or local axes.")
                pose[j]["rotation"]=local.as_quat()
                changed.add((j,"rotation"))
            rotation[j]=parent*local
        if travel:
            root=next((j for j in self.order if j in self.joints),None)
            if root is None:
                raise ValueError("No root bone found.")
            delta=curve(travel,False)*self.height
            parent_id=self.parents.get(root)
            if parent_id is not None:
                linear=self.world(pose)[parent_id][:,:3,:3]
                delta=np.einsum("nij,nj->ni",np.linalg.inv(linear),delta)
            pose[root]["translation"]+=delta
            changed.add((root,"translation"))
        if not changed:
            raise ValueError("Add at least one key or motion track before saving.")

        edits=None
        if not (tracks or travel or seconds is not None):
            edits=edit_info(self,index,keys,timing,end)
        return self.write_pose(target,name,index,times,pose,changed,edits=edits)

    def write_pose(self,target,name,index,times,pose,changed,scene=None,edits=None):
        duration=float(times[-1])
        end=len(times)-1

        doc=copy.deepcopy(self.doc)
        if index is not None:
            clip=copy.deepcopy(doc["animations"][index])
        else:
            clip={"channels":[],"samplers":[]}
        clip["name"]=name
        # A newly baked clip must never inherit an unrelated editor recipe.
        if isinstance(clip.get("extras"),dict):
            clip["extras"].pop("evaniEdits",None)
        if scene:
            clip["extras"]={"evaniInteraction":scene}
        elif index is not None and clip.get("extras",{}).get("evaniInteraction"):
            prop=clip["extras"]["evaniInteraction"]
            if isinstance(prop,dict) and isinstance(prop.get("times"),list):
                prop["times"]=[float(t)*duration/self.duration(index) for t in prop["times"]]
        if edits:
            clip.setdefault("extras",{})["evaniEdits"]=edits
        binary=bytearray(self.glb.bin)
        def append(values,kind):
            a=np.asarray(values,dtype="<f4")
            if not np.isfinite(a).all():
                raise ValueError("Non-finite animation data.")
            binary.extend(b"\0"*((-len(binary)) % 4))
            view={"buffer":0, "byteOffset":len(binary),"byteLength":a.nbytes}
            binary.extend(a.tobytes())
            doc["bufferViews"].append(view)
            acc={"bufferView":len(doc["bufferViews"])-1, "componentType":5126,"count":len(a),"type":kind}
            if kind=="SCALAR":
                acc.update(min=[float(a.min())],max=[float(a.max())])
            doc["accessors"].append(acc)
            return len(doc["accessors"])-1
        time_accessor=append(times,"SCALAR")
        if index is not None and abs(duration-self.duration(index))>1.e-5:
            remap={}
            for sampler in clip["samplers"]:
                old=sampler["input"]
                if old not in remap:
                    remap[old]=append(self.glb.accessor(old).flatten()*(duration/self.duration(index)), "SCALAR")
                sampler["input"]=remap[old]
        for j,path in sorted(changed):
            if "matrix" in doc["nodes"][j]:
                raise ValueError("Export the skeleton with TRS channels before animating matrix nodes.")
            values=pose[j][path]
            if path=="rotation":
                values=unit(values)
                flip=np.where((values[1:]*values[:-1]).sum(1)<0,-1.,1.)
                values[1:]*=np.cumprod(flip)[:,None]
            acc=append(values, "VEC4" if path=="rotation" else "VEC3")
            channel=next((ch for ch in clip["channels"] if ch["target"].get("node")==j
                          and ch["target"]["path"]==path),None)
            if channel is None:
                channel={"target":{"node":j, "path":path}}
                clip["channels"].append(channel)
            channel["sampler"]=len(clip["samplers"])
            clip["samplers"].append({"input":time_accessor,"output":acc,"interpolation":"LINEAR"})
        used=sorted({ch["sampler"] for ch in clip["channels"]})
        clip["samplers"]=[clip["samplers"][i] for i in used]
        for ch in clip["channels"]:
            ch["sampler"]=used.index(ch["sampler"])
        doc.setdefault("animations",[]).append(clip)
        doc["buffers"][0]["byteLength"]=len(binary)
        _write_glb(target,doc,binary)
        return {"name":name, "seconds":round(duration,5),"frames":end,"index":len(doc["animations"])-1,
                "changed":[self.names[j]+" "+p for j,p in sorted(changed)]}
