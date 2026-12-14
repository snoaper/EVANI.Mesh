"""Round-trip animation, skin analysis, authored prompts and contact constraints."""
from pathlib import Path
import math

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from emesh.analysis import analyze, repair_weights, correct_floor
from emesh.codegen.glbread import Glb
from emesh.colour_match import _read_glb, _write_glb
from emesh.export import glb_info
from emesh.interactions import Interaction, solve_two
from emesh.motion import Rig, correction_curve, interpolate
from emesh.scene_export import scene_file
from emesh.versions import optimize


@pytest.fixture
def figure(tmp_path):
    """Add a small named skin and a deliberately misbound heel to the procedural mannequin."""
    src=Path(__file__).parent / "data/mannequin.glb"
    doc,original=_read_glb(src)
    raw=bytearray(original)
    positions=Glb(src).accessor(1)
    bones=[('Hips',None,[0,.98,0]),('Spine2','Hips',[0,1.35,0]),('Head','Spine2',[0,1.55,0])]
    for label,sign in [('Left',1),('Right',-1)]:
        bones += [(label+'Arm','Spine2',[sign*.2,1.40,0]),
                  (label+'ForeArm',label+'Arm',[sign*.33,1.15,.02]),
                  (label+'Hand',label+'ForeArm',[sign*.45,.92,.05]),
                  (label+'UpLeg','Hips',[sign*.1,.95,0]),
                  (label+'Leg',label+'UpLeg',[sign*.11,.52,.01]),
                  (label+'Foot',label+'Leg',[sign*.12,.10,0])]
    names=[b[0] for b in bones]
    centers=np.asarray([b[2] for b in bones])
    for i,(name,parent,p) in enumerate(bones):
        node={"name":name}
        local=centers[i].copy()
        if parent:
            parent_id=names.index(parent)
            doc['nodes'][parent_id+2].setdefault('children',[]).append(i+2)
            local-=centers[parent_id]
        node["translation"]=local.tolist()
        doc['nodes'].append(node)
    def put(a,kind,component):
        raw.extend(bytes((-len(raw))%4))
        v={"buffer":0, "byteOffset":len(raw), "byteLength":a.nbytes}
        raw.extend(a.tobytes())
        doc['bufferViews'].append(v)
        doc['accessors'].append(dict(type=kind,componentType=component,count=len(a),bufferView=len(doc['bufferViews'])-1))
        return len(doc['accessors'])-1
    bind=np.tile(np.eye(4,dtype=np.float32),(len(bones),1,1))
    bind[:,3,:3]=-centers
    doc["skins"]=[{"inverseBindMatrices":put(bind,"MAT4",5126),"joints":list(range(2,len(bones)+2))}]
    doc['nodes'][1]["skin"]=0
    doc['nodes'][0].pop('children')
    doc['scenes'][0]['nodes']=[1,2]
    attrs=doc["meshes"][0]["primitives"][0]["attributes"]
    ids=np.zeros((len(positions),4),np.uint8)
    ids[:,0]=np.linalg.norm(positions[:,None,:]-centers[None,:,:],axis=2).argmin(axis=1)
    weights=np.zeros_like(ids,dtype=np.float32)
    weights[:,0]=1.
    right=(positions[:,1]<.002)&(positions[:,0]<0)
    ids[right,1]=names.index('LeftFoot')
    weights[right,0:2]=.5
    attrs["JOINTS_0"]=put(ids,"VEC4",5121)
    attrs["WEIGHTS_0"]=put(weights,"VEC4",5126)
    doc['buffers'][0]['byteLength']=len(raw)
    target=tmp_path/"figure.glb"
    _write_glb(target,doc,bytes(raw))
    return target


def test_slerp_treats_sign_flips_as_identical():
    keys=[0,1]
    result=interpolate(keys,[[0,0,0,1],[0,0,0,-1]],[0,.3,.8,1])
    assert np.allclose(result, [0,0,0,1])


def test_blend_returns_to_original_outside_the_window():
    q=Rotation.from_euler("x",50,degrees=True).as_quat()
    out=correction_curve([dict(frame=20,blend=8,rotation=q)],np.arange(41),40)
    assert np.allclose(out[20],q)
    assert np.allclose(out[[0,12,28,40]], [0,0,0,1])
    assert np.allclose(Rotation.from_quat(out[16]).magnitude(),math.radians(25))
    all_frames=correction_curve([dict(frame=20,blend=0,rotation=q)],np.arange(41),40)
    assert np.allclose(all_frames,q)


def test_user_edit_survives_reload_without_moving_other_clips(figure,tmp_path):
    rig=Rig(figure)
    animated=tmp_path/"authored.glb"
    edited=tmp_path/"edited.glb"
    rig.save_clip(animated,name="Greeting",source="Rest",seconds=2,
                  tracks=[dict(bone="RightArm",keys=[[0,0,0,0],[1,0,0,-60],[2,0,0,0]])])
    base=Rig(animated)
    elbow=base.index("RightForeArm")
    q=Rotation.from_euler("z",20,degrees=True).as_quat().tolist()
    base.save_clip(edited,name="New greeting",source="Greeting",keys=[dict(node=elbow,frame=30,blend=8,rotation=q)])
    result=Rig(edited)
    assert glb_info(edited)["animations"]==["Greeting","New greeting"]
    assert result.pose_at("Greeting",1)==base.pose_at("Greeting",1)
    assert result.pose_at("New greeting",1)["RightHand"]!=base.pose_at("Greeting",1)["RightHand"]
    assert result.pose_at("New greeting",.5)==base.pose_at("Greeting",.5)
    assert result.pose_at("New greeting",1)["LeftHand"]==base.pose_at("Greeting",1)["LeftHand"]
    with pytest.raises(ValueError,match="already"):
        result.save_clip(edited,name="Greeting",source="Rest",keys=[])


def test_opposite_heel_is_detected_and_isolated(figure,tmp_path):
    out=tmp_path/"repaired.glb"
    before=analyze(figure)
    original=figure.read_bytes()
    assert before['can_repair'] and before['skin']['opposite_leg_vertices']>0
    result=repair_weights(figure,out)
    assert result['opposite_leg_vertices_corrected']==before['skin']['opposite_leg_vertices']
    after=analyze(out)
    assert after['skin']['opposite_leg_vertices']==0 and not after['skin']['unnormalized']
    assert after['mesh']==before['mesh'] and original==figure.read_bytes()


def test_floor_correction_only_lifts_buried_frames(figure,tmp_path):
    a=tmp_path/"floor.glb"
    b=tmp_path/"up.glb"
    Rig(figure).save_clip(a,name="dip",seconds=1,travel=[[0,0,0,0],[.5,0,-.04,0],[1,0,.06,0]])
    before=Rig(a)
    report=correct_floor(a,b)
    after=Rig(b)
    assert report['frames_lifted']['dip']>0
    assert after.pose_at("dip",1)==before.pose_at("dip",1)
    assert after.pose_at("dip",.5)["Hips"][1] > before.pose_at("dip",.5)["Hips"][1]
    assert analyze(b)['clips'][0]['floor_penetration_percent'] < .005


def test_two_bone_reach_respects_length_and_projects_unreachable_targets():
    for target in [np.array([.2,.1,.4]),np.array([0,5,0])]:
        a=np.zeros(3)
        elbow,hand=solve_two(a,target,.31,.32,np.array([0,1,0]))
        assert np.isclose(np.linalg.norm(elbow),.31)
        assert np.isclose(np.linalg.norm(elbow-hand),.32)
        assert np.linalg.norm(hand) <= .63
        if np.linalg.norm(target)<.63:
            assert np.allclose(hand,target)


@pytest.mark.parametrize('kind,side,direction', [
    ('stairs','left','pull'), ('stairs','right','pull'),
    ('door','left','push'), ('door','right','pull'),
    ('car_door','right','pull'), ('car_door','left','pull')])
def test_interaction_roundtrip_and_frame_contacts(figure,tmp_path,kind,side,direction):
    base=tmp_path/"base.glb"
    repair_weights(figure,base)
    solver=Interaction(base,dict(kind=kind,side=side,direction=direction,name="Action"))
    clip=tmp_path/'motion.glb'
    scene=tmp_path/'scene.glb'
    report=solver.write(clip)
    assert report["interaction"]["max_foot_target_error_percent"]<.01
    assert report["interaction"]["max_grip_target_error_percent"]<.01
    assert scene_file(clip,scene,0)
    assert glb_info(scene)["meshes"] > glb_info(clip)["meshes"]
    assert glb_info(scene)["animations"]==["Action"]
    rig=Rig(clip)
    world=rig.world(rig.sample(0,solver.times))
    for j in rig.joints:
        assert np.all(np.isfinite(world[j]))
    if kind=='stairs':
        assert solver.report["gait"]=="alternate"
        for foot in ('LeftFoot','RightFoot'):
            poses=world[rig.index(foot)][:,:3,3]
            assert poses[-1,1]-poses[0,1] == pytest.approx(solver.steps*solver.rise,abs=1e-5)
            assert poses[-1,2]-poses[0,2] == pytest.approx(solver.steps*solver.scene['depth'],abs=1e-5)
            assert np.sum(np.linalg.norm(np.diff(poses,axis=0),axis=1)<1e-5)>10
    else:
        grip='LeftHand' if side=='left' else 'RightHand'
        times=solver.times/solver.duration
        joint=world[rig.index(grip)]
        contact=(times>=.265)&(times<=.775)
        theta=np.asarray(solver.scene['angles'])[contact]
        anchors=Rotation.from_euler('y',theta[:,None]).apply(solver.scene['handle'])+np.array(solver.scene['pivot'])
        wrist_space=np.einsum("nij,nj->ni",np.linalg.inv(joint[contact]),np.column_stack([anchors,np.ones(len(anchors))]))
        assert np.ptp(wrist_space,axis=0).max()<2e-5
        assert np.linalg.norm(anchors[0]-anchors[-1])>.35
        assert any(c['target']['node']>=len(rig.nodes) for c in Rig(scene).clips[0]['channels'])


def test_unreasonable_foot_and_handle_targets_have_clear_errors(figure):
    with pytest.raises(ValueError,match="Tread depth"):
        Interaction(figure,dict(kind="stairs",name="A",depth=.08))
    with pytest.raises(ValueError,match="beyond"):
        Interaction(figure,dict(kind="door",name="A",reach=.55))


def test_api_keeps_original_and_rejects_stale_saves(client,figure):
    model=client.post("/api/import",files={"file":("a.glb",figure.read_bytes())}).json()
    path="/api/models/"+model["id"]
    skeleton=client.get(path+"/skeleton").json()
    assert len(skeleton["joints"])==15
    req=client.post("/api/requests",json={"kind":"motion","prompt":"wave","model_id":model["id"],"source":"Rest"}).json()
    key=req['request_id']
    action={"request_id":key,"name":"Wave","seconds":2,"tracks":[{"bone":"RightArm","keys":[[0,0,0,0],[1,0,0,60],[2,0,0,0]]}]}
    r=client.post(path+"/motion",json=action)
    assert r.status_code==200,r.text
    m=r.json()
    assert m["revision"]==1 and m["active_glb"]=="edited"
    assert client.get(m['urls']['glb']).content==figure.read_bytes()
    assert client.get("/api/requests/"+key).json()["state"]=="done"
    assert client.post(path+"/motion",json=action).status_code==409
    assert client.post(path+"/repair",json={"revision":0}).status_code==409
    info=client.get(path+"/analysis").json()
    assert len(info["clips"])==1
    new=client.post(path+"/repair",json={"revision":1})
    assert new.status_code==200, new.text
    assert new.json()["revision"]==2
    params={"name":"Climb","kind":"stairs","preview":True}
    response=client.post(path+"/interaction",json=params)
    assert response.status_code==200, response.text
    assert client.get(path).json()['revision']==2
    params['preview']=False
    saved=client.post(path+"/interaction",json=params).json()
    assert saved["revision"]==3 and "scene_1" in saved["files"]


def test_prompt_can_be_cancelled_without_triggering_any_job(client):
    q=client.post("/api/requests",json={"kind":"image","prompt":"Plain mug"}).json()
    assert q["state"]=="pending"
    url="/api/requests/"+q["request_id"]
    assert client.get(url).json()['prompt']=="Plain mug"
    assert client.post(url+"/cancel").json()['state']=="cancelled"
    assert client.get("/api/requests").json()['pending']==[]
    assert [m['id'] for m in client.get('/api/models').json()]==['scout']


def test_optimized_glb_preserves_skeleton_and_animation(figure,tmp_path):
    src=tmp_path/"base.glb"
    out=tmp_path/"web.glb"
    Rig(figure).save_clip(src,name="Tilt",seconds=1,tracks=[dict(bone="Head",keys=[[0,0,0,0],[1,15,0,0]])])
    optimize(src,out,128,75)
    assert glb_info(src)["animations"]==glb_info(out)["animations"]
    assert glb_info(src)["triangles"]==glb_info(out)["triangles"]
    assert out.stat().st_size<src.stat().st_size


def test_bundled_scout_can_be_edited_without_blender(client):
    model=client.get("/api/models/scout").json()
    assert model["active_glb"]=="rigged"
    r=client.get("/api/models/scout/skeleton").json()
    assert len(r["joints"])==22
    assert {c["name"] for c in r["clips"]}=={"Idle","Wave","Walk","Jump","Double greeting"}
    estimates=client.get("/api/models/scout/sizes").json()
    assert estimates["web"]>0 and estimates["mobile"]>0
    assert estimates["decimation"] is False


def test_browser_request_creates_interaction_only_once(client,figure):
    model=client.post("/api/import",files={"file":("a.glb",figure.read_bytes())}).json()
    mid=model["id"]
    ticket=client.post("/api/requests",json={"kind":"motion","prompt":"Climb","model_id":mid}).json()
    data={"kind":"stairs","name":"Up","request_id":ticket["request_id"]}
    url=f"/api/models/{mid}/interaction"
    result=client.post(url,json=data)
    assert result.status_code==200,result.text
    assert result.json()["result"]["scenes"]=={"Up":"scene_0"}
    assert client.post(url,json=data).status_code==409
    assert client.get("/api/requests/"+ticket["request_id"]).json()["state"]=="done"


def test_skeleton_exposes_rotation_even_when_joint_origin_does_not_move(client,figure):
    mid=client.post("/api/import",files={"file":("a.glb",figure.read_bytes())}).json()["id"]
    path="/api/models/"+mid
    data={"name":"Nod","seconds":1,"tracks":[{"bone":"Head","keys":[[0,0,0,0],[.5,20,0,0],[1,0,0,0]]}]}
    assert client.post(path+"/motion",json=data).status_code==200
    a=client.get(path+"/skeleton?clip=Nod&seconds=0").json()
    b=client.get(path+"/skeleton?clip=Nod&seconds=0.5").json()
    assert a["pose"]["Head"]==b["pose"]["Head"]
    rot=Rotation.from_quat(b["local_rotations_xyzw"]["Head"])
    assert np.degrees(rot.magnitude())==pytest.approx(20,abs=.001)


def test_summary_includes_motion_findings(figure,tmp_path):
    out=tmp_path/"walk.glb"
    Rig(figure).save_clip(out,name="Step",seconds=1,travel=[[0,0,0,0],[1,0,-.05,0]],
                         tracks=[dict(bone="RightLeg",keys=[[0,0,0,0],[1,102,0,0]])])
    report=analyze(out)
    assert report["clips"][0]["stretched_edges"]>0
    assert any("Step" in row and "below" in row for row in report["issues"])
    assert any("Step" in row and "edges" in row for row in report["issues"])
