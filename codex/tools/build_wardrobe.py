"""Build the original Evani streetwear kit, in metres in a Y-up bind pose.

Every choice is a separate skinned mesh. The GLB is the source library for
the compiler, which emits only the parts selected for an individual look.
Run with the plugin's locked Python environment. No assets are downloaded.
"""
import json
import math
from pathlib import Path
import sys
import tempfile

import numpy as np
from scipy.spatial.transform import Rotation as R

PLUGIN=Path(__file__).resolve().parents[1]/"plugins/evani-mesh"
sys.path.insert(0,str(PLUGIN/"backend"))
from emesh.colour_match import _write_glb
from emesh.biped import Biped
from emesh.motion import Rig
from emesh.templates import load

PI=math.pi
TAU=math.tau
V=np.array
OUTPUT=PLUGIN/"assets/mix/streetwear.glb"
THREAD="#f9edcf"
INK="#221e2a"
SOLE="#fffae9"
BRASS="#db9c49"
STEEL="#96aabd"
ZIP="#413947"
SKIN="Skin"
HAIR="Hair"
TOP="Top"
TRIM="Trim"
PANTS="Bottoms"
SHOE="Shoes"
FRAME="Accessory"
TONE=["#bb7047","#f2c397","#824832","#58322a","#e09a67","#d68861","#955e46","#673f38"]
WOOL=["#282334","#613a26","#171721","#b95234","#d69f58","#867885","#743a69","#355779"]
COLORS=["#f55c2b","#2f6bff","#ff4fa3","#ffcf35","#96d42a","#6f48bf","#327b65","#f6eddb","#242332","#97d0ea","#bc404e","#817568"]
DENIM=["#334772","#202637","#325580","#5781ad","#46867e","#787c57","#623941","#aa774e","#bda78d","#ebdcc2"]
MATERIALS={SKIN:TONE,HAIR:WOOL,TOP:COLORS,TRIM:[THREAD,*COLORS[1:]],PANTS:DENIM,
           SHOE:["#ea572e",*COLORS[1:]],FRAME:["#252233",*COLORS[1:]]}
TITLES={"Tops":("Varsity",["Top","Trim"]),"Bottoms":("Denim",["Bottoms"]),
        "Shoes":("High tops",["Shoes"]),"Hair":("Curls",["Hair"]),
        "Accessories":("Round frames",["Accessory"])}
BONES={
 "Hips":(None,(0,.895,0)),"Spine":("Hips",(0,.992,0)),
 "Spine1":("Spine",(0,1.121,0)),"Spine2":("Spine1",(0,1.286,0)),
 "Neck":("Spine2",(0,1.432,0)),"Head":("Neck",(0,1.49,.007))}
for side,s in (("Left",1),("Right",-1)):
    for name,parent,p in [
        ("Shoulder","Spine2",(.074,1.345,0)),("Arm",side+"Shoulder",(.211,1.35,0)),
        ("ForeArm",side+"Arm",(.344,1.127,.008)),("Hand",side+"ForeArm",(.426,.914,.063)),
        ("UpLeg","Hips",(.102,.885,0)),("Leg",side+"UpLeg",(.114,.508,.028)),
        ("Foot",side+"Leg",(.121,.126,-.003)),("ToeBase",side+"Foot",(.121,.055,.134))]:
        BONES[side+name]=(parent,(p[0]*s,p[1],p[2]))
NAMES=list(BONES)
SIDES=[("Left",1),("Right",-1)]


def linear(hexcolor):
    c=V([int(hexcolor[k:k+2],16)/255 for k in (1,3,5)])
    return np.where(c<=.04045,c/12.92,((c+.055)/1.055)**2.4)


def normalized(v):
    return v/max(1.e-10,np.linalg.norm(v))


def blend(a,b,t):
    t=min(1.,max(0.,t))
    t=t*t*(3-2*t)
    return {a:1.-t,b:t}


def torso(p):
    y=p[1]
    if y<1.035:return blend("Hips","Spine",(y-.916)/.119)
    if y<1.19:return blend("Spine","Spine1",(y-1.035)/.155)
    return blend("Spine1","Spine2",(y-1.19)/.125)


def arm(side):
    def weights(p):
        y=p[1]
        if y>1.27:
            return blend("Spine2",side+"Arm",(abs(p[0])-.133+max(0,1.35-y)*.5)/.126)
        if y>1.:return blend(side+"Arm",side+"ForeArm",(1.213-y)/.162)
        return blend(side+"ForeArm",side+"Hand",(.945-y)/.062)
    return weights


def leg(side):
    def weights(p):
        y=p[1]
        if y>.704:return blend("Hips",side+"UpLeg",(.94-y)/.165)
        if y>.24:return blend(side+"UpLeg",side+"Leg",(.604-y)/.185)
        return blend(side+"Leg",side+"Foot",(.177-y)/.091)
    return weights


def byte_data(document,buf,array,kind,dtype,bounds=False,normalized=False):
    a=np.asarray(array,dtype=dtype)
    buf.extend(bytes(-len(buf)%4))
    view=dict(buffer=0,byteOffset=len(buf),byteLength=a.nbytes)
    buf.extend(a.tobytes())
    document["bufferViews"].append(view)
    component={"<f4":5126,"<u2":5123,"u1":5121,"<u4":5125}[dtype]
    acc=dict(bufferView=len(document["bufferViews"])-1,componentType=component,type=kind,count=len(a))
    if bounds:acc.update(min=a.min(axis=0).tolist(),max=a.max(axis=0).tolist())
    if normalized:acc["normalized"]=True
    document["accessors"].append(acc)
    return len(document["accessors"])-1


class Wardrobe:
    def __init__(self):
        self.binary=bytearray()
        self.doc={"asset":{"version":"2.0","generator":"Evani Mesh · Streetwear"},"scene":0,
                  "scenes":[{"name":"Streetwear parts","nodes":[0]}],
                  "nodes":[],"buffers":[{}],"bufferViews":[],"accessors":[],"meshes":[],"materials":[],
                  "extras":{"evaniKit":{"version":1,"name":"Streetwear","onlyTagged":True,
                             "slots":[{"name":k,"default":v,"colors":colors,"optional":k=="Accessories"}
                                      for k,(v,colors) in TITLES.items()],
                             "palettes":MATERIALS}}}
        bind=[]
        for i,(name,(parent,p)) in enumerate(BONES.items()):
            m=np.eye(4);m[:3,3]=-V(p)
            bind.append(m.T.ravel())
            node={"name":name,"translation":(V(p)-(BONES[parent][1] if parent else V([0,0,0]))).tolist()}
            if parent:self.doc["nodes"][NAMES.index(parent)].setdefault("children",[]).append(i)
            self.doc["nodes"].append(node)
        self.doc["skins"]=[{"name":"Evani biped","skeleton":0,"joints":list(range(len(NAMES))),
                       "inverseBindMatrices":self.accessor(bind,"MAT4","<f4")}]
        self.material={}
        for name in [*MATERIALS,"Details","Metal","Eyes"]:
            self.material[name]=len(self.doc["materials"])
            color=MATERIALS.get(name,["#ffffff"])[0]
            m={"name":name,"pbrMetallicRoughness":{"baseColorFactor":[*linear(color),1.],
                 "metallicFactor":.65 if name=="Metal" else 0.,
                 "roughnessFactor":.27 if name in ("Metal","Eyes") else .73 if name==SKIN else .85}}
            if name in MATERIALS:m["extras"]={"evaniTint":name}
            self.doc["materials"].append(m)

    def accessor(self,*args,**kwargs):
        return byte_data(self.doc,self.binary,*args,**kwargs)

    def begin(self,slot,choice):
        self.slot,self.choice=slot,choice
        self.groups={}

    def end(self):
        title=(self.slot+"::" if self.slot else "")+self.choice
        mesh={"name":title,"primitives":[]}
        for material,(verts,colors,indices,weights,faces) in self.groups.items():
            pos=V(verts)
            tris=V(faces,int)
            normals=np.zeros_like(pos)
            a,b,c=pos[tris].transpose(1,0,2)
            fn=np.cross(b-a,c-a)
            norm=np.linalg.norm(fn,axis=1)
            assert np.min(norm)>1.e-13,title
            for column in tris.T:np.add.at(normals,column,fn/norm[:,None])
            normals/=np.maximum(1.e-8,np.linalg.norm(normals,axis=1,keepdims=True))
            assert np.min(np.linalg.norm(normals,axis=1))>.99,title
            attrs={"POSITION":self.accessor(pos,"VEC3","<f4",True),
                   "NORMAL":self.accessor(normals,"VEC3","<f4"),
                   "COLOR_0":self.accessor(np.rint(np.clip(colors,0,1)*255),"VEC4","u1",normalized=True),
                   "JOINTS_0":self.accessor(indices,"VEC4","u1"),
                   "WEIGHTS_0":self.accessor(weights,"VEC4","<f4")}
            p={"attributes":attrs,"material":self.material[material],
               "indices":self.accessor(tris.ravel(),"SCALAR","<u2" if len(verts)<65535 else "<u4")}
            mesh["primitives"].append(p)
        node={"name":title,"skin":0,"mesh":len(self.doc["meshes"])}
        if self.slot:node["extras"]={"evaniPart":{"slot":self.slot,"choice":self.choice}}
        self.doc["scenes"][0]["nodes"].append(len(self.doc["nodes"]))
        self.doc["nodes"].append(node)
        self.doc["meshes"].append(mesh)

    def surface(self,rings,color,joint,shade=1.,caps=True,finish=None):
        mat=finish or ("Details" if color.startswith("#") else color)
        verts,colors,indices,weights,faces=self.groups.setdefault(mat,([],[],[],[],[]))
        tint=linear(color) if color.startswith("#") else np.ones(3)
        rings=np.asarray(rings,float)
        start=len(verts)
        def vert(p,level):
            verts.append(p)
            c=tint*(shade(level,p) if callable(shade) else shade)
            colors.append([*c,1.])
            w=joint(p) if callable(joint) else joint
            w={w:1.} if isinstance(w,str) else w
            pairs=[(NAMES.index(k),v) for k,v in w.items() if v>1.e-7]
            indices.append([k for k,_ in pairs]+[0]*(4-len(pairs)))
            weights.append([v for _,v in pairs]+[0.]*(4-len(pairs)))
        for i,ring in enumerate(rings):
            for p in ring:vert(p,i)
        count=len(rings[0])
        v=rings[1 if len(rings)>2 else 0]
        outward=np.dot(np.cross(v[1]-v[0],rings[-1].mean(axis=0)-rings[0].mean(axis=0)),v[0]-v.mean(axis=0))>0
        def tri(a,b,c):
            faces.append((a,b,c) if outward else (b,a,c))
        for i in range(len(rings)-1):
            for k in range(count):
                a=start+i*count+k;b=start+i*count+(k+1)%count
                tri(a,b,b+count);tri(a,b+count,a+count)
        if caps:
            for lev,first in ((0,True),(len(rings)-1,False)):
                mid=len(verts);vert(rings[lev].mean(axis=0),lev)
                for k in range(count):
                    x=start+lev*count+k;y=start+lev*count+(k+1)%count
                    if first:tri(y,x,mid)
                    else:tri(x,y,mid)

    def loft(self,rows,color,joint,n=24,power=1.,shade=1.,finish=None):
        # row = (y, x radius, z radius, optional z offset, optional x offset)
        a=np.arange(n)*TAU/n
        def signed(z):return np.sign(z)*np.abs(z)**power
        x,z=signed(np.sin(a)),signed(np.cos(a))
        rings=[]
        for row in rows:
            y,w,d,z0,x0=(*row,*([0.]*(5-len(row))))
            rings.append(np.stack((x0+w*x,0*x+y,z0+d*z),axis=1))
        self.surface(rings,color,joint,shade,finish=finish)

    def ball(self,p,r,color,joint,shade=1.,n=14,m=8,angles=None,finish=None):
        a=np.arange(n)*TAU/n
        t=np.linspace(-PI/2+.065,PI/2-.065,m+1)[:,None]
        v=np.stack((np.sin(a)*np.cos(t),np.broadcast_to(np.sin(t),(m+1,n)),np.cos(a)*np.cos(t)),axis=2)*r
        if angles is not None:v=v@R.from_euler("xyz",angles,degrees=True).as_matrix().T
        self.surface(v+V(p),color,joint,shade,finish=finish)

    def tube(self,centers,radii,color,joint,n=12,shade=1.,finish=None):
        rings=[]
        centers=np.array(centers,float)
        a=np.arange(n)*TAU/n
        prev=None
        for i,c in enumerate(centers):
            t=normalized(centers[min(i+1,len(centers)-1)]-centers[max(i-1,0)])
            if prev is None:
                pref=V([0,0,1]) if abs(t[2])<.9 else V([0,1,0])
                u=normalized(np.cross(t,pref))
            else:u=normalized(prev-(prev@t)*t)
            v=np.cross(u,t)
            prev=u
            r=radii if np.isscalar(radii) else radii[i]
            w,d=(r,r) if np.isscalar(r) else r
            rings.append(c+np.sin(a)[:,None]*u*w+np.cos(a)[:,None]*v*d)
        self.surface(rings,color,joint,shade,finish=finish)

    def seam(self,points,r,color,weight,shade=1.,finish=None):
        v=V(points,float)
        self.tube(v,[r]*len(v),color,weight,n=7,shade=shade,finish=finish)

    def write(self,path):
        self.doc["buffers"][0]["byteLength"]=len(self.binary)
        _write_glb(path,self.doc,bytes(self.binary))


def skin(w):
    w.begin(None,"Face and hands")
    head="Head"
    w.loft([(1.351,.067,.067),(1.39,.075,.069),(1.47,.067,.065),(1.55,.069,.061)],
           SKIN,lambda p:blend("Neck","Head",(p[1]-1.435)/.075),shade=.85)
    w.loft([(1.471,.033,.044,.042),(1.48,.071,.074,.044),(1.50,.099,.098,.035),
            (1.535,.128,.120,.021),(1.579,.146,.137,.011),(1.625,.151,.146,.005),
            (1.680,.155,.148,.002),(1.727,.152,.147),(1.77,.141,.135,-.004),
            (1.81,.118,.111,-.008),(1.834,.077,.081,-.009),(1.844,.04,.05,-.009)],
           SKIN,head,36,.91,shade=lambda l,p:.78 if l<=1 else .94 if l<=3 else 1.)
    for side,s in SIDES:
        w.ball((.15*s,1.597,-.006),(.03,.046,.023),SKIN,head)
        w.ball((.16*s,1.596,.011),(.015,.028,.008),SKIN,head,.66)
        w.ball((.163*s,1.565,.014),(.009,.009,.009),BRASS,head,finish="Metal")
        # Eye whites follow the curvature of the cheeks.
        w.ball((.056*s,1.629,.144),(.035,.035,.015),"#fff5df",head,n=20,m=12,angles=[0,s*16,0],finish="Eyes")
        w.ball((.051*s,1.629,.157),(.020,.028,.009),"#553127",head,n=18,m=10,angles=[0,s*14,0],finish="Eyes")
        w.ball((.050*s,1.630,.163),(.014,.023,.006),"#19131d",head,finish="Eyes")
        w.ball((.05*s-.005,1.64,.169),(.005,.006,.003),"#ffffff",head,n=10,m=6,finish="Eyes")
        w.tube([(.020*s,1.682,.146),(.036*s,1.689,.147),(.062*s,1.693,.140),(.084*s,1.688,.130),(.096*s,1.683,.120)],
               [.005,.009,.010,.007,.002],HAIR,head)
        w.seam([(.023*s,1.638,.153),(.039*s,1.657,.153),(.064*s,1.661,.145),(.088*s,1.648,.135)],.0035,HAIR,head)
        for k in range(3):
            w.ball((s*(.071+.011*k),1.58+.004*(k%2),.135-.005*k),.0025,SKIN,head,.62,n=7,m=4)
    w.ball((0,1.589,.149),(.024,.022,.023),SKIN,head,n=16,m=9)
    w.tube([(-.045,1.551,.134),(-.030,1.543,.142),(0,1.539,.145),(.030,1.544,.142),(.046,1.554,.134)],
           [.002,.004,.0045,.004,.0015],"#65342e",head,n=9)
    w.ball((0,1.53,.140),(.020,.004,.003),SKIN,head,.82)
    for side,s in SIDES:
        hand=side+"Hand"
        w.ball((s*.44,.871,.078),(.037,.068,.048),SKIN,hand,angles=[-12,0,s*19],n=16)
        for i,dz in enumerate((.036,.012,-.012,-.036)):
            y=.866-(.086 if i in (0,3) else .101)
            w.tube([(s*.45,.859,.085+dz),(s*.458,.822,.094+dz),(s*.453,y+.013,.10+dz),(s*.446,y,.102+dz)],
                   [.013,.014,.012,.006],SKIN,hand,n=9,shade=1.-.04*i)
        w.tube([(s*.423,.89,.103),(s*.416,.862,.124),(s*.421,.827,.142),(s*.425,.821,.138)],
               [.017,.019,.016,.009],SKIN,hand,n=10)
        w.tube([(s*.414,.942,.052),(s*.426,.913,.063),(s*.437,.886,.072)],
               [.042,.039,.037],SKIN,arm(side),n=14)
    w.end()

def hair_and_glasses(w):
    rng=np.random.default_rng(411)
    head="Head"
    for style in ["Curls","Side sweep","High bun","Beanie","Cap"]:
        w.begin("Hair",style)
        # Back and sides stop at the hairline, leaving the forehead clear.
        w.ball((0,1.707,-.042),(.159,.153,.134),HAIR,head,n=24,m=10)
        for s in (-1,1):
            w.ball((.134*s,1.677,.023),(.027,.073,.054),HAIR,head,.83)
        w.loft([(1.713,.153,.137),(1.748,.161,.156),(1.80,.147,.147),(1.851,.087,.104),(1.863,.041,.045)],
               HAIR,head,n=24)
        if style=="Curls":
            for y,r,n in [(1.760,.143,14),(1.812,.130,13),(1.86,.089,9),(1.89,.034,4)]:
                for i in range(n):
                    t=i*TAU/n+17*y
                    w.ball((r*math.cos(t),y+rng.uniform(-.011,.010),r*math.sin(t)-.006),
                           rng.uniform(.040,.059,3),HAIR,head,rng.uniform(.68,1.17),n=11,m=7)
            for s in (-1,1):
                for i in range(3):
                    w.ball((s*.139,1.712-i*.021,.048-i*.014),(.027,.029,.03),HAIR,head,.72,n=10,m=6)
        elif style=="Side sweep":
            for i in range(5):
                w.ball((-.065+i*.031,1.774+i*.013,.093-i*.018),(.117,.052,.086),HAIR,head,1-.085*i,
                       n=20,m=9,angles=(12,-8,24))
            for i in range(5):
                w.ball((.124+i*.002,1.74+i*.013,.047),(.044,.018,.079),HAIR,head,.8,n=12,m=7,angles=(20,15,12))
        elif style=="High bun":
            w.ball((0,1.828,-.076),(.106,.092,.103),HAIR,head,.9,n=18,m=9)
            w.ball((0,1.892,-.073),(.094,.087,.094),HAIR,head,n=18,m=9)
            w.loft([(1.845,.095,.098,-.072),(1.862,.101,.101,-.072),(1.87,.094,.098,-.072)],TRIM,head)
            for s in (-1,1):
                w.tube([(s*.043,1.788,.124),(s*.117,1.73,.107),(s*.146,1.661,.066),(s*.148,1.564,.031),(s*.116,1.505,.025)],
                       [.023,.031,.023,.014,.003],HAIR,head,n=11)
        elif style=="Beanie":
            w.loft([(1.721,.173,.169),(1.769,.177,.177),(1.826,.164,.161,-.005),
                    (1.885,.115,.115,-.016),(1.919,.06,.062,-.026),(1.93,.017,.024,-.036)],HAIR,head,n=30)
            w.loft([(1.697,.160,.164),(1.703,.18,.176),(1.755,.182,.182),(1.764,.173,.176)],HAIR,head,n=32,shade=.77)
            for i in range(40):
                t=i*TAU/40
                w.seam([(.179*math.sin(t),1.706,.176*math.cos(t)),(.182*math.sin(t),1.753,.18*math.cos(t))],.002,HAIR,head,.65)
            w.ball((.051,1.731,.173),(.03,.022,.006),THREAD,head,angles=(0,18,0))
            w.ball((.051,1.731,.179),(.011,.011,.003),TOP,head)
        else:
            w.loft([(1.706,.168,.168),(1.735,.172,.177),(1.785,.172,.173),(1.839,.143,.15),
                    (1.872,.105,.119),(1.896,.033,.036)],HAIR,head,n=28,power=.93)
            w.ball((0,1.72,.133),(.17,.015,.145),HAIR,head,n=28,m=8,angles=(6,0,0))
            w.ball((0,1.729,.147),(.160,.010,.125),HAIR,head,1.12,n=24,m=6,angles=(6,0,0))
            w.ball((0,1.899,0),(.022,.012,.022),HAIR,head)
            w.ball((0,1.788,.174),(.034,.031,.006),THREAD,head)
            w.ball((0,1.788,.180),(.021,.018,.003),TOP,head)
        w.end()

    for style in ("Round frames","Sunglasses","Headphones","Wristwatch","Gold chain"):
        w.begin("Accessories",style)
        if style in ("Round frames","Sunglasses"):
            dark=style=="Sunglasses"
            for s in (-1,1):
                center=V([.063*s,1.624,.169])
                a=np.linspace(0,TAU-.008,32)
                power=.68 if dark else 1.
                points=np.stack((.053*np.sign(np.cos(a))*np.abs(np.cos(a))**power,
                                 .041*np.sign(np.sin(a))*np.abs(np.sin(a))**power,np.zeros(32)),axis=1)
                points=points@R.from_euler("y",s*13,degrees=True).as_matrix().T+center
                # Stable winding even when the path returns to its starting point.
                w.seam(points[:18],.0058,FRAME,head)
                w.seam(points[16:],.0058,FRAME,head)
                w.tube([(s*.113,1.641,.157),(s*.132,1.638,.114),(s*.162,1.63,.02),(s*.164,1.62,-.01)],
                       [.006,.005,.005,.004],FRAME,head,n=8)
                w.ball((s*.114,1.638,.161),.006,BRASS,head,n=8,m=5,finish="Metal")
                if dark:
                    w.ball(center,(.055,.043,.009),"#161626",head,n=22,m=8,finish="Eyes",angles=(0,s*13,0))
                    w.seam([(s*.066,1.656,.18),(s*.086,1.641,.176)],.0024,"#5d6777",head)
            w.seam([(-.016,1.634,.184),(0,1.637,.186),(.016,1.634,.184)],.0046,FRAME,head)
        elif style=="Headphones":
            a=np.linspace(-PI/2,PI/2,25)
            w.seam([(.207*math.sin(t),1.624+.33*math.cos(t),-.01) for t in a],.017,FRAME,head)
            for s in (-1,1):
                w.ball((s*.188,1.605,-.007),(.034,.075,.069),INK,head,n=18)
                w.ball((s*.209,1.605,-.007),(.033,.073,.07),FRAME,head,n=20)
                w.ball((s*.238,1.605,-.007),(.008,.045,.042),THREAD,head,n=18)
                w.ball((s*.245,1.605,-.007),(.005,.030,.029),FRAME,head,n=18)
        elif style=="Wristwatch":
            center=V([.427,.927,.061])
            w.tube([center+[.004,-.012,0],center+[-.004,.012,0]],[.053,.052],FRAME,"LeftHand",n=18)
            w.ball(center+V([.032,0,.043]),(.029,.031,.011),STEEL,"LeftHand",angles=(0,29,0),finish="Metal")
            w.ball(center+V([.035,0,.05]),(.023,.026,.008),INK,"LeftHand",angles=(0,29,0),finish="Eyes")
        else:
            for s in (-1,1):
                pts=[(.083*s,1.43,.037),(.103*s,1.411,.098),(.084*s,1.351,.144),(.054*s,1.29,.156),(0,1.238,.174)]
                w.seam(pts,.0046,BRASS,torso,finish="Metal")
            w.ball((0,1.228,.174),(.018,.021,.006),BRASS,torso,finish="Metal")
        w.end()


def sleeve(w,side,s,style):
    j=arm(side)
    long=style in ("Hoodie","Varsity","Track jacket")
    points=[(.148,1.339,-.003),(.17,1.349,0),(.201,1.346,0),(.228,1.329,0),
            (.258,1.289,.001),(.286,1.237,.003),(.323,1.171,.005),(.344,1.127,.008),
            (.36,1.085,.019),(.389,1.013,.038),(.407,.963,.05),(.416,.938,.058),(.426,.914,.063)]
    radii=[.061,.072,.077,.081,.081,.073,.067,.062,.059,.054,.047,.042,.039]
    color=TRIM if style=="Varsity" else TOP
    sign=V([s,1,1])
    v=V(points)*sign
    if long:
        sleeve_width=.009 if style in ("Hoodie","Varsity") else .001
        rr=V(radii[:11])+sleeve_width
        rr[7]+=.009
        rr[10]+=.006
        w.tube(v[:11],rr,color,j,n=20)
        w.tube(v[10:13],[.052,.049,.043],TOP,j,n=18,shade=.76)
        if style=="Varsity":
            w.tube([v[10]*.68+v[11]*.32,v[11]],[.052,.051],TRIM,j,n=18)
        if style=="Track jacket":
            w.seam([v[i]+V([s*(radii[i]-.002),.016,.031]) for i in range(3,11)],.009,TRIM,j)
    else:
        stop=6 if style=="Overshirt" else 5
        w.tube(v[:stop+1],V(radii[:stop+1])+.007,color,j,n=20)
        w.tube([v[stop]*.72+v[stop-1]*.28,v[stop],v[stop]*.86+v[stop+1]*.14],
               [.081,.08,.079],TOP,j,n=18,shade=.81)
        w.tube(v[stop-1:],V(radii[stop-1:])*.82,SKIN,j,n=18)
        if style=="Ringer tee":
            w.tube([v[stop],v[stop]*.79+v[stop+1]*.21],[.081,.079],TRIM,j,n=20)


def tops(w):
    for style in ("Varsity","Ringer tee","Hoodie","Overshirt","Track jacket"):
        w.begin("Tops",style)
        casual=style in ("Ringer tee","Overshirt")
        loose=1.05 if style=="Hoodie" else .973 if casual else 1.
        hem=.867 if casual else .893
        rows=[(hem,.185,.126,0),(hem+.011,.197,.132,0),(.95,.205,.135,.001),
              (.97,.203,.131,.003),(1.036,.189,.123,.002),(1.159,.196,.132,.003),
              (1.248,.222,.142,.004),(1.322,.237,.136,0),(1.36,.222,.117,-.002),
              (1.389,.181,.104,-.003),(1.418,.121,.092,0),(1.431,.084,.08,.002)]
        w.loft([(y,x*loose,z*loose,v) for y,x,z,v in rows],TOP,torso,n=32,power=.84,
               shade=lambda l,p:.78 if l==0 else .90 if l<=2 else 1.)
        for side,s in SIDES:sleeve(w,side,s,style)
        w.loft([(1.408,.105,.099),(1.427,.097,.092),(1.438,.082,.08),(1.44,.076,.076)],
               TRIM if style in ("Varsity","Ringer tee","Overshirt") else TOP,torso,shade=.84)
        if not casual:
            w.loft([(.868,.181,.127),(.878,.197,.133),(.908,.199,.135),(.915,.192,.13)],
                   TOP,torso,n=32,power=.83,shade=.71)
        if style=="Varsity":
            w.loft([(.886,.198,.135),(.896,.20,.137)],TRIM,torso,n=32,power=.83)
            w.loft([(1.405,.111,.105),(1.424,.112,.103),(1.449,.090,.085),(1.455,.08,.079)],TOP,torso,n=25)
            w.seam([(0,y,z*loose+v+.003) for y,x,z,v in rows[1:]],.006,TOP,torso,.61)
            for y,x,z,v in (rows[1],rows[3],rows[4],(1.11,.196,.13,.004),rows[5],rows[6],rows[7],rows[9]):
                w.ball((0,y,z*loose+v+.009),(.009,.009,.004),THREAD,torso,n=9,m=5)
            # Original chenille diamond patch and two matching pocket welts.
            w.ball((-.106,1.259,.141),(.044,.047,.008),TRIM,torso,n=20,m=8,angles=(0,-16,0))
            w.ball((-.106,1.259,.148),(.032,.035,.005),INK,torso,n=20,m=8,angles=(0,-16,0))
            w.seam([(-.122,1.265,.151),(-.107,1.248,.155),(-.087,1.274,.159)],.0045,THREAD,torso)
            for s in [-1,1]:
                w.seam([(s*.093,.978,.127),(s*.141,1.052,.105)],.010,TRIM,torso)
        elif style=="Hoodie":
            w.ball((0,1.36,-.108),(.192,.135,.104),TOP,torso,n=24,m=12,shade=.79)
            for s in [-1,1]:
                w.tube([(s*.064,1.47,-.103),(s*.129,1.427,-.03),(s*.127,1.397,.068),(s*.05,1.37,.114)],
                       [.04,.05,.047,.029],TOP,torso,n=14,shade=.93)
                w.ball((s*.042,1.373,.143),(.012,.012,.006),INK,torso,n=9,m=5)
                drop=1.154 if s==1 else 1.18
                w.seam([(s*.042,1.373,.143),(s*.046,1.281,.168),(s*.051,drop,.16)],.0046,TRIM,torso)
                w.seam([(s*.051,drop,.16),(s*.051,drop-.02,.159)],.0055,BRASS,torso,finish="Metal")
            w.loft([(.946,.095,.021,.126),(.962,.132,.027,.117),(1.007,.128,.03,.111),
                    (1.075,.082,.025,.115),(1.092,.078,.018,.117)],TOP,torso,n=24,power=.7,shade=.84)
        elif style=="Ringer tee":
            w.loft([(1.203,.207,.136,.004),(1.243,.2165,.14,.004)],TRIM,torso,n=32,power=.84)
            w.loft([(1.174,.198,.134,.004),(1.187,.202,.1355,.004)],TRIM,torso,n=32,power=.84)
            w.ball((.102,1.265,.14),(.023,.025,.006),TRIM,torso,angles=(0,16,0))
        elif style=="Overshirt":
            w.loft([(.87,.061,.012,.128),(.973,.064,.013,.124),(1.03,.062,.012,.118),
                    (1.16,.061,.014,.127),(1.265,.055,.014,.139),(1.36,.042,.018,.112),(1.424,.019,.012,.083)],
                   TRIM,torso,n=16,power=.46)
            for s in [-1,1]:
                w.seam([(s*.063,y,z*loose+v+.003) for y,x,z,v in rows[1:-2]],.005,TOP,torso,.73)
                w.tube([(s*.106,1.414,.066),(s*.095,1.372,.111),(s*.099,1.304,.153)],
                       [(.053,.018),(.045,.018),(.004,.008)],TOP,torso,n=12,shade=.7)
                w.loft([(1.158,.032,.011,.12,.124*s),(1.179,.042,.014,.119,.124*s),
                        (1.24,.043,.014,.122,.124*s)],TOP,torso,n=12,power=.54,shade=.86)
        else:
            w.loft([(1.388,.132,.103),(1.418,.118,.10),(1.453,.098,.092),(1.469,.094,.084)],
                   TOP,torso,n=24,shade=.72)
            w.seam([(0,y,z*loose+v+.004) for y,x,z,v in rows[1:]],.006,TRIM,torso)
            w.ball((0,1.35,.143),(.01,.025,.007),STEEL,torso,finish="Metal")
            for s in [-1,1]:
                w.seam([(s*.025,1.235,.146),(s*.09,1.26,.142),(s*.181,1.30,.111)],.012,TRIM,torso)
        w.end()


def bottoms(w):
    for style in ("Denim","Cargo trousers","Track pants","Joggers","City shorts"):
        w.begin("Bottoms",style)
        wide=style in ("Cargo trousers","City shorts")
        w.loft([(.794,.105,.032),(.815,.155,.062),(.854,.181,.094),(.9,.174,.104),(.934,.15,.089)],
               PANTS,"Hips",n=28,power=.81,shade=.96)
        for side,s in SIDES:
            j=leg(side)
            def row(y,rx,rz,z=0):
                return (y,rx,rz,z,s*(.102+(.89-y)*.025))
            rows=[row(.139,.063,.071),row(.177,.073,.075),row(.204,.074,.077),row(.229,.071,.074),
                  row(.344,.08,.082,.009),row(.438,.086,.084,.019),row(.485,.083,.086,.022),
                  row(.50,.088,.09,.024),row(.54,.088,.086,.022),row(.60,.09,.090,.020),
                  row(.703,.098,.098,.014),row(.797,.101,.099,.007),(.843,.098,.101,.002,.095*s),(.886,.080,.083,0,.088*s),(.917,.076,.077,0,.081*s)]
            if wide:rows=[(y,wid*1.07,depth*1.08,z,x) if y<.8 else (y,wid,depth,z,x) for y,wid,depth,z,x in rows]
            if style=="City shorts":
                w.loft([row(.117,.044,.047),row(.207,.048,.045),row(.329,.064,.071),
                        row(.39,.067,.067,.009),row(.48,.060,.064,.024),row(.53,.065,.067,.027),
                        row(.614,.078,.073,.022),row(.683,.083,.082,.02)],SKIN,j,n=18)
                w.loft([row(.138,.052,.054),row(.27,.066,.067),row(.276,.066,.067)],THREAD,j,n=18)
                for y in (.237,.254):w.loft([row(y,.066,.067),row(y+.009,.067,.068)],PANTS,j,n=18)
                rows=[row(.561,.1,.104,.023),row(.579,.105,.105,.023)]+rows[9:]
            if style=="Joggers":
                rows=[row(.15,.055,.057),row(.211,.058,.056),row(.221,.082,.081),row(.265,.079,.081)]+rows[4:]
            if style=="Track pants":
                rows=[row(.142,.088,.085),row(.169,.092,.087),row(.201,.09,.092)]+rows[3:]
            w.loft(rows,PANTS,j,n=24,power=.9,shade=lambda l,p:.86 if l in (0,1,6) else 1.)
            if style=="Denim":
                w.loft([row(.151,.075,.076),row(.158,.082,.082),row(.196,.081,.083),row(.202,.074,.078)],
                       PANTS,j,n=24,power=.87,shade=1.36)
                w.seam([(x+s*wid,y,z+.004) for y,wid,d,z,x in rows[2:-1]],.0018,"#a69065",j)
                w.seam([(.124*s,.897,.112),(.158*s,.843,.106),(.188*s,.832,.079)],.0024,"#9f875f",j)
                w.ball((.172*s,.834,.092),(.005,.005,.004),BRASS,j,n=8,m=5,finish="Metal")
            elif style=="Cargo trousers":
                w.loft([(.594,.014,.052,.02,.208*s),(.61,.022,.069,.02,.21*s),
                        (.744,.023,.074,.02,.208*s),(.752,.017,.068,.02,.207*s)],PANTS,j,n=16,power=.46,shade=.83)
                w.loft([(.685,.016,.063,.024,.225*s),(.707,.021,.076,.022,.222*s),
                        (.738,.018,.074,.022,.22*s)],PANTS,j,n=16,power=.53,shade=1.14)
                w.ball((.242*s,.706,.021),(.005,.009,.009),BRASS,j,n=9,m=5,finish="Metal")
                w.seam([(.059*s,.473,.101),(.098*s,.486,.119),(.147*s,.475,.114),(.183*s,.452,.083)],
                       .0032,PANTS,j,.65)
            elif style=="Track pants":
                for offset in (-.011,.011):
                    w.seam([(x+s*(wid-.003),y,z+offset+.022) for y,wid,d,z,x in rows[1:-1]],.005,THREAD,j)
            elif style=="Joggers":
                w.loft([row(.136,.055,.058),row(.21,.062,.059),row(.216,.056,.055)],PANTS,j,n=18,shade=.64)
                w.ball((.166*s,.762,.106),(.02,.012,.005),THREAD,j,n=10,m=5,angles=(0,30*s,12*s))
            else:
                w.loft([row(.551,.105,.109,.023),row(.582,.108,.107,.023)],PANTS,j,n=20,shade=.78)
                w.seam([(.217*s,.571,.043),(.22*s,.719,.042),(.201*s,.857,.029)],.006,THREAD,j)
        w.end()


def shoes(w):
    for style in ("High tops","Runners","Court shoes","Boots","Slip-ons"):
        w.begin("Shoes",style)
        boot=style=="Boots"
        runner=style=="Runners"
        top=style in ("High tops","Boots")
        height=.190 if top else .132
        for side,s in SIDES:
            x=.121*s
            def weight(p):
                # Match the trouser cuff and ease the forefoot into toe bends.
                if p[1]>.11 and p[2]<.06:
                    return blend(side+"Foot",side+"Leg",(p[1]-.103)/.112)
                return blend(side+"Foot",side+"ToeBase",(p[2]-.1)/.075)
            def row(y,rx,rz,z):
                return (y,rx,rz,z,x)
            sole="#3b2b24" if boot else SOLE
            w.loft([row(0,.068,.136,.043),row(.006,.077,.148,.046),row(.014,.081,.15,.046),row(.021,.079,.147,.046)],
                   "#2b2530" if not boot else INK,weight,n=26,power=.79)
            w.loft([row(.012,.077,.148,.046),row(.017,.083,.153,.045),
                    row(.039 if not runner else .054,.084,.152,.044),row(.05 if not runner else .059,.081,.147,.046)],
                   sole,weight,n=26,power=.78)
            if runner or boot:
                for z in np.linspace(-.073,.164,7):
                    w.loft([row(.001,.067,.012,z),row(.012,.07,.012,z)],INK,weight,n=10,power=.55)
            w.loft([row(.044,.079,.147,.046),row(.068,.08,.145,.045),row(.082,.079,.136,.039),
                    row(.093,.076,.122,.028),row(.107,.074,.103,.011),row(.12,.071,.085,.002),
                    row(height,.068,.073,-.006)],SHOE,weight,n=26,power=.77)
            if not top:
                w.loft([row(.104,.051,.056,-.005),row(.181,.057,.061,0)],THREAD,weight,n=20)
            w.loft([row(height-.019,.072,.077,-.006),row(height,.072,.076,-.006),
                    row(height+.007,.063,.067,-.007)],INK if boot else sole,weight,n=24,power=.80)
            if style in ("High tops","Court shoes"):
                w.ball((x,.065,.149),(.073,.0265,.048),SOLE,weight,n=18)
                w.ball((x+.073*s,.112 if top else .079,-.008),(.008,.025,.025),SOLE,weight)
                w.ball((x+.081*s,.112 if top else .079,-.008),(.002,.015,.015),SHOE,weight)
            elif runner:
                for outer in (-1,1):
                    w.seam([(x+.072*outer,.064,.102),(x+.081*outer,.077,.062),(x+.074*outer,.123,-.009)],
                           .009,SOLE,weight)
                    w.ball((x+.08*outer,.049,-.054),(.006,.012,.032),SHOE,weight,n=11,m=6,shade=.65)
            elif style=="Slip-ons":
                w.ball((x,.092,.094),(.072,.015,.029),SOLE,weight,angles=(11,0,0))
            if style!="Slip-ons":
                for i in range(5 if top else 3):
                    z=(.13,.11,.086,.076,.071)[i]
                    y=(.102,.115,.129,.15,.17)[i]
                    w.seam([(x-.04,y-.005,z),(x,y+.004,z+.008),(x+.04,y-.005,z)],
                           .0045,"#ecbb69" if boot else SOLE,weight)
                    if boot:
                        for sign in (-1,1):
                            w.ball((x+sign*.043,y-.004,z),.006,BRASS,weight,n=7,m=4,finish="Metal")
            if top:
                w.tube([(x,height-.02,-.076),(x,height+.03,-.081)],[(.016,.005),(.016,.006)],
                       BRASS if boot else SHOE,weight,n=9)
        w.end()


def animate(file):
    # A gentle breathing loop keeps the clothing visible at rest.
    def track(bone,v):
        return dict(bone=bone,space="local",keys=v)
    p=Path(file)
    actor=Rig(p)
    actor.save_clip(p,name="Idle",seconds=3.,tracks=[
        track("Spine1",[[0,0,0,0],[1.5,-1.7,1.,.3],[3,0,0,0]]),
        track("Head",[[0,0,-2,0],[1.,2.,2.,1.5],[1.9,-1.,3.,1],[3,0,-2,0]]),
        track("LeftArm",[[0,0,0,-7],[1.5,2,0,-5],[3,0,0,-7]]),
        track("RightArm",[[0,1,0,7],[1.5,-2,0,5],[3,1,0,7]])])
    for key,name in [("q1-119","Walk")]:
        actor=Biped(Rig(p))
        t,pose,changed=actor.fit(load(key))
        actor.rig.write_pose(p,name,None,t,pose,changed)
    wave=[]
    for i in range(61):
        a=i/60.*TAU
        wave.append([i/30.,0,0,-71+16*math.sin(2*a)])
    Rig(p).save_clip(p,name="Wave",seconds=2.,tracks=[
        track("RightArm",[[0,0,0,-76],[1,0,0,-79],[2,0,0,-76]]),
        track("RightForeArm",wave),track("RightHand",[[i/30.,6,0,9*math.sin(i/60.*TAU*2-.5)] for i in range(61)]),
        track("Spine2",[[0,0,-4,1.5],[1,0,3,-1.],[2,0,-4,1.5]]),
        track("Head",[[0,0,0,1.5],[1,1,-2,4.],[2,0,0,1.5]])])


def build(out):
    w=Wardrobe()
    for part in (skin,hair_and_glasses,tops,bottoms,shoes):
        part(w)
    out.parent.mkdir(parents=True,exist_ok=True)
    w.write(out)
    animate(out)
    print(out.name,len(w.doc["meshes"]),"meshes",out.stat().st_size,"bytes")


if __name__=="__main__":
    build(OUTPUT)
