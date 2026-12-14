"""Build the photographic wardrobe from licensed, aligned, clothed adult scans.

Inputs are 5 self-contained textured GLBs and an optional detailed head in the
same Y-up front view. No image, private project or online model is fetched here.
The seam locations and weights below are calibrated for this sample body.
"""
from __future__ import annotations

import argparse
import copy
from pathlib import Path
import sys
import math

import numpy as np
from scipy import sparse
from scipy.spatial.transform import Rotation

PLUGIN=Path(__file__).resolve().parents[1]/"plugins/evani-mesh"
sys.path.insert(0,str(PLUGIN/"backend"))
from emesh.biped import Biped
from emesh.motion import Rig
from emesh.projection import load_model
from emesh.colour_match import _read_glb, _write_glb, _view
from emesh.templates import load

TITLES=["Tops","Bottoms","Shoes"]
OPTIONS=[("Crew tee","Blue jeans","Leather sneakers"),
         ("Field shirt","Chinos","Lace-up boots"),
         ("Hoodie","Cargo trousers","Retro runners"),
         ("Polo","Dress trousers","Loafers"),
         ("Denim jacket","Joggers","Canvas high tops")]
SLOTS=[("Tops","Top"),("Bottoms","Bottoms"),("Shoes","Shoes")]
COLORS=["#ffffff","#d05636","#234279","#222435","#877364","#386653","#b4c9c4","#8c436a","#ecd8ac","#557cbb","#872423","#8a8550"]
# waist and ankle landmarks in metres. Clothing overlaps at a shared docking ring.
SEAMS=[(.906,.093),(.914,.127),(.938,.122),(.914,.115),(.93,.135)]
OUT=PLUGIN/"assets/mix/everyday.glb"
BONES={"Hips":(None,(0,.902,-.042)), "Spine":("Hips",(0,1.036,-.048)),
       "Spine1":("Spine",(0,1.169,-.049)),"Spine2":("Spine1",(0,1.333,-.053)),
       "Neck":("Spine2",(0,1.489,-.047)), "Head":("Neck",(0,1.569,-.034))}
for side,s in (("Left",1),("Right",-1)):
    for name,parent,p in [
        ("Shoulder","Spine2",(.06,1.393,-.057)),("Arm",side+"Shoulder",(.193,1.419,-.054)),
        ("ForeArm",side+"Arm",(.257,1.172,-.055)),("Hand",side+"ForeArm",(.307,.913,.003)),
        ("UpLeg","Hips",(.108,.887,-.045)),("Leg",side+"UpLeg",(.128,.517,-.022)),
        ("Foot",side+"Leg",(.141,.116,-.056)),("ToeBase",side+"Foot",(.141,.046,.078))]:
        BONES[side+name]=(parent,(p[0]*s,p[1],p[2]))
NAMES=list(BONES)


def smooth(t):
    x=np.clip(t,0.,1.)
    return x*x*(3-2*x)


def inner_arm(y):
    return np.interp(y,[.78,.93,1.02,1.10,1.18,1.27,1.34,1.42,1.58],
                     [.237,.226,.205,.191,.179,.17,.17,.165,.16])


class Piece:
    def __init__(self,a,f):
        self.a=a
        self.f=f
    @property
    def p(self):
        return self.a[:,:3]

    def trim(self,fn):
        """Split boundary triangles, interpolating their UV and normal data."""
        values=fn(*self.p.T)
        keep=values>=0
        faces=self.f
        sides=keep[faces].sum(axis=1)
        new=[]
        extra=[]
        cache={}
        for tri in faces[(sides>0)&(sides<3)]:
            poly=[]
            for j in range(3):
                x,y=tri[j],tri[(j+1)%3]
                if keep[x]:poly.append(x)
                if keep[x]==keep[y]:continue
                edge=(min(x,y),max(x,y))
                if edge not in cache:
                    t=values[x]/(values[x]-values[y])
                    cache[edge]=len(self.a)+len(extra)
                    extra.append(self.a[x]+t*(self.a[y]-self.a[x]))
                poly.append(cache[edge])
            for i in range(1,len(poly)-1):new.append([poly[0],poly[i],poly[i+1]])
        f=faces[sides==3]
        if new:f=np.concatenate([f,np.array(new)])
        a=np.concatenate([self.a,np.asarray(extra)]) if extra else self.a
        indices,inv=np.unique(f.ravel(),return_inverse=True)
        return Piece(a[indices],inv.reshape(-1,3))

    def seam(self,from_y,to_y,delta,rx,rz,cz,side=False,center=0.,back=0.):
        x,y,z=self.p.T
        cx=np.sign(x)*center if side else np.zeros_like(y)
        mask=np.ones(len(x),bool) if side else abs(x)<.239
        original=from_y+np.clip((z+.04)*5,-1,1)*back
        w=smooth(1-abs(y-original)/delta)*mask
        x0,z0=x-cx,z-cz
        length=np.maximum(.25,np.hypot(x0/rx,z0/rz))
        x+=w*x0*(1/length-1)
        z+=w*z0*(1/length-1)
        y+=w*(to_y-original)

    def smooth_surface(self,reps):
        # UV islands share the same position for deformation and normal blending.
        _,unique,inv=np.unique(np.round(self.p,6),axis=0,return_index=True,return_inverse=True)
        inv=inv.ravel()
        fi=inv[self.f]
        edges=np.concatenate((fi[:,[0,1]],fi[:,[1,2]],fi[:,[2,0]]))
        mat=sparse.csr_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(len(unique),)*2)
        mat=mat+mat.T
        mat.data[:]=1.
        mat=sparse.diags(1./np.maximum(mat.sum(axis=1).A.ravel(),1.))@mat
        p=self.p[unique]
        for _ in range(reps):
            p+=.35*(mat@p-p)
            p-=.29*(mat@p-p)
        self.a[:,:3]=p[inv]
        face=p[fi]
        fn=np.cross(face[:,1]-face[:,0],face[:,2]-face[:,0])
        fn/=np.maximum(1.e-10,np.linalg.norm(fn,axis=1,keepdims=True))
        normals=np.zeros_like(p)
        for col in fi.T:np.add.at(normals,col,fn)
        normals/=np.maximum(1.e-9,np.linalg.norm(normals,axis=1,keepdims=True))
        mix=normals[inv]*.6+self.a[:,3:6]*.4
        self.a[:,3:6]=mix/np.maximum(np.linalg.norm(mix,axis=1,keepdims=True),1.e-10)
        self.mat,self.inv,self.idx=mat,inv,unique

    def open_sleeves(self):
        # A scan can join the sleeve to the torso below the armpit. Split
        # along each side, fold both borders inward and keep the shoulder joined.
        center=lambda x,y,z:np.abs(x)-inner_arm(y)
        sides=(self.trim(center),self.trim(lambda x,y,z:-center(x,y,z)))
        for i,side in enumerate(sides):
            x,y,z=side.p.T
            gap=abs(abs(x)-inner_arm(y))
            blend=smooth((1.30-y)/.085)*smooth((y-.94)/.13)
            sign=1 if i==0 else -1
            u=np.clip(gap/.041,0,1)
            x+=np.sign(x)*sign*.014*blend*(1-u)**1.5
            z+=(-.046-z)*blend*(1-np.sqrt(u))
        return sides

    def skin(self,slot):
        x,y,z=self.p[self.idx].T
        a=np.abs(x)
        masks=np.zeros((len(x),len(BONES)))
        def weight(name,v):masks[:,NAMES.index(name)]=v
        def seq(names,steps,portion):
            remaining=portion
            for name,v in zip(names,steps):
                share=remaining*(1.-v)
                weight(name,share)
                remaining=remaining-share
            weight(names[-1],remaining)
        if slot=="Hands":
            for s,side in ((1,"Left"),(-1,"Right")):
                seq([side+"ForeArm",side+"Hand"],[smooth((.955-y)/.093)],(x*s>0).astype(float))
        if slot=="Head":
            seq(["Neck","Head"],[smooth((y-1.545)/.066)],np.ones(len(x)))
        if slot=="Tops":
            # Use a moving armpit boundary. Only blend across the shoulder itself.
            threshold=np.interp(y,[.9,1.04,1.16,1.25,1.315,1.382,1.46,1.52],
                                [.234,.209,.190,.173,.166,.150,.142,.115])
            width=np.interp(y,[1.25,1.34,1.46],[.008,.034,.054])
            arm=smooth((a-threshold+width)/(2*width))
            # Distances along the garment distinguish a sleeve from a nearby
            # torso even at a tight armpit. Spread the bend over the shoulder.
            xyz=self.p[self.idx]
            row,col=self.mat.nonzero()
            graph=sparse.csr_matrix((np.linalg.norm(xyz[row]-xyz[col],axis=1),(row,col)),shape=self.mat.shape)
            def distance(seeds):
                return sparse.csgraph.dijkstra(graph,directed=False,indices=np.flatnonzero(seeds),min_only=True)
            to_arm=distance((a>.225)&(y<1.29))
            to_body=distance((a<.135)&(y<1.30))
            valid=np.isfinite(to_arm)&np.isfinite(to_body)
            arm[valid]=smooth(.5+(to_body[valid]-to_arm[valid])/.305)
            arm=np.maximum(arm,smooth((a-.203)/.057)*smooth((1.50-y)/.11))
            hard=smooth((1.374-y)/.108)
            arm=arm*(1-hard)+hard*(a>inner_arm(y))
            arm*=smooth((a-.084)/.072)*(1-smooth((y-1.43)/.086))
            seq(["Hips","Spine","Spine1","Spine2","Neck"],
                [smooth((y-.961)/.145),smooth((y-1.086)/.172),smooth((y-1.208)/.155),smooth((y-1.445)/.093)],1-arm)
            for s,side in ((1,"Left"),(-1,"Right")):
                seq([side+"Shoulder",side+"Arm",side+"ForeArm",side+"Hand"],
                    [smooth((a-.12+.61*np.maximum(0,1.40-y))/.139),smooth((1.248-y)/.175),smooth((.955-y)/.093)],arm*(x*s>0))
        if slot in ("Bottoms","Shoes"):
            leg=smooth((.914-y)/.165)*smooth((a+.85*np.maximum(0,.684-y))/.10)
            weight("Hips",1.-leg)
            for s,side in ((1,"Left"),(-1,"Right")):
                seq([side+"UpLeg",side+"Leg",side+"Foot",side+"ToeBase"],
                    [smooth((.615-y)/.20),smooth((.199-y)/.068),smooth((z-.045)/.08)],leg*(x*s>0))
        for _ in range(12 if slot in ("Tops","Bottoms") else 2):
            masks=.46*masks+.54*(self.mat@masks)
        i=np.argpartition(-masks,3,axis=1)[:,:4]
        w=np.take_along_axis(masks,i,axis=1)
        w/=np.maximum(w.sum(axis=1,keepdims=True),1.e-8)
        q=np.rint(w*255).astype(int)
        q[np.arange(len(w)),np.argmax(w,axis=1)]+=255-q.sum(axis=1)
        i[q==0]=0
        return i[self.inv],q[self.inv]


def observed(path,head=False):
    m=load_model(path)
    p,n,uv,f=[m[k] for k in ("P","N","UV","F")]
    p[:,1]-=p[:,1].min()
    p*= (.324 if head else 1.82)/np.ptp(p[:,1])
    if not head:
        feet=p[p[:,1]<.08,2]
        back=np.median(p[(p[:,1]>.10)&(p[:,1]<.20),2])
        if (feet.max()+feet.min())/2<back:
            p[:,[0,2]]*=-1;n[:,[0,2]]*=-1
        waist=p[(p[:,1]>.906)&(p[:,1]<.944)&(abs(p[:,0])<.235)]
        p[:,[0,2]]-=((waist.max(0)+waist.min(0))/2)[[0,2]]
        p[:,2]-=.042
    else:
        p[:,1]+=1.82-.324
        mid=p[(p[:,1]>1.61)&(p[:,1]<1.73)]
        p[:,[0,2]]-=((mid.max(0)+mid.min(0))/2)[[0,2]]
        p[:,2]-=.004
    a=np.concatenate([p,n,uv],axis=1)
    return Piece(a,f)


def split(source,index):
    waist,ankle=SEAMS[index]
    # The front of a relaxed shirt hangs slightly lower or higher than its back.
    def belt(x,y,z):
        return np.maximum(y-waist-.009*np.clip((z+.04)*5,-1,1)+.038,np.minimum(abs(x)-.239,y-.65))
    def ankle_line(x,y,z):return y-ankle-.018*np.clip((z+.05)*11,-1,1)
    def neckline(x,y,z):
        return 1.538-np.clip(z+.018,-.073,.075)*.36-y
    sleeves,top=source.trim(neckline).open_sleeves()
    top=top.trim(lambda x,y,z:y-waist-.031-.009*np.clip((z+.04)*5,-1,1))
    long=index in (1,2,4)
    cuff=1.285 if not long else .946
    sleeves=sleeves.trim(lambda x,y,z:y-cuff)
    # All sleeves dock onto the same wrists. Remap local cuff centres
    # before aligning the seams, so a bulkier jacket can share the hands.
    for sign in ((-1,1) if long else ()):
        x,y,z=sleeves.p.T
        under=(sign*x>.232)&(y<cuff+.032)
        if not under.any():continue
        middle=np.percentile(sleeves.p[under],[5,95],axis=0).mean(axis=0)
        fade=(sign*x>.226)*smooth((cuff+.13-y)/.13)
        x+=fade*(sign*.307-middle[0])
        z+=fade*(-.004-middle[2])
        u=x-sign*.307
        r=np.maximum(.23,np.hypot(u/(.043 if long else .032),(z+.004)/(.052 if long else .038)))
        blend=fade*smooth(1-(y-cuff)/.033)
        x+=blend*u*(1/r-1.)
        z+=blend*(z+.004)*(1/r-1.)
        y+=fade*((.914 if long else .925)-cuff)
    x,y,z=sleeves.p.T
    if not long:
        y-=.053*smooth((1.383-y)/.098)
        edge=smooth((1.337-y)/.103)
        dx=x-np.sign(x)*.237
        dz=z+.055
        r=np.maximum(.35,np.hypot(dx/.069,dz/.071))
        x+=edge*dx*(1/r-1)
        z+=edge*dz*(1/r-1)
    fix=smooth((1.21-y)/.12)
    stem=np.interp(y,[.90,.96,1.08,1.23],[.311,.300,.277,.251])
    centerz=np.interp(y,[.90,.96,1.08,1.23],[.001,-.017,-.046,-.057])
    depth=np.interp(y,[.90,.96,1.08,1.23],[.047,.048,.057,.063])*(1.09 if long else .85)
    ux=x-np.sign(x)*stem
    uz=z-centerz
    q=np.clip(np.hypot(ux/(depth*.89),uz/depth),.3,1.9)
    factor=(np.clip(q,.83,1.07)/q-1)*fix
    x+=ux*factor;z+=uz*factor
    top.seam(waist+.031,.895,.125,.202,.143,-.042,back=.009)
    # The collar on the hood and jackets extends further back than the neck.
    x,y,z=top.p.T
    w=smooth(1.-neckline(x,y,z)/.046)
    d=np.maximum(.25,np.hypot(x/.059,(z+.022)/.059))
    x+=w*x*(1/d-1);z+=w*(z+.022)*(1/d-1)
    y+=w*neckline(x,y,z)*.23
    top=Piece(np.vstack([top.a,sleeves.a]),np.vstack([top.f,sleeves.f+len(top.a)]))
    ax,ay,az=top.p.T
    if long:ay+=.067*np.exp(-((abs(ax)-.178)/.049)**2-((ay-1.228)/.14)**2)
    pants=source.trim(lambda x,y,z:-belt(x,y,z)).trim(lambda x,y,z:ankle_line(x,y,z)-.012)
    pants.seam(waist-.038,.921,.125,.185,.12,-.042,back=.009)
    pants.seam(ankle+.012,.112,.14,.065,.077,-.063,True,.141,.018)
    shoe=source.trim(lambda x,y,z:-ankle_line(x,y,z)+.001)
    shoe.seam(ankle+.001,.137,.084,.052,.061,-.063,True,.141,.018)
    return top,pants,shoe


class FashionKit:
    def __init__(self):
        self.doc={"asset":{"version":"2.0","generator":"Evani Mesh · Everyday"},"scene":0,
                  "scenes":[{"name":"Everyday","nodes":[0]}],"nodes":[],"buffers":[{}],"bufferViews":[],
                  "accessors":[],"meshes":[],"materials":[],"textures":[],"images":[],
                  "extras":{"evaniKit":{"version":1,"name":"Everyday","onlyTagged":True,
                      "slots":[{"name":slot,"colors":[key],"default":choice}
                               for (slot,key),choice in zip(SLOTS,("Field shirt","Chinos","Lace-up boots"))],
                      "palettes":{key:COLORS for _,key in SLOTS}}}}
        self.data=bytearray()
        bind=[]
        for name,(parent,p) in BONES.items():
            m=np.eye(4);m[:3,3]=-np.array(p)
            bind.append(m.T.ravel())
            node={"name":name,"translation":(np.array(p)-(BONES[parent][1] if parent else np.zeros(3))).tolist()}
            if parent:self.doc["nodes"][NAMES.index(parent)].setdefault("children",[]).append(NAMES.index(name))
            self.doc["nodes"].append(node)
        self.doc["skins"]=[dict(name="Everyday",skeleton=0,joints=list(range(len(BONES))),inverseBindMatrices=self.add(bind,"MAT4","<f4"))]

    def append(self,key,item):
        self.doc[key].append(item)
        return len(self.doc[key])-1

    def view(self,data):
        self.data.extend(bytes(-len(self.data)%4))
        index=self.append("bufferViews",dict(buffer=0,byteOffset=len(self.data),byteLength=len(data)))
        self.data.extend(data)
        return index

    def add(self,values,kind,dtype="<f4",bounds=False,norm=False):
        a=np.asarray(values,dtype=dtype)
        ctype={"<f4":5126,"u1":5121,"<u2":5123,"<u4":5125}[dtype]
        acc=dict(type=kind,count=len(a),componentType=ctype,bufferView=self.view(a.tobytes()))
        if norm:acc["normalized"]=True
        if bounds:acc.update(min=a.min(0).tolist(),max=a.max(0).tolist())
        return self.append("accessors",acc)

    def maps(self,path):
        doc,blob=_read_glb(path)
        pbr=doc["materials"][0]["pbrMetallicRoughness"]
        result={"metallicFactor":.04,"roughnessFactor":.92,"baseColorFactor":[1,1,1,1]}
        for key in ("baseColorTexture","metallicRoughnessTexture"):
            if key not in pbr:continue
            img=doc["images"][doc["textures"][pbr[key]["index"]]["source"]]
            view=self.view(_view(doc,blob,img["bufferView"]))
            im=self.append("images",dict(bufferView=view,mimeType=img["mimeType"]))
            result[key]={"index":self.append("textures",dict(source=im))}
        return result

    def part(self,mesh,slot,name,pbr,index=None,belongs=None):
        mesh.smooth_surface(2 if slot!="Head" else 3)
        idx,w=mesh.skin(slot)
        x,y,z=mesh.p[mesh.f].mean(1).T
        cloth=np.ones(len(x),bool)
        if slot=="Tops" and not belongs:
            cloth&=~((abs(x)<.06)&(y>1.523)&(z>-.078))
        elif slot in ("Head","Hands") or belongs:cloth[:]=False
        primitives=[]
        for color,mask in ((True,cloth),(False,~cloth)):
            if not np.any(mask):continue
            ids,flat=np.unique(mesh.f[mask].ravel(),return_inverse=True)
            attrs={"POSITION":self.add(mesh.p[ids],"VEC3",bounds=True),
                   "NORMAL":self.add(mesh.a[ids,3:6],"VEC3"),
                   "TEXCOORD_0":self.add(np.rint(65535*np.clip(mesh.a[ids,6:8],0,1)),"VEC2","<u2",norm=True),
                   "JOINTS_0":self.add(idx[ids],"VEC4","u1"),
                   "WEIGHTS_0":self.add(w[ids],"VEC4","u1",norm=True)}
            mat={"name":name if color else "Skin","pbrMetallicRoughness":copy.deepcopy(pbr),"doubleSided":True}
            if color:
                tone,sample=self.tone(mesh,ids,pbr)
                mat["extras"]={"evaniTint":dict(SLOTS)[slot],"evaniFabric":tone,"evaniSample":sample}
            primitives.append(dict(attributes=attrs,indices=self.add(flat.ravel(),"SCALAR","<u2" if len(ids)<65535 else "<u4"),
                                   material=self.append("materials",mat)))
        label=f"{slot}::{name}" if slot in TITLES else name
        node=dict(name=label,skin=0,mesh=self.append("meshes",dict(name=label,primitives=primitives)))
        if slot in TITLES:node["extras"]=dict(evaniPart=dict(slot=slot,choice=name))
        if belongs:
            node["name"]=name
            node["extras"]=dict(evaniPart=dict(slot="Tops",choice=belongs))
        self.doc["scenes"][0]["nodes"].append(self.append("nodes",node))

    def tone(self,mesh,ids,pbr):
        from PIL import Image
        import io
        t=self.doc["textures"][pbr["baseColorTexture"]["index"]]
        img=self.doc["images"][t["source"]]
        with Image.open(io.BytesIO(_view(self.doc,self.data,img["bufferView"]))) as texture:
            w,h=texture.size
            x,y=np.rint(mesh.a[ids,6:8]*[w-1,h-1]).astype(int).T
            tone=int(np.percentile(np.asarray(texture.convert("L"))[y,x],64))
            rgb=np.percentile(np.asarray(texture.convert("RGB"))[y,x],65,axis=0)
            return tone,"#"+"".join(f"{int(v):02x}" for v in rgb)

    def compact_materials(self):
        # Isolate UV islands per modular piece. A clean export should not carry
        # an entire alternate wardrobe in an unused corner of its texture.
        from PIL import Image,ImageDraw
        from scipy import ndimage
        import io
        cache={}
        for mesh in self.doc["meshes"]:
            key=mesh["name"]
            fixed=key.startswith(("Arms ","Hands "))
            label=key.split(" ")[0] if fixed else key
            chosen=[self.doc["materials"][p["material"]] for p in mesh["primitives"]]
            if label not in cache:
                orig=self.doc["textures"][chosen[0]["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
                im=self.doc["images"][orig["source"]]
                base=Image.open(io.BytesIO(_view(self.doc,self.data,im["bufferView"]))).convert("RGB")
                side=1536 if key.startswith(("Head","Tops")) else 1024
                base=base.resize((side,side),Image.Resampling.LANCZOS)
                if key!="Head":
                    mask=Image.new("L",(side,side))
                    draw=ImageDraw.Draw(mask)
                    for prim in mesh["primitives"]:
                        def stream(index,dtype):
                            acc=self.doc["accessors"][index]
                            return np.frombuffer(_view(self.doc,self.data,acc["bufferView"]),dtype=dtype)
                        uv=stream(prim["attributes"]["TEXCOORD_0"],"<u2").reshape(-1,2).astype(float)/65535.*side
                        triangles=stream(prim["indices"],"<u2").reshape(-1,3)
                        for face in uv[triangles].reshape(-1,6).tolist():draw.polygon(face,255)
                    cover=ndimage.maximum_filter(np.asarray(mask),size=11)>0
                    rgb=np.array(base)
                    mean=np.median(rgb[cover],axis=0)
                    rgb[~cover]=mean
                    base=Image.fromarray(rgb)
                stream=io.BytesIO()
                base.save(stream,format="JPEG",quality=92 if key=="Head" else 89,optimize=True)
                image=self.append("images",dict(bufferView=self.view(stream.getvalue()),mimeType="image/jpeg"))
                cache[label]=self.append("textures",dict(source=image))
            for mat in chosen:mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]=cache[label]

    def write(self,out):
        from emesh.mix import repack
        self.compact_materials()
        self.data=repack(self.doc,self.data)
        self.doc["buffers"][0]["byteLength"]=len(self.data)
        out.parent.mkdir(parents=True,exist_ok=True)
        _write_glb(out,self.doc,self.data)
        animate(out)


def animate(path):
    def curve(name,keys):
        return {"bone":name,"space":"local","keys":keys}
    Rig(path).save_clip(path,name="Idle",seconds=3.,tracks=[
        curve("Spine1",[[0,0,0,0],[1.5,-1.4,1.,.3],[3,0,0,0]]),
        curve("Head",[[0,0,-2,0],[1.,1.,2.,.5],[1.9,-1.,3.,1],[3,0,-2,0]]),
        curve("LeftArm",[[0,0,0,-2],[1.5,1,0,-1],[3,0,0,-2]]),
        curve("RightArm",[[0,1,0,2],[1.5,-2,0,1],[3,1,0,2]])])
    actor=Biped(Rig(path))
    times,pose,changed=actor.fit(load("q1-119"))
    actor.rig.write_pose(path,"Walk",None,times,pose,changed)
    Rig(path).save_clip(path,name="Wave",seconds=2.,tracks=[
        curve("RightShoulder",[[0,-2,-5,-9],[1,-1,-5,-11],[2,-2,-5,-9]]),
        curve("RightArm",[[0,0,-11,-55],[1,0,-10,-58],[2,0,-11,-55]]),
        curve("RightForeArm",[[i/30.,0,0,-97+13*math.sin(4*math.pi*i/60.)] for i in range(61)]),
        curve("RightHand",[[i/30.,-5,0,8*math.sin(4*math.pi*i/60.-.5)] for i in range(61)]),
        curve("Spine2",[[0,0,-4,1.5],[1,0,3,-1.],[2,0,-4,1.5]]),
        curve("Head",[[0,0,0,1.5],[1,1,-2,4.],[2,0,0,1.5]])])


def build(directory,out,ids):
    kit=FashionKit()
    src=directory/"part6.glb"
    if src.is_file():
        head=observed(src,True).trim(lambda x,y,z:y-1.541)
        pbr=kit.maps(src)
    else:
        src=directory/"part1.glb"
        head=observed(src).trim(lambda x,y,z:y-1.545)
        pbr=kit.maps(src)
    # Tuck the neck inside the collar using the same sloped ring as the tops.
    h=head.p
    factor=smooth((1.572-h[:,1])/.031)
    length=np.maximum(.4,np.hypot(h[:,0]/.064,(h[:,2]+.022)/.064))
    h[:,0]+=factor*h[:,0]*(1/length-1)
    h[:,2]+=factor*(h[:,2]+.022)*(1/length-1)
    h[:,1]+=factor*(-.036-.43*np.clip(h[:,2]+.018,-.073,.075))
    kit.part(head,"Head","Head",pbr)
    natural=observed(directory/"part1.glb")
    hands=natural.trim(lambda x,y,z:np.minimum(.951-y,abs(x)-.245))
    hands.seam(.951,.956,.047,.025,.032,-.004,True,.307)
    handmap=kit.maps(directory/"part1.glb") if src.name!="part1.glb" else pbr
    arms=natural.open_sleeves()[0].trim(lambda x,y,z:1.215-y)
    ax,ay,az=arms.p.T
    cuff=smooth((ay-1.144)/.071)
    ax+=(np.sign(ax)*.228-ax)*cuff*.63
    az+=(-.054-az)*cuff*.64
    arms.p[:,1]+=.087*smooth((arms.p[:,1]-1.092)/.123)
    for i in ids:
        path=directory/f"part{i}.glb"
        source=observed(path)
        pbr=kit.maps(path) if i!=1 else handmap
        for slot,name,mesh in zip(TITLES,OPTIONS[i-1],split(source,i-1)):
            kit.part(mesh,slot,name,pbr,i-1)
        if i in (1,4):
            kit.part(Piece(arms.a.copy(),arms.f),"Tops",f"Arms {i}",handmap,i-1,OPTIONS[i-1][0])
        else:
            kit.part(Piece(hands.a.copy(),hands.f),"Hands",f"Hands {i}",handmap,i-1,OPTIONS[i-1][0])
    kit.write(out)
    print(out.name,len(kit.doc["meshes"]),"meshes",out.stat().st_size,"bytes")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--out",type=Path,default=OUT)
    parser.add_argument("--ids",type=int,nargs="+",default=[1,2,3,4,5])
    args=parser.parse_args()
    build(args.directory,args.out,args.ids)
