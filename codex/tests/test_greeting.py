"""Bend-specific regression tests. All fixtures are local and redistributable."""
from types import SimpleNamespace
import hashlib

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from emesh import config, elbows, shoulder, templates
from emesh.analysis import correct_floor
from emesh.biped import Biped
from emesh.colour_match import _read_glb, _write_glb
from emesh.greeting import add_starter
from emesh.layers import apply_offsets
from emesh.motion import Rig

SCOUT = config.PLUGIN/"assets/scout-motion.glb"


@pytest.mark.parametrize("mirror", [False, True])
def test_wave_is_looped_editable_and_clear_of_the_face(tmp_path, home, mirror):
    saved = tmp_path/"wave.glb"
    original = hashlib.sha256(SCOUT.read_bytes()).digest()
    report = templates.fit(SCOUT, dict(key="friendly-wave", mirror=mirror), saved)
    rig = Rig(saved)
    actor = Biped(rig)
    index = report["index"]
    curve = rig.clips[index]["extras"]["evaniEdits"]
    side = "Left" if mirror else "Right"
    shoulder, elbow, wrist = [actor.bones[side+k] for k in ("Arm", "ForeArm", "Hand")]
    assert len([k for k in curve["keys"] if k["owner"] == elbow and k["mode"] == "move"]) == 1
    assert curve["frames"] == 60 and curve["source"] is None
    t = np.linspace(0, 2, 61)
    pose = rig.sample(index, t)
    world = rig.world(pose)
    assert np.all(world[elbow][:,1,3] < world[shoulder][:,1,3])
    assert np.all(world[wrist][:,1,3] > world[elbow][:,1,3])
    # Scout's oversized helmet extends to about 0.24 model units on each side.
    assert np.min(np.abs(world[wrist][:,0,3])) > .25
    assert np.ptp(world[wrist][:,0,3]) > .01
    edit = rig.sample(None, t)
    apply_offsets(rig, edit, curve["keys"], 60)
    rebuilt = rig.world(edit)
    for j in rig.joints:
        assert np.allclose(world[j][0], world[j][-1], atol=1.e-5)
        assert np.allclose(world[j], rebuilt[j], atol=1.e-5)
    assert hashlib.sha256(SCOUT.read_bytes()).digest() == original


def test_new_rig_receives_editable_wave(tmp_path):
    doc, raw = _read_glb(SCOUT)
    doc.pop("animations")
    out = tmp_path/"body.glb"
    _write_glb(out, doc, raw)
    add_starter(out)
    rig = Rig(out)
    assert len(rig.clips) == 1 and rig.clips[0]["name"] == "Wave"
    assert rig.clips[0]["extras"]["evaniEdits"]["frames"] == 60


def tube():
    # A continuous cylindrical skin with an intentionally abrupt elbow blend.
    p = []
    faces = []
    ring = 32
    for row, u in enumerate(np.linspace(-.48,.48,51)):
        for i in range(ring):
            a = 2*np.pi*i/ring
            p.append([u, .16*np.cos(a), .16*np.sin(a)])
            if row:
                b = row*ring+i
                c = row*ring+(i+1)%ring
                faces.extend([[b-ring,b,c], [c,c-ring,b-ring]])
    p, f = np.array(p), np.array(faces)
    w = np.zeros((len(p),4))
    j = np.zeros_like(w,dtype=int)
    j[:,1] = 1
    w[:,1] = shoulder.fade(p[:,0], -.18,.18)
    w[:,0] = 1.-w[:,1]
    return elbows.Section("Right",0,1,np.zeros(3),np.array([1.,0.,0.]),1.,
                          np.arange(len(p)),p,f,j,w)


def test_compression_without_stretch_is_detected_and_improved():
    part = tube()
    m = np.tile(np.eye(4),(21,2,1,1))
    assert part.inspect(m,20) is None
    m[:,1,:3,:3] = Rotation.from_euler("z",np.linspace(0,105,21)[:,None],degrees=True).as_matrix()
    report, fix = part.inspect(m,20)
    assert report["affected"] > 10 and report["frame"] >= 16
    assert fix is not None and report["estimated_after"] < .4*report["affected"]
    j, w = fix
    assert np.allclose(w.sum(1),1) and w.min() >= 0 and np.all(j[w==0] == 0)
    assert max(part.test(frame,j,w)[0] for frame in m) == 0


def test_shirt_test_requires_a_gap_and_cross_weight():
    obj = Rig(SCOUT)
    rest = {k:v.copy() for k,v in obj.rest_world.items()}
    for name, pos in [("Hips",[0,.50,0]),("RightArm",[-.11,.78,0]),
                      ("RightForeArm",[-.14,.64,0]),("RightHand",[-.17,.50,.02])]:
        rest[obj.index(name)][0,:3,3] = pos
    rig = SimpleNamespace(joints=obj.joints,names=obj.names,doc=obj.doc,rest_world=rest)
    # Rows of a chest with a detached arm and accidental upper-arm weights.
    rows = np.linspace(.50,.76,90)
    p = np.array([[x,y,0.] for y in rows for x in np.r_[np.linspace(-.086,-.015,36),
                                                        np.linspace(-.169,-.116,22)]])
    p[:2,1] = [0.,1.]
    j = np.zeros((len(p),4),int)
    j[:,0] = obj.joints.index(obj.index("Spine2"))
    j[:,1] = obj.joints.index(obj.index("RightArm"))
    weights = np.zeros_like(j,dtype=float)
    arm = p[:,0] < -.11
    weights[:,1] = arm.astype(float)
    weights[:,0] = 1.-weights[:,1]
    assert not shoulder.regions(rig,p,j,weights)
    weights[~arm,:2] = [.66,.34]
    sides = shoulder.regions(rig,p,j,weights)
    assert len(sides) == 1 and sides[0]["side"] == "Right"
    flat = p.copy()
    flat[arm,0] += .029
    assert not shoulder.regions(rig,flat,j,weights)


def test_selected_floor_repair_keeps_other_clips(tmp_path):
    one, out = tmp_path/"many.glb", tmp_path/"one.glb"
    rig = Rig(SCOUT)
    rig.save_clip(one,name="Dip",seconds=1,travel=[[0,0,0,0],[.5,0,-.03,0],[1,0,0,0]])
    doc, raw = _read_glb(one)
    doc["animations"].extend([{**doc["animations"][0],"name":f"Extra {i}"} for i in range(20)])
    _write_glb(one,doc,raw)
    with pytest.raises(ValueError,match="one clip"):
        correct_floor(one,out)
    result = correct_floor(one,out,"Dip")
    assert set(result["frames_lifted"]) == {"Dip"}
    after = Rig(out)
    for i, clip in enumerate(doc["animations"]):
        if clip["name"] != "Dip":
            assert after.clips[i] == clip
