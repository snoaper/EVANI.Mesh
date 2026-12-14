"""Contact-driven, editable biped motion. Dimensions are fractions of the model height.

The same reference geometry drives the preview, the solver and the exported
scene. The clean character GLB carries only a small description in clip extras.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation as R

from .analysis import primitive_data, attributes
from .motion import Rig, FPS, display_name, interpolate

X=np.array([1.,0.,0.])
Y=np.array([0.,1.,0.])
Z=np.array([0.,0.,1.])


def smooth(t):
    t=np.clip(t,0.,1.)
    return t*t*(3.-2.*t)


def normal(v, fallback=Z):
    d=np.linalg.norm(v)
    return v/d if d>1e-8 else fallback.copy()


def turn(a,b):
    a=normal(a)
    b=normal(b)
    axis=np.cross(a,b)
    cosine=np.clip(a@b,-1.,1.)
    if cosine<-.9999999:
        return R.from_rotvec(normal(np.cross(a,X if abs(a[0])<.9 else Y))*np.pi)
    return R.from_quat([*axis,1+cosine])


def solve_two(a,target,upper,lower,pole):
    """Solve a bent two-bone chain. Project unreachable targets onto the reach sphere."""
    axis=normal(target-a)
    distance=np.linalg.norm(target-a)
    d=np.clip(distance,abs(upper-lower)+1e-6*(upper+lower),.99999*(upper+lower))
    projected=pole-axis*(axis@pole)
    if np.linalg.norm(projected)<1e-7:
        projected=np.cross(axis,X if abs(axis[0])<.9 else Y)
    along=(upper**2-lower**2+d**2)/(2*d)
    bend=math.sqrt(max(0.,upper**2-along**2))
    return a+axis*along+normal(projected)*bend,a+axis*d


def part(group,center,size,color,rotation=(0,0,0),shape="box"):
    return {"g":group,"p":[round(float(v),6) for v in center],"s":[round(float(v),6) for v in size],
            "c":color,"r":list(rotation),"shape":shape}


def door_parts(style,h,side,pivot,handle,radius):
    """A framed panel door or a car door with a sill, glazing, handle and mirror."""
    car=style=="car_door"
    parts=[]
    def add(x,y,z,w,v,d,color,angle=0,shape="box",fixed=False):
        pos=np.array([-side*x,y,z])*h
        if fixed: pos+=pivot
        parts.append(part("fixed" if fixed else "hinge",pos,[w*h,v*h,d*h],color,(0,0,-side*angle),shape))
    width=radius/h+.075
    mid=width/2
    grip=handle[1]/h
    metal="#dba85d" if not car else "#d7dce0"
    if car:
        bottom=max(.06,grip-.29)
        sill=grip+.063
        top=sill+.276
        add(mid,(sill+bottom)/2,0,width,sill-bottom,.038,"#19787e")
        add(mid,bottom+.032,-.023,width,.029,.016,"#192b30")
        add(mid,sill-.022,-.021,width,.035,.012,"#268d90")
        add(mid,sill+.011,0,width,.018,.036,"#1b2c31")
        add(mid+.034,(top+sill)/2,0,width-.11,top-sill-.026,.014,"#7598a5")
        add(mid+.043,top,0,width-.07,.023,.034,"#1c3135")
        add(.047,(sill+top)/2,0,.026,top-sill+.014,.032,"#183238",-17)
        add(width-.016,(sill+top)/2,0,.029,top-sill,.035,"#183238")
        add(.071,sill+.038,-.039,.044,.036,.105,"#203134")
        add(.057,sill+.069,-.094,.12,.071,.071,"#21878e",0,"round")
        add(.056,sill+.069,-.129,.089,.047,.006,"#576b78",0,"round")
        add(radius/h,grip,-.022,.134,.045,.009,"#16545c")
        add(mid,bottom-.03,.048,width+.15,.055,.17,"#172428",fixed=True)
        add(-.085,(bottom+sill)/2,.057,.168,sill-bottom+.038,.10,"#19787e",fixed=True)
        add(-.091,bottom+.004,-.007,.215,.215,.08,"#171b20",shape="cylinder",fixed=True)
        add(-.091,bottom+.004,-.051,.132,.132,.011,"#b6babd",shape="cylinder",fixed=True)
        add(-.091,bottom+.004,-.06,.051,.051,.016,"#4f5963",shape="cylinder",fixed=True)
        add(width+.067,(bottom+sill)/2,.053,.122,sill-bottom+.035,.10,"#19787e",fixed=True)
        add(width+.049,(sill+top)/2,.04,.056,top-sill+.02,.08,"#213a3d",fixed=True)
    else:
        height=max(1.13,grip+.42)
        add(mid,height/2,0,width,height-.012,.048,"#477479")
        for y,dy in [(height*.264,height*.382),(height*.743,height*.398)]:
            add(mid,y,-.026,width-.094,dy,.012,"#375e64")
            add(mid,y,-.034,width-.13,dy-.036,.013,"#48777a")
        for x in (-.033,width+.033):
            add(x,height*.5,0,.054,height+.095,.104,"#ac8765",fixed=True)
        add(mid,height+.035,0,width+.12,.068,.106,"#c79d77",fixed=True)
        for y in (.16,height*.5,height-.16):
            add(-.004,y,-.025,.032,.09,.04,"#bd884b")
        add(radius/h-.033,grip,-.032,.04,.094,.015,"#213e41")
    for x in ([radius/h-.04,radius/h+.04] if car else [radius/h-.034]):
        add(x,grip,(handle[2]/h-.018)*.5,.018,.02,abs(handle[2])/h-.016,metal)
    add(radius/h,grip,handle[2]/h,.111,.019,.022,metal)
    return parts


class Interaction:
    def __init__(self, path:Path, options:dict):
        self.rig=rig=Rig(path)
        self.opts=options
        self.kind=options["kind"]
        self.side=-1 if options.get("side","right")=="right" else 1
        self.name=" ".join(options["name"].split())
        if not self.name or len(self.name)>72 or any(c in self.name for c in "/\\<>"):
            raise ValueError("Choose a plain clip name of up to 72 characters.")
        if self.name.casefold()=="rest" or any(display_name(a,i).casefold()==self.name.casefold()
                                             for i,a in enumerate(rig.clips)):
            raise ValueError("Choose a new clip name. Existing motion is always kept.")
        if len(rig.clips)>=128:
            raise ValueError("Make a new model copy before adding more clips.")
        names={re.sub(r"[^a-z0-9]","",name.lower()).removeprefix("mixamorig"):j for j,name in rig.names.items()}
        def bone(key):
            j=names.get(key.lower())
            if j is None:
                raise ValueError("Interactions need a standing Evani or Mixamo-style biped with named arms and legs.")
            return j
        self.root=bone("Hips")
        self.legs={s:tuple(bone(side+v) for v in ("UpLeg","Leg","Foot")) for s,side in ((1,"Left"),(-1,"Right"))}
        self.arms={s:tuple(bone(side+v) for v in ("Arm","ForeArm","Hand")) for s,side in ((1,"Left"),(-1,"Right"))}
        self.head=names.get("head")
        self.rest={j:rig.rest_world[j][0,:3,3] for j in rig.order}
        self.orient={j:R.from_matrix(rig.rest_world[j][0,:3,:3]) for j in rig.order}
        self.lengths={}
        for chain in [*self.legs.values(),*self.arms.values()]:
            a,b,c=chain
            if rig.parents.get(b)!=a or rig.parents.get(c)!=b:
                raise ValueError("Interaction IK needs directly connected upper, lower and end joints.")
            self.lengths[a]=(np.linalg.norm(self.rest[b]-self.rest[a]),np.linalg.norm(self.rest[c]-self.rest[b]))
        # A modular character may have its densest geometry on the face.
        # Infer reach and floor from all active skinned parts, including shoes.
        visible={node["mesh"] for node in rig.nodes if "mesh" in node and "skin" in node}
        parts=[(xyz,*attributes(rig,attrs)) for mi,_,attrs,xyz,_ in primitive_data(rig.glb)
               if mi in visible and "JOINTS_0" in attrs and "WEIGHTS_0" in attrs]
        if not parts:
            raise ValueError("The character needs skinned geometry.")
        self.points,self.joints,self.weights=(np.concatenate(block) for block in zip(*parts))
        p=self.points
        self.h=h=float(np.ptp(p[:,1]))
        self.floor=float(p[:,1].min())
        self.hip=self.rest[self.root]
        if h<1e-6 or self.rest[self.legs[1][2]][1] > self.hip[1]-.12*h:
            raise ValueError("The biped must stand upright in a Y-up rest pose.")
        if any(min(lens)<.018*h for lens in self.lengths.values()):
            raise ValueError("One of the limb segments is too short to solve.")
        self.rise=options.get("rise",.075)*h
        self.steps=options.get("steps",3)
        default=self.steps*1.14+.45 if self.kind=="stairs" else 3.2
        seconds=options.get("seconds") or default
        self.times=np.linspace(0,seconds,int(round(seconds*FPS))+1)
        self.duration=float(seconds)
        self.pose=rig.sample(None,self.times)
        self.max_foot_error=0.
        self.max_hand_error=0.
        self.changes={(self.root,"translation")}
        self.contact_frames=0
        self.scene={"version":1,"kind":self.kind,"parts":[],"height":h}
        self.report={"kind":self.kind,"side":options.get("side","right")}
        if self.kind=="stairs":self.stairs()
        else:self.door()
        self.report.update(contact_frames=self.contact_frames,
                           max_foot_target_error_percent=round(100*self.max_foot_error/h,4),
                           max_grip_target_error_percent=round(100*self.max_hand_error/h,4))
        if self.max_foot_error>.015*h or self.max_hand_error>.012*h:
            raise ValueError("The target is beyond this rig's reach. Reduce the step, reach, handle height or opening angle.")
        self.edits=None
        if options.get("keys") or options.get("timing"):
            from .layers import apply_offsets, timing_maps, edit_info
            keys=options.get("keys") or []
            timing=options.get("timing") or []
            end=len(self.times)-1
            # Keep the procedural input as an editable base without adding a second visible clip.
            self.edits=edit_info(rig,None,keys,timing,end)
            if self.edits:
                self.edits["interaction"]={k:v for k,v in options.items()
                    if k in {"kind","side","steps","rise","depth","gait","angle","direction",
                             "handle_height","reach","seconds"}}
                self.edits["base"]=self.preview()["tracks"]
            maps=timing_maps(rig,timing,end)
            if set(maps)-{node for node,_ in self.changes}:
                raise ValueError("Only a joint with a source track can be retimed.")
            for node,path in self.changes:
                if node in maps:
                    self.pose[node][path]=interpolate(np.arange(end+1),self.pose[node][path],maps[node],path)
            self.changes.update(apply_offsets(rig,self.pose,keys,end))
            self.report["manual_keys"]=len(keys)
            self.report["retimed_joints"]=len(maps)

    def rotate(self,j,q,i):
        self.pose[j]["rotation"][i]=q.as_quat()
        self.changes.add((j,"rotation"))

    def chain(self,nodes,origin,target,pole,tip_orientation,i,mix=1.):
        a,b,c=nodes
        p,q=solve_two(origin,target,*self.lengths[a],pole)
        upper=turn(self.rest[b]-self.rest[a],p-origin)*self.orient[a]
        lower=turn(self.rest[c]-self.rest[b],q-p)*self.orient[b]
        tips=[self.orient[self.rig.parents[a]].inv()*upper,upper.inv()*lower,lower.inv()*tip_orientation]
        for j,orientation in zip(nodes,tips):
            if mix<1.:
                base=R.from_quat(self.rig.rest[j]["rotation"][0])
                orientation=base*R.from_rotvec((base.inv()*orientation).as_rotvec()*mix)
            self.rotate(j,orientation,i)
        return float(np.linalg.norm(q-target))

    def legs_at(self,i,deltas,wanted,body=None,foot_turns=None):
        """Keep both ankle targets exact by lowering the pelvis when a stance requires it."""
        delta=wanted.copy()
        for side,chain in self.legs.items():
            a,_,c=chain
            foot=self.rest[c]+deltas[side]
            reach=sum(self.lengths[a])*.998
            flat=self.rest[a]+delta-foot
            sq=reach*reach-flat[0]**2-flat[2]**2
            if sq<=0:
                raise ValueError("The tread is too deep for this rig. Use a smaller depth or step together.")
            delta[1]=min(delta[1],foot[1]+math.sqrt(sq)-self.rest[a][1])
        parent=self.rig.parents.get(self.root)
        if parent is not None:
            local=np.linalg.solve(self.rig.rest_world[parent][0,:3,:3],delta)
        else: local=delta
        self.pose[self.root]["translation"][i]+=local
        if body is not None:
            orient=self.orient[parent] if parent is not None else R.identity()
            self.rotate(self.root,orient.inv()*body*self.orient[self.root],i)
        for side,chain in self.legs.items():
            a,b,c=chain
            target=self.rest[c]+deltas[side]
            foot=foot_turns[side]*self.orient[c] if foot_turns else self.orient[c]
            error=self.chain(chain,self.rest[a]+delta,target,Z+.12*side*X,foot,i)
            self.max_foot_error=max(self.max_foot_error,error)
        return delta

    def swing(self,i,side,amount):
        a,b,c=self.arms[side]
        pa=self.orient[self.rig.parents[a]]
        upper=R.from_euler("x",amount,degrees=True)*self.orient[a]
        self.rotate(a,pa.inv()*upper,i)
        base=R.from_quat(self.rig.rest[b]["rotation"][0])
        self.rotate(b,base*R.from_euler("x",-abs(amount)*.15,degrees=True),i)

    def stairs(self):
        h=self.h
        soles=self.points[self.points[:,1]<self.floor+.082*h]
        first=float(soles[:,2].max())
        last=float(soles[:,2].min())
        shoe=first-last
        depth=self.opts.get("depth")
        tread=depth*h if depth else max(shoe+.018*h,.165*h)
        if tread < shoe+.004*h:
            raise ValueError(f"Tread depth needs to be at least {math.ceil((shoe/h+.006)*100)}% of model height for these shoes.")
        reach=min(sum(self.lengths[c[0]]) for c in self.legs.values())
        if self.rise>.54*reach:
            raise ValueError("Steps are too high for these legs.")
        edge=first+(tread-shoe)*.5
        width=max(float(np.ptp(self.points[:,0]))*1.35,.76*h)
        parts=self.scene["parts"]
        for step in range(1,self.steps+1):
            top=self.floor+step*self.rise
            z=edge+(step-.5)*tread
            dh=step*self.rise
            parts.extend([
                part("fixed",[self.hip[0],self.floor+dh*.5-.019*h,z],[width,dh+.010*h,tread],"#526267"),
                part("fixed",[self.hip[0],top-.007*h,z],[width+.015*h,.014*h,tread],"#b38454"),
                part("fixed",[self.hip[0],top-.007*h,z-tread*.5],[width+.016*h,.014*h,.008*h],"#f1bc72")])
        self.scene.update(pivot=[0,0,0],times=[0,self.duration],angles=[0,0],
                          focus=[float(self.hip[0]),self.floor+h*.5+self.steps*self.rise*.5,self.steps*tread*.5],
                          span=max(h+self.steps*self.rise,(self.steps+1.5)*tread),eye=[1,.27,.39])
        # A long stride over two treads is not possible for every short-legged rig.
        alternate=self.opts.get("gait","auto")!="together" and 2*tread < 1.17*reach
        if self.opts.get("gait")=="alternate" and not alternate:
            raise ValueError("A two-tread stride is too long. Use Auto or Step together.")
        events=[]
        levels={-1:0,1:0}
        if alternate:
            for n in range(1,self.steps+2):
                leg=self.side if n%2 else -self.side
                events.append((leg,levels[leg],min(self.steps,n)))
                levels[leg]=min(self.steps,n)
        else:
            for n in range(self.steps):
                events.extend([(self.side,n,n+1),(-self.side,n,n+1)])
        self.report.update(steps=self.steps, rise_percent=round(100*self.rise/h,2),
                           depth_percent=round(100*tread/h,2),gait="alternate" if alternate else "together")
        self.scene.update(steps=self.steps,rise=self.rise,depth=tread,edge=edge)
        for i,time in enumerate(self.times):
            phase=clamp_phase(time/self.duration,.045,.95)*len(events)
            k=min(len(events)-1,int(phase))
            u=phase-k
            side,from_step,to_step=events[k]
            level={-1:0,1:0}
            for previous,_,end in events[:k]:
                level[previous]=end
            # Lift clear of the next riser before advancing; lower only once the heel is on the tread.
            lift=smooth(u/.25)
            move=smooth((u-.22)/.56)
            land=smooth((u-.74)/.26)
            rise=(to_step-from_step)*self.rise
            extra=min(.042*h,.16*reach)
            feet={s:np.array([0.,level[s]*self.rise,level[s]*tread]) for s in (-1,1)}
            feet[side]=np.array([0.,from_step*self.rise+lift*(rise+extra)-land*extra,
                                (from_step+move*(to_step-from_step))*tread])
            wanted=(feet[1]+feet[-1])*.5
            wanted[0]-=side*.018*h*math.sin(math.pi*u)**2
            wanted[1]-=.012*h*math.sin(math.pi*u)**2
            # Center the stance in depth even if a model's ankle markers are forward of its heels.
            bias=np.mean([self.rest[c[2]][2]-self.rest[c[0]][2] for c in self.legs.values()])
            wanted[2]+=bias*.82
            self.legs_at(i,feet,wanted)
            swing=side*16*math.sin(math.pi*u)
            for s in (-1,1):
                self.swing(i,s,s*swing)
            if self.head is not None:
                self.rotate(self.head,R.from_quat(self.rig.rest[self.head]["rotation"][0])*
                            R.from_euler("x",5*math.sin(math.pi*time/self.duration),degrees=True),i)
            self.contact_frames+=1

    def door(self):
        h=self.h
        s=self.side
        car=self.kind=="car_door"
        a,b,c=self.arms[s]
        reach=sum(self.lengths[a])
        shoulder=self.rest[a]
        # Fit an attachment point to the palm geometry, instead of gluing the wrist pivot to a handle.
        idx=self.rig.joints.index(c)
        hand=self.points[((self.joints==idx)*self.weights).sum(1)>.65]
        palm=(np.median(hand,axis=0)-self.rest[c]) if len(hand)>20 else self.rest[c]-self.rest[b]
        palm=normal(palm,-Y)*np.clip(np.linalg.norm(palm),.018*h,min(.073*h,.39*reach))
        grip_orientation=turn(palm,normal(.86*Z-.51*Y))
        beyond=float((grip_orientation.apply(hand-self.rest[c]-palm)[:,2]).max()) if len(hand) else .03*h
        normal_reach=self.opts.get("reach")
        front=max(float(self.points[:,2].max()),shoulder[2])
        z=max(front+.015*h,shoulder[2]+.615*reach+np.linalg.norm(palm))
        if normal_reach:
            z=shoulder[2]+normal_reach*h
        grip_height=self.opts.get("handle_height")
        grip_y=(self.floor+grip_height*h if grip_height else
                max(shoulder[1]-.65*reach, min(self.floor+(.525 if car else .56)*h,shoulder[1]-(.37 if car else .28)*reach)))
        radius=(.485 if car else .43)*h
        depth=max(.074*h,min(.132*h,beyond+.060*h))
        initial=np.array([shoulder[0]+s*.29*reach,grip_y,z])
        pivot=np.array([initial[0]+s*radius,self.floor,initial[2]+depth])
        handle=initial-pivot
        sign=-s if car or self.opts.get("direction","pull")=="pull" else s
        opening=sign*math.radians(self.opts.get("angle",58))
        angles=opening*smooth((self.times/self.duration-.265)/.51)
        handle_path=R.from_euler("y",angles[:,None]).apply(handle)+pivot
        travel=handle_path-initial
        self.scene.update(pivot=pivot.tolist(),times=self.times.round(6).tolist(),angles=angles.round(7).tolist(),
                          parts=door_parts(self.kind,h,s,pivot,handle,radius),
                          focus=[float(.51*(pivot[0]+self.hip[0])),self.floor+.53*h,float(.4*travel[-1,2]+.08*h)],
                          span=h*1.48,eye=[s*1.16,.52,.33 if sign==-s else -.40],
                          handle=handle.tolist(),contact=[.245,.79],hand=s)
        self.report.update(angle=abs(round(math.degrees(opening),3)),direction="pull" if sign==-s else "push",
                           handle_height_percent=round(100*(grip_y-self.floor)/h,2),reach_percent=round(100*(z-shoulder[2])/h,2))
        # Advance each foot separately. The support foot remains stationary through each transfer.
        segments=max(5,math.ceil(abs(opening)*(radius+.19*h)/(h*.081)))
        def body_at(t):
            angle=opening*smooth(np.clip(t,0,1))
            yaw=angle*.83
            facing=R.from_euler('y',yaw)
            offset=R.from_euler('y',angle).apply(handle)-handle
            # Place the palm behind the handle along the rotating panel normal.
            shift=offset+(initial-self.hip)-facing.apply(initial-self.hip)
            return shift,yaw

        def anchor(side,phase):
            shift,yaw=body_at(phase)
            rest=self.rest[self.legs[side][2]]-self.hip
            return self.hip+shift+R.from_euler("y",yaw).apply(rest),yaw

        for i,time in enumerate(self.times):
            phase=time/self.duration
            t=clamp_phase(phase,.265,.775)
            step=min(segments-1,int(t*segments))
            progress=t*segments-step
            lead=s if step%2==0 else -s
            feet,rotations={},{}
            before,rot0=anchor(lead,0 if step<=1 else (step-.5)/segments)
            after,rot1=anchor(lead,1 if step>=segments-2 else (step+1.5)/segments)
            feet[lead]=before*(1-smooth(progress))+after*smooth(progress)
            rotations[lead]=rot0+(rot1-rot0)*smooth(progress)
            feet[lead][1]+=.024*h*math.sin(math.pi*progress)**2
            feet[-lead],rotations[-lead]=anchor(-lead,0 if step==0 else 1 if step==segments-1 else (step+.5)/segments)
            wanted,yaw=body_at(t)
            body=R.from_euler("y",yaw)
            wanted+=body.apply(X)*(-lead*.009*h*math.sin(math.pi*progress)**2)
            local_feet,local_turns={},{}
            for side,leg in self.legs.items():
                local_feet[side]=self.hip+wanted+body.inv().apply(feet[side]-self.hip-wanted)-self.rest[leg[2]]
                local_turns[side]=R.from_euler('y',rotations[side]-yaw)
            delta=self.legs_at(i,local_feet,wanted,body,local_turns)
            mix=float(smooth(phase/.245)*(1-smooth((phase-.79)/.21)))
            palm_q=R.from_euler("y",angles[i]-yaw)*grip_orientation
            wrist=self.hip+delta+body.inv().apply(handle_path[i]-self.hip-delta)-palm_q.apply(palm)
            error=self.chain((a,b,c),shoulder+delta,wrist,np.array([s*.64,-1.,-.24]),
                             palm_q*self.orient[c],i,mix=mix)
            if mix>.99999:
                self.max_hand_error=max(error,self.max_hand_error)
                self.contact_frames+=1
            self.swing(i,-s,10*math.sin(phase*math.pi)+6*math.sin(t*math.pi*segments))
            if self.head is not None:
                turn_head=R.from_euler("yx",[s*14*mix,7*mix],degrees=True)
                parent=self.orient[self.rig.parents[self.head]]
                self.rotate(self.head,parent.inv()*turn_head*self.orient[self.head],i)

    def preview(self):
        return {"name":self.name,"seconds":self.duration,"times":self.times.tolist(),"scene":self.scene,
                "tracks":[{"node":node,"path":path,"values":self.pose[node][path].round(8).ravel().tolist()}
                          for node,path in sorted(self.changes)],"report":self.report}

    def write(self,path):
        result=self.rig.write_pose(path,self.name,None,self.times,self.pose,self.changes,self.scene,self.edits)
        result["interaction"]=self.report
        return result


def clamp_phase(t,start,end):
    return min(1.,max(0.,(t-start)/(end-start)))
