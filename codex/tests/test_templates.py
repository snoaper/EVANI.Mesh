"""Biped templates are portable motions. No private collection or renderer is required."""
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from emesh import config, templates, anim_library
from emesh.biped import Biped, NAMES
from emesh.colour_match import _read_glb, _write_glb
from emesh.motion import Rig

SCOUT=config.PLUGIN/"assets/scout-motion.glb"


def test_public_pack_contains_only_bundled_sources(home):
    records=templates.search()
    assert records["total"]==211
    assert set(records["sources"])=={"Quaternius","Evani"}
    items=records["items"]
    assert sum(c["source"]=="Quaternius" for c in items)==202
    assert len({c["key"] for c in items})==len(items)
    assert templates.search(query="DANce",source="Quaternius")["items"][0]["name"]=="Dance"
    assert templates.search(category="interactions")["matches"]==3
    assert templates.search(limit=10,offset=4)["items"]==items[4:14]
    with np.load(templates.PACK/"bipeds.npz",allow_pickle=False) as pack:
        for record in templates.bundled().values():
            k=record["key"]
            q=pack[k+"_rotations"]
            assert q.shape[1:]==(len(NAMES),4)
            assert np.allclose(np.linalg.norm(q/32767,axis=-1),1.,atol=.00005)
            assert pack[k+"_root"].shape==(len(q),3)
            assert pack[k+"_rest"].shape==(len(NAMES),3)


def test_user_library_is_local_and_no_account_data_leaks(home):
    owner=home/"original"
    p=owner/"library/animations/meshy"
    p.mkdir(parents=True)
    clip=p/"example.glb"
    shutil.copyfile(SCOUT,clip)
    original=hashlib.sha256(clip.read_bytes()).digest()
    bad=dict(key="outside",action_id=10,name="Invalid",file="../../../../external.glb",status="done")
    good=dict(key="example",action_id=7,name="Owner idle",file=clip.name,status="done",category="DailyActions")
    config.save_json(p/"manifest.json",dict(clips=[good,bad],task_id="do-not-include"))
    config.configure(existing=str(owner))
    records=templates.search(source="Local library")
    assert records["matches"]==1 and records["items"][0]["key"]=="local-7"
    assert "do-not-include" not in json.dumps(records)
    assert str(p) not in json.dumps(records)
    assert templates.load("local-7")["root"].shape[1]==3
    assert hashlib.sha256(clip.read_bytes()).digest()==original
    assert not anim_library.find_clip(config.load(),10)


@pytest.mark.parametrize("source",["q1-036","q1-108","evani-3","friendly-wave","scene-stairs","scene-door","scene-car_door"])
def test_preview_matches_applied_template(home,tmp_path,source):
    out=tmp_path/"fitted.glb"
    opts=dict(key=source,mirror=True,speed=1.25)
    preview=templates.fit(SCOUT,opts)
    result=templates.fit(SCOUT,opts,out)
    assert result["template"]==source
    dst=Rig(out)
    assert [a["name"] for a in dst.clips[:-1]]==[a["name"] for a in Rig(SCOUT).clips]
    assert preview["frames"]==result["frames"]
    assert preview["seconds"]==pytest.approx(dst.duration(result["index"]),abs=1.e-5)
    pose=dst.sample(result["index"],np.linspace(0,preview["seconds"],preview["frames"]+1))
    for tr in preview["tracks"]:
        data=pose[tr["node"]][tr["path"]]
        expected=np.asarray(tr["values"]).reshape(data.shape)
        if tr["path"]=="rotation":
            err=(Rotation.from_quat(expected).inv()*Rotation.from_quat(data)).magnitude()
            assert np.max(err)<.0001
        else:assert np.allclose(data,expected,atol=.00001)


def test_independent_rigs_and_mixamo_names(home,tmp_path):
    doc,original=_read_glb(SCOUT)
    for i in doc["skins"][0]["joints"]:
        node=doc["nodes"][i]
        node["name"]="mixamorig:"+node["name"]
        if "translation" in node and node["name"].endswith(("ForeArm","Hand")):
            node["translation"]=(np.array(node["translation"])*1.3).tolist()
    other=tmp_path/"long-arm.glb"
    _write_glb(other,doc,original)
    actor=Biped(Rig(other))
    assert len(actor.bones)==22
    opts=dict(key="q1-036",mirror=True,in_place=True)
    out=tmp_path/"dancer.glb"
    info=templates.fit(other,opts,out)
    rig=Rig(out)
    poses=rig.sample(info["index"],np.linspace(0,info["seconds"],60))
    for j in rig.joints:
        if j==actor.bones["Hips"]:
            assert np.ptp(poses[j]["translation"][:,[0,2]],axis=0).max()<1.e-5
        else:
            assert np.allclose(rig.rest[j]["translation"],poses[j]["translation"])
        assert np.allclose(rig.rest[j]["scale"],poses[j]["scale"])


def test_a_saved_clip_becomes_a_private_reusable_template(client,home):
    entry=client.post("/api/models/scout/save_template",json={"source":"Wave","name":"Small hello","revision":0})
    assert entry.status_code==200,entry.text
    key=entry.json()["key"]
    result=client.get("/api/templates?source=My+templates").json()
    assert result["matches"]==1 and result["items"][0]["key"]==key
    with np.load(home/"templates"/(key+".npz"),allow_pickle=False) as data:
        assert set(data.files)==set(templates.FIELDS)
    r=client.post("/api/import",files={"file":("second.glb",SCOUT.read_bytes())})
    mid=r.json()["id"]
    source=f"/api/models/{mid}"
    assert client.post(source+"/template",json={"preview":True,"key":key}).status_code==200
    assert client.get(source).json()["revision"]==0
    applied=client.post(source+"/template",json={"key":key,"revision":0})
    assert applied.status_code==200,applied.text
    assert applied.json()["result"]["latest_edit"]["details"]["name"]=="Small hello"
    for seconds in (0.,.5,1.9):
        before=client.get("/api/models/scout/skeleton",params={"clip":"Wave","seconds":seconds}).json()
        after=client.get(source+"/skeleton",params={"clip":"Small hello","seconds":seconds}).json()
        for bone in before["pose"]:
            assert np.allclose(before["pose"][bone],after["pose"][bone],atol=.00005)
    assert client.post(source+"/template",json={"key":key,"revision":0}).status_code==409
    assert client.post(source+"/template",json={"key":"../clip","revision":1}).status_code==422
    assert client.get(source).json()["revision"]==1


def test_rejects_non_bipeds_and_missing_sources(client):
    folder=Path(__file__).parent/"data"
    model=client.post("/api/import",files={"file":("statue.glb",(folder/"mannequin.glb").read_bytes())}).json()
    r=client.post("/api/models/"+model["id"]+"/template",json={"key":"q1-036"})
    assert r.status_code==422 and "skeleton" in r.text
    bad=client.post("/api/models/scout/template",json={"key":"mine-0123456789abcdef"})
    assert bad.status_code==422
    assert client.post("/api/models/scout/template",json={"key":"scene-door","speed":0}).status_code==422
