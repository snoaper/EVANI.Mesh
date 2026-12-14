from __future__ import annotations

import io
import json
import shutil
import struct
import threading
import time
from pathlib import Path
import zipfile

from PIL import Image
import numpy as np
import pytest

from emesh import client as local, config, export, jobs, tools
from emesh.rig.outline import locate

DATA = Path(__file__).parent / "data"
MANNEQUIN = DATA / "mannequin.glb"


def import_model(client, data=None, name="Mannequin"):
    return client.post("/api/import", files={"file": ("sample.glb", data or MANNEQUIN.read_bytes(), "model/gltf-binary")},
                       data={"name": name})


def test_workspace_without_ai(client):
    status = client.get("/api/health").json()
    assert status["app"] == "Evani Mesh"
    assert status["engines"] == {} and not status["blender"]
    assert client.get("/").status_code == 200
    assert b"<title>Evani Mesh</title>" in client.get("/app/").content
    assert client.get("/app/dist/evani.js").status_code == 200
    sample = client.get("/api/models/scout").json()
    glb = client.get(sample["urls"]["glb"]).content
    assert export.inspect_glb(glb)["triangles"] > 1000
    assert client.post("/api/models/scout/rig").status_code == 409
    assert client.post("/api/models/scout/export", json={"format":"fbx"}).status_code == 409
    assert client.post("/api/models", files={"file": ("photo.jpg", b"no")}).status_code == 409


def test_upload_guard_and_loopback(client):
    for headers in [
        {"host":"unexpected.example"},
        {"origin":"https://unexpected.example"},
        {"sec-fetch-site":"cross-site"},
        {"x-evani-mesh":"0"},
        {"origin":"http://127.0.0.1:8123"},
    ]:
        assert client.post("/api/import", headers=headers).status_code == 403
    assert client.post("/api/shutdown").status_code == 403
    assert client.get("/api/models/scout/files/missing").status_code == 404
    assert client.get("/api/models/scout/files/model.glb").status_code == 404
    assert client.get("/api/models/scout").headers["cross-origin-resource-policy"] == "same-origin"
    assert client.get("/app/").headers["content-security-policy"].startswith("default-src 'none'")


def test_self_contained_glb_and_malformed_data(client):
    assert import_model(client,b"broken").status_code == 400
    raw = MANNEQUIN.read_bytes()
    length, = struct.unpack_from("<I",raw,12)
    header = json.loads(raw[20:20+length])
    header["images"][0]["uri"] = "elsewhere.png"
    buf = json.dumps(header).encode()
    buf += b" " * (-len(buf) % 4)
    changed = raw[:8] + struct.pack("<II", len(raw)+len(buf)-length,len(buf)) + b"JSON"+buf+raw[20+length:]
    assert import_model(client,changed).status_code == 400
    assert import_model(client,raw[:-1]).status_code == 400


def test_import_export_history_and_save(client, home, tmp_path):
    model = import_model(client,name="My figure").json()
    mid = model["id"]
    assert model["state"] == "done" and "dir" not in model
    assert client.get(model["urls"]["glb"]).content == MANNEQUIN.read_bytes()
    res = client.post(f"/api/models/{mid}/export",json={"format":"obj"})
    assert res.status_code == 200
    for _ in range(600):
        m = client.get(f"/api/models/{mid}").json()
        if m["state"] not in jobs.ACTIVE:
            break
        time.sleep(.05)
    assert m["state"] == "done", m
    output = client.get(m["urls"]["obj"]+"?download=1")
    assert "my-figure-model_obj.zip" in output.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(output.content)) as archive:
        assert "model.obj" in archive.namelist()
        assert "model.mtl" in archive.namelist()
        assert archive.testzip() is None
    target = tmp_path / "exports with spaces" / "figure.zip"
    saved = local.save_file(mid,"obj",str(target))
    assert saved["bytes"] == len(output.content) and target.read_bytes() == output.content
    with pytest.raises(FileExistsError):
        local.save_file(mid,"obj",str(target))
    with pytest.raises(ValueError):
        local.save_file(mid,"obj",str(target.with_suffix(".txt")))
    assert jobs.JobStore(home / "jobs").get(mid).files["obj"] == "model_obj.zip"


def test_png_rejects_misleading_input():
    from emesh.server import png, HTTPException
    bad = io.BytesIO()
    Image.new("RGBA",(64,64),(64,22,10,0)).save(bad,format="PNG")
    with pytest.raises(HTTPException):
        png(bad.getvalue())
    good = io.BytesIO()
    Image.new("RGB",(48,32),(20,21,22)).save(good,format="JPEG")
    assert Image.open(io.BytesIO(png(good.getvalue()))).size == (48,32)


def test_cancel_and_resubmit_does_not_repeat_old_task(home):
    store = jobs.JobStore(home / "jobs")
    first = store.new_model("first",{})
    second = store.new_model("second",{})
    called = []
    waiting = threading.Event()
    release = threading.Event()

    def task(m, opts, progress):
        called.append(opts["value"])
        waiting.set()
        release.wait(5)
        return opts

    q = jobs.TaskQueue(store,{"make":task})
    q.submit(first,"make",{"value":1})
    assert waiting.wait(5)
    q.submit(second,"make",{"value":2})
    assert q.cancel(second.id)
    q.submit(second,"make",{"value":3})
    release.set()
    for _ in range(100):
        if second.state == "done":
            break
        time.sleep(.02)
    assert called == [1,3]
    assert second.result["make"]["value"] == 3


def test_large_head_outline_and_ambiguous_shape():
    mask = np.zeros((300,300),bool)
    mask[25:100,100:200]=True
    mask[96:111,141:159]=True
    mask[110:173,109:191]=True
    for lo,hi in [(111,134),(166,189)]:
        mask[165:275,lo:hi]=True
    for y in range(112,201):
        dx = 42 + (y-112)//3
        mask[y,150+dx-8:150+dx+8]=True
        mask[y,150-dx-8:150-dx+8]=True
    meta = {"size":300, "ortho_scale":300, "center_x":150, "center_z":150}
    result = locate(mask,meta)
    assert result is not None
    assert 105 <= 300 - result["left_shoulder"][1] < 145
    assert result["right_ankle"][0] < result["left_ankle"][0]
    assert locate(np.ones((300,300),bool),meta) is None


def test_mcp_rejects_unknown_args_and_invalid_ids(home):
    for name,args in [("evani_open",{"id":"../../sample"}), ("evani_generate", {"seed":True,"image":"x"}),
                      ("evani_export",{"id":"scout","format":"exe"}),("evani_save",{"id":"scout"}),
                      ("evani_stop",{"force":True}),("evani_run_command",{})]:
        with pytest.raises(ValueError):
            tools.call(name,args)
    assert not (home / "server.json").exists()


def test_job_metadata_is_bound_to_the_job_folder(home):
    folder = home / "jobs" / "fake"
    folder.mkdir(parents=True)
    (folder/"job.json").write_text(json.dumps({"id":"fake","name":"Unsafe","files":{"glb":"../elsewhere.glb"}}))
    assert not jobs.JobStore(home/"jobs").get("fake")
