"""Regression cases for Scout's drifting elbow, per-joint retiming and editor round-trips."""
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from emesh.motion import Rig, correction_curve
from emesh.interactions import Interaction
from emesh.layers import timing_maps

SCOUT=Path(__file__).resolve().parents[1]/"plugins/evani-mesh/assets/scout-motion.glb"


@pytest.fixture
def scout():
    return Rig(SCOUT)


def turn(angle=20):
    return R.from_euler("x",angle,degrees=True).as_quat().tolist()


def key(rig,part="RightForeArm",mode="move",frame=0,scope="clip",**opts):
    owner=rig.index(part)
    node=rig.parents[owner] if mode in ("pin","move") else owner
    return dict(owner=owner,node=node,mode=mode,frame=frame,scope=scope,rotation=turn(),**opts)


def sample(rig,clip):
    i=rig.clip_id(clip)
    return rig.sample(i,np.linspace(0,rig.duration(i),round(rig.duration(i)*30)+1))


def angles(keys,n=60):
    return np.degrees(R.from_quat(correction_curve(keys,np.arange(n+1),n)).magnitude())


def test_default_hold_continues_while_the_wave_plays(scout,tmp_path):
    out=tmp_path/"held.glb"
    k=key(scout)
    scout.save_clip(out,name="Held",source="Wave",keys=[k])
    edited=Rig(out)
    src=sample(scout,"Wave")
    dst=sample(edited,"Held")
    n=k["node"]
    delta=R.from_quat(src[n]["rotation"]).inv()*R.from_quat(dst[n]["rotation"])
    assert np.allclose(np.degrees(delta.magnitude()),20,atol=.0001)
    w0=scout.world(src)
    w1=edited.world(dst)
    elbow=scout.index("RightForeArm")
    assert np.min(np.linalg.norm(w1[elbow][:,:3,3]-w0[elbow][:,:3,3],axis=1))>.005
    wrist=scout.index("RightHand")
    assert np.ptp(w1[wrist][:,:3,3],axis=0).max()>.03
    assert np.allclose(w1[scout.index("LeftArm")],w0[scout.index("LeftArm")])
    assert np.allclose(sample(edited,"Wave")[n]["rotation"],src[n]["rotation"])
    assert edited.clips[-1]["extras"]["evaniEdits"]["keys"]==[k]


def test_two_held_keys_interpolate_without_returning_to_the_base():
    keys=[dict(frame=5,scope="clip",rotation=turn(15)),dict(frame=45,scope="clip",rotation=turn(55))]
    x=angles(keys)
    assert np.allclose(x[:6],15) and np.allclose(x[45:],55)
    assert x[25]==pytest.approx(35)
    assert np.min(np.diff(x))> -1.e-6


def test_from_here_explicit_and_nearby_holds():
    start=angles([dict(frame=18,rotation=turn(),blend=0,scope="from")])
    assert np.allclose(start[:18],0) and np.allclose(start[18:],20)
    nearby=angles([dict(frame=18,rotation=turn(),blend=8,scope="nearby")])
    assert np.allclose(nearby[[10,14,18,22,26]],[0,10,20,10,0])
    x=angles([dict(frame=18,start=12,stop=30,rotation=turn(),scope="range",blend=6)])
    assert np.allclose(x[[6,9,12,18,30,33,36]],[0,10,20,20,20,10,0])
    assert np.allclose(x[12:31],20)
    with pytest.raises(ValueError,match="include"):
        angles([dict(frame=18,start=20,stop=30,rotation=turn(),scope="range",blend=2)])


@pytest.mark.parametrize("part,tip,clip",[("RightForeArm","RightHand","Wave"),("RightLeg","RightFoot","Walk")])
def test_dynamic_swivel_preserves_path_and_orientation(scout,tmp_path,part,tip,clip):
    target=tmp_path/"pinned.glb"
    k=key(scout,part,"pin",tip=scout.index(tip))
    scout.save_clip(target,name="Pinned",source=clip,keys=[k])
    edited=Rig(target)
    a=scout.world(sample(scout,clip))
    b=edited.world(sample(edited,"Pinned"))
    assert np.allclose(a[k["tip"]],b[k["tip"]],atol=2e-6)
    assert np.max(np.linalg.norm(a[k["owner"]][:,:3,3]-b[k["owner"]][:,:3,3],axis=1))>.001
    for joint in (k["owner"],k["tip"]):
        def lengths(world):
            return np.linalg.norm(world[joint][:,:3,3]-world[scout.parents[joint]][:,:3,3],axis=1)
        assert np.allclose(lengths(a),lengths(b),atol=1.e-6)


def test_one_joint_can_be_retimed_without_touching_siblings_or_original(scout,tmp_path):
    out=tmp_path/"retimed.glb"
    j=scout.index("RightForeArm")
    row={"node":j,"shift":2,"points":[[18,12],[39,39]]}
    scout.save_clip(out,name="Later",source="Wave",timing=[row])
    restored=Rig(out)
    before=sample(scout,"Wave")
    after=sample(restored,"Later")
    original=sample(restored,"Wave")
    for node in scout.order:
        for path in ("translation","rotation","scale"):
            assert np.allclose(before[node][path],original[node][path])
            if node!=j:
                assert np.allclose(after[node][path],before[node][path])
            elif path!="rotation":
                # This row includes baked translation and scale samples too.
                assert np.allclose(after[node][path][20],before[node][path][12],atol=1.e-7)
    q0=R.from_quat(before[j]["rotation"])
    q1=R.from_quat(after[j]["rotation"])
    assert (q0[12].inv()*q1[20]).magnitude()<1.e-6
    assert (q0[20].inv()*q1[20]).magnitude()>.05
    assert restored.clips[-1]["extras"]["evaniEdits"]["timing"]==[row]


def test_shift_fills_ends_and_preserves_a_monotone_time_map(scout):
    j=scout.index("Head")
    for shift in (-5,5):
        row={"node":j,"shift":shift,"points":[[16,6],[24,32]]}
        t=timing_maps(scout,[row],61)[j]
        assert np.min(np.diff(t))>=0
        assert t[16+shift]==6 and t[24+shift]==32
        assert np.allclose(t[-6:],61) if shift<0 else np.allclose(t[:6],0)


@pytest.mark.parametrize("points", [[[0,1]],[[70,4]],[[14,5],[14,9]],[[14,11],[18,10]],[[30,-1]]])
def test_invalid_time_maps_are_rejected(scout,points):
    with pytest.raises(ValueError,match="Timing points"):
        timing_maps(scout,[dict(node=scout.index("Head"),points=points)],61)


def test_root_position_and_two_link_keys_have_distinct_owners(scout,tmp_path):
    hip=key(scout,"Hips","translate",translation=[.02,-.04,.01])
    arm=key(scout,"RightHand",upper=turn(-10))
    out=tmp_path/"reach.glb"
    scout.save_clip(out,name="Reach",source="Wave",keys=[hip,arm])
    fresh=Rig(out)
    before=sample(scout,"Wave")
    after=sample(fresh,"Reach")
    assert np.allclose(after[hip["node"]]["translation"]-before[hip["node"]]["translation"],hip["translation"])
    for node,deg in [(arm["node"],20),(scout.parents[arm["node"]],10)]:
        rel=R.from_quat(before[node]["rotation"]).inv()*R.from_quat(after[node]["rotation"])
        assert np.allclose(np.degrees(rel.magnitude()),deg,atol=.0001)
    with pytest.raises(ValueError,match="root joint"):
        scout.save_clip(out,name="Invalid",keys=[key(scout,"RightHand","translate",translation=[.1,.1,.1])])


def test_retiming_does_not_change_interaction_duration_or_prop_motion(scout,tmp_path):
    head=scout.index("Head")
    opts={"kind":"door","name":"Edited door","side":"right"}
    regular=Interaction(SCOUT,opts)
    opts.update(keys=[key(scout,mode="pin",tip=scout.index("RightHand"))],timing=[dict(node=head,shift=-3,points=[])])
    edit=Interaction(SCOUT,opts)
    out=tmp_path/"door.glb"
    edit.write(out)
    clip=Rig(out).clips[-1]
    assert clip["extras"]["evaniInteraction"]==regular.scene
    assert clip["extras"]["evaniEdits"]["base"]==regular.preview()["tracks"]
    assert np.allclose(regular.rig.world(regular.pose)[scout.index("RightHand")],
                       edit.rig.world(edit.pose)[scout.index("RightHand")],atol=1.e-6)


def test_api_accepts_joint_controls_and_guards_revisions(client,scout):
    base="/api/models/scout"
    data=dict(name="Elbow",revision=0,source="Wave",keys=[key(scout,mode="pin",tip=scout.index("RightHand"))])
    good=client.post(base+"/motion",json=data)
    assert good.status_code==200,good.text
    assert good.json()["revision"]==1
    assert client.post(base+"/motion",json=data).status_code==409
    data.update(name="Invalid",revision=1)
    data["keys"][0]["tip"]=scout.index("LeftHand")
    assert client.post(base+"/motion",json=data).status_code==422
    assert client.get(base).json()["revision"]==1
