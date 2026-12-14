"""End-to-end part selection, wardrobe transfer, bind updates and release assets."""
from pathlib import Path
import io
import json
import hashlib
import zipfile

import numpy as np
import pytest

from emesh import config,export
from emesh.colour_match import _read_glb,_write_glb
from emesh.motion import Rig
from emesh.pivots import relocate
from emesh.mix import Kit,Mix,Piece,Assignment,open_source,STARTER,REAL,build_files
from emesh.mixparts import attach
from emesh.analysis import analyze

SCOUT=config.PLUGIN/"assets/scout-motion.glb"
STATIC=Path(__file__).parent/"data/mannequin.glb"


@pytest.mark.parametrize("source,count",[(STARTER,3750),(REAL,125)])
def test_unique_structural_outfits_and_color_locks(source,count):
    k=Kit(*open_source(source))
    assert k.geometries==count
    locks=[name for name in k.options if name not in ("Tops","Bottoms","Shoes")]
    body=Mix(count=125,seed=663,locks=locks)
    outfits=k.plan(body)
    assert len({tuple(p["parts"].values()) for p in outfits})==125
    assert outfits==k.plan(body)
    body.seed=10
    assert k.plan(body)!=outfits
    body.locks=locks+["Shoes"]
    with pytest.raises(ValueError,match="Only 25"):k.plan(body)
    body.vary_colors=True
    looks=k.plan(body)
    assert len({k.identity(p["parts"],p["colors"]) for p in looks})==125
    assert len({(p["parts"]["Shoes"],p["colors"]["Shoes"]) for p in looks})==1


@pytest.mark.parametrize("source", [REAL,STARTER])
def test_kit_roundtrip_and_pruning(source,tmp_path):
    k=Kit(*open_source(source))
    look=k.plan(Mix(colors={"Top":"#244fa6"},parts={"Tops":"Hoodie"}))[0]
    single=tmp_path/"single.glb"
    kit=tmp_path/"editable.glb"
    single.write_bytes(k.compile(look))
    kit.write_bytes(k.compile(look,True))
    for f in (kit,single):
        info=export.glb_info(f)
        assert info["joints"]==22 and info["skins"]==1 and info["animations"]==["Idle","Walk","Wave"]
    assert kit.stat().st_size>single.stat().st_size
    base=Kit(*open_source(kit))
    assert base.options==k.options and base.defaults["Tops"]=="Hoodie"
    assert base.initial["Top"]=="#244fa6"
    other=base.plan(Mix(colors={"Top":"#ffffff"},parts={"Tops":k.options["Tops"][0]}))[0]
    moved=tmp_path/"swapped.glb"
    moved.write_bytes(base.compile(other))
    r1,r2=Rig(single),Rig(moved)
    assert r1.pose_at("Walk",.4)==r2.pose_at("Walk",.4)
    assert any("Hoodie" in m["name"] for m in r1.doc["meshes"])
    assert not any("Hoodie" in m["name"] for m in r2.doc["meshes"])
    for r in (r1,r2):
        for m in r.doc["meshes"]:
            for p in m["primitives"]:
                weights=r.glb.accessor(p["attributes"]["WEIGHTS_0"])
                assert np.allclose(weights.sum(1),1.,atol=.00002)


def test_controlled_batch_contains_exactly_requested_outputs(tmp_path):
    k=Kit(*open_source(STARTER))
    req=Mix(count=5,locks=["Bottoms","Shoes","Hair","Accessories"],seed=19)
    files,_=build_files(k,req,tmp_path)
    with zipfile.ZipFile(tmp_path/files["variations"]) as z:
        assert z.testzip() is None
        recipes=json.loads(z.read("recipes.json"))["looks"]
        assert len(z.namelist())==6
        assert len({x["parts"]["Tops"] for x in recipes})==5
        for row in recipes:
            assert export.inspect_glb(z.read(row["file"]))["skins"]==1


def test_recolor_and_reassign_arbitrary_meshes(tmp_path):
    k=Kit(*open_source(STATIC))
    assert k.tints and not k.slots
    name=next(iter(k.tints))
    p=k.plan(Mix(colors={name:"#882233"}))[0]
    a=export.inspect_glb(k.compile(p))
    assert a["triangles"]==export.glb_info(STATIC)["triangles"]
    d,b=_read_glb(STATIC)
    old=next(i for i,n in enumerate(d["nodes"]) if "mesh" in n)
    other=len(d["nodes"])
    d["nodes"].append({"name":"Other finish","mesh":d["nodes"][old]["mesh"],"translation":[0,1,0]})
    d["scenes"][0]["nodes"].append(other)
    groups=[Assignment(node=old,slot="Body",choice="Low"),Assignment(node=other,slot="Body",choice="High")]
    k=Kit(d,b,groups=groups)
    req=Mix(parts={"Body":"High"})
    path=tmp_path/"remix.glb"
    path.write_bytes(k.compile(k.plan(req)[0]))
    new,_=_read_glb(path)
    assert k.geometries==2 and "mesh" not in new["nodes"][old] and "mesh" in new["nodes"][other]


def test_clothing_fit_and_joint_attachment(tmp_path):
    k=Kit(*open_source(STARTER))
    p=Piece(model="input",slot="Tops",choice="Fitted",fit="surface",reference="Varsity")
    added=attach(k,STARTER,STATIC,p,k.defaults)
    req=Mix(parts={"Tops":"Fitted"})
    path=tmp_path/"fit.glb"
    path.write_bytes(added.compile(added.plan(req)[0]))
    rig=Rig(path)
    assert rig.names and len(rig.clips)==3
    for part in rig.doc["meshes"][-1]["primitives"]:
        weights=rig.glb.accessor(part["attributes"]["WEIGHTS_0"])
        assert np.allclose(weights.sum(1),1,atol=.00001)
    k=Kit(*open_source(SCOUT))
    p=Piece(model="input",slot="Accessories",choice="Companion",fit="anchor",joint="Head",size=.14,offset=[0,.24,0])
    kit=attach(k,SCOUT,STATIC,p,{})
    assert kit.options["Accessories"]==["None","Companion"]
    path.write_bytes(kit.compile(kit.plan(Mix(parts={"Accessories":"Companion"}))[0]))
    r=Rig(path)
    head=r.joints.index(r.index("Head"))
    ids=r.glb.accessor(r.doc["meshes"][-1]["primitives"][0]["attributes"]["JOINTS_0"])
    assert (ids[:,0]==head).all()


def test_mix_api_and_reopen_edited_animation(client):
    catalog=client.get("/api/mix").json()
    assert catalog["name"]=="Everyday"
    request={"source":"streetwear","name":"Test","parts":{"Tops":"Hoodie"},"colors":{"Top":"#ab4522"}}
    p=client.post("/api/mix/preview",json=request)
    assert p.status_code==200 and export.inspect_glb(p.content)["skins"]==1
    m=client.post("/api/mix",json=request).json()
    assert set(m["files"])=={"glb","kit","recipes"}
    assert p.content==client.get(m["urls"]["glb"]).content
    catalog=client.get("/api/mix?source="+m["id"]).json()
    assert catalog["parts"]["Tops"]=="Hoodie" and catalog["colors"]["Top"]=="#ab4522"
    kit=client.get(m["urls"]["kit"]).content
    reloaded=client.post("/api/import",files={"file":("copy.glb",kit)}).json()
    assert "kit" in reloaded["files"] and reloaded["result"]["mix"]["look"]["parts"]["Tops"]=="Hoodie"
    app=client.post("/api/models/"+m["id"]+"/template",json={"key":"q1-036","revision":0})
    assert app.status_code==200
    refreshed=client.get(app.json()["urls"]["kit"])
    standalone=client.post("/api/import",files={"file":("edited.glb",refreshed.content)}).json()
    assert "Dance" in client.get("/api/mix?source="+standalone["id"]).json()["animations"]
    assert client.post("/api/mix",json={"source":m["id"],"revision":0}).status_code==409
    updated=client.post("/api/mix",json={"source":m["id"],"revision":1,"parts":{"Shoes":"Boots"}}).json()
    assert "Dance" in updated["result"]["import"]["animations"]
    assert updated["result"]["mix"]["look"]["parts"]["Shoes"]=="Boots"


def test_invalid_recipes_fail_before_creating_history(client):
    before=client.get("/api/models").json()
    for data in ({"source":"../test"},{"parts":{"Tops":"missing"}},{"colors":{"Top":"red"}},
                 {"groups":[{"node":9999}]},{"count":126},{"seed":-3},{"piece":{"model":"a","choice":"x","slot":"X","size":-2}}):
        assert client.post("/api/mix",json=data).status_code in (400,404,422)
    assert before==client.get("/api/models").json()


def test_pivot_edit_preserves_skin_rest_and_shifts_animated_translation(tmp_path):
    before=Rig(SCOUT)
    start=hashlib.sha256(SCOUT.read_bytes()).digest()
    elbow=before.index("RightForeArm")
    target=before.rest_world[elbow][0,:3,3]+[.014,.013,-.009]
    p=tmp_path/"moved.glb"
    info=relocate(SCOUT,p,[dict(node=elbow,position=target)])
    after=Rig(p)
    assert info["bind_error"]<1.e-5 and len(after.clips)==len(before.clips)
    assert hashlib.sha256(SCOUT.read_bytes()).digest()==start
    for i,j in enumerate(before.joints):
        assert np.allclose(after.rest_world[j][0,:3,3],target if j==elbow else before.rest_world[j][0,:3,3],atol=1.e-6)
        assert np.allclose(after.rest_world[j][0]@after.bind[i],before.rest_world[j][0]@before.bind[i],atol=1.e-6)
    for clip in ("Wave","Jump","Walk"):
        times=np.linspace(0,before.duration(before.clip_id(clip)),13)
        a,b=[r.sample(r.clip_id(clip),times) for r in [before,after]]
        for j in a:
            assert np.allclose(a[j]["rotation"],b[j]["rotation"])
            assert np.allclose(a[j]["translation"]-before.rest[j]["translation"],b[j]["translation"]-after.rest[j]["translation"],atol=1.e-6)


def test_new_rig_stays_usable_as_a_kit(client):
    m=client.post("/api/mix",json={"source":"streetwear"}).json()
    url="/api/models/"+m["id"]
    skeleton=client.get(url+"/skeleton").json()
    elbow=next(j for j in skeleton["joints"] if j["name"]=="LeftForeArm")
    target=elbow["rest"]
    target[0]+=.016
    result=client.post(url+"/rig_edit",json={"joints":[{"node":elbow["node"],"position":target}],"revision":0})
    assert result.status_code==200,result.text[:180]
    copy=result.json()
    assert copy["id"]!=m["id"] and "kit" in copy["files"]
    nextcopy=client.post("/api/mix",json={"source":copy["id"],"parts":{"Tops":"Overshirt"}}).json()
    fresh=client.get("/api/models/"+nextcopy["id"]+"/skeleton").json()
    other=next(j for j in fresh["joints"] if j["node"]==elbow["node"])
    assert np.allclose(other["rest"],target)
    assert client.post(url+"/rig_edit",json={"revision":3,"joints":[]}).status_code==409


def test_assembled_model_analysis_uses_one_floor(tmp_path):
    kit=Kit(*open_source(REAL))
    out=tmp_path/"sample.glb"
    out.write_bytes(kit.compile(kit.plan(Mix())[0]))
    stats=analyze(out)
    assert len(stats["clips"])==3
    assert all(c["floor_penetration_percent"]<1. for c in stats["clips"])
    assert all(c["sole_edges"]==0 for c in stats["clips"])


@pytest.mark.parametrize("kind",["stairs","door","car_door"])
def test_contact_fit_includes_separate_shoes_and_hands(tmp_path,kind):
    from emesh.interactions import Interaction
    kit=Kit(*open_source(REAL))
    out=tmp_path/"assembled.glb"
    out.write_bytes(kit.compile(kit.plan(Mix())[0]))
    solver=Interaction(out,dict(kind=kind,name="Interaction"))
    assert abs(solver.floor)<.001 and 1.7<solver.h<1.9
    assert solver.contact_frames>0
    assert solver.report["max_foot_target_error_percent"]<.01
    assert solver.report["max_grip_target_error_percent"]<.01
