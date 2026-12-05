"""Quick tests (no graphics card): card choice, the tab mailbox and the HTTP API with the stand-in engine."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

from emesh import config, export, gpu
from emesh.jobs import JobStore, TaskQueue
from emesh.tab_bridge import PART_BYTES, TabBridge, b64name, parse_request, split_parts, unb64name

DATA = Path(__file__).parent / "data"
PICTURE = DATA / "figure.png"


# ---------------------------------------------------------------- graphics card choice
def test_parse_nvidia_smi():
    cards = gpu.parse_nvidia_smi("NVIDIA GeForce RTX 4060 Ti, 8188, 2521, 621.24\n")
    assert cards[0].name == "NVIDIA GeForce RTX 4060 Ti"
    assert cards[0].vram_total_mb == 8188 and cards[0].vram_free_mb == 8188 - 2521


@pytest.mark.parametrize("vram,engine,quality", [(4096, "none", "standard"), (6144, "none", "standard"),
                                                 (8188, "trellis2", "standard"), (12288, "trellis2", "standard"),
                                                 (16384, "trellis2", "high"), (24576, "trellis2", "high")])
def test_choose_fits_vram(vram, engine, quality):
    c = gpu.choose([gpu.GpuInfo("Card", vram, 0, "1")])
    assert c.engine == engine
    assert c.quality_default == quality


def test_no_card():
    assert gpu.choose([]).engine == "none"


# ---------------------------------------------------------------- mailbox names
def test_parse_request_names():
    r = parse_request("r1abc~gen~q=fast~s=7~t=1024~n=" + b64name("Robot gardener") + ".png")
    assert r["cmd"] == "gen" and r["params"]["q"] == "fast" and r["params"]["s"] == "7"
    assert unb64name(r["params"]["n"]) == "Robot gardener"
    assert parse_request("evil~gen~q=../../x.png") is None
    assert parse_request("no-tilde.png") is None
    assert parse_request("r123~rig~j=20261204-120000-abcdef~a=humanoid.webp")["params"]["j"] == "20261204-120000-abcdef"


def test_split_parts(tmp_path):
    small = tmp_path / "a.bin"
    small.write_bytes(b"x" * 10)
    assert split_parts(small) == ["a.bin"]
    big = tmp_path / "b.glb"
    blob = bytes(range(256)) * ((PART_BYTES * 2 + 1000) // 256)
    big.write_bytes(blob)
    parts = split_parts(big)
    assert len(parts) == 3
    assert b"".join((tmp_path / p).read_bytes() for p in parts) == blob


def test_split_parts_follow_a_file_made_again(tmp_path):
    """Rig again (or a colour match) rewrites a big file: full-size parts keep their size but not their bytes."""
    big = tmp_path / "rigged.glb"
    old = bytes(range(256)) * ((PART_BYTES * 3 + 500) // 256)
    big.write_bytes(old)
    assert len(split_parts(big)) == 4
    new = bytes(reversed(range(256))) * ((PART_BYTES * 2 + 900) // 256)
    big.write_bytes(new)
    time.sleep(0.01)
    parts = split_parts(big)
    assert len(parts) == 3
    assert b"".join((tmp_path / p).read_bytes() for p in parts) == new
    assert not (tmp_path / "rigged.glb.part003").exists()  # the leftover from the longer file is gone


# ---------------------------------------------------------------- the tab mailbox end to end (stand-in engine)
def _wait(cond, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def test_tab_mailbox_generate(tmp_path):
    from emesh.engines.mock import MockEngine

    root = tmp_path / "projects"
    project = root / "SomeProject"
    req_dir = project / ".evani" / "tabs" / "emesh" / "requests"
    req_dir.mkdir(parents=True)
    store = JobStore(tmp_path / "outputs" / "jobs")
    eng = MockEngine()

    def gen(m, opts, progress):
        r = eng.generate(str(m.path / m.input), str(m.path), m.settings, progress)
        m.files["glb"] = Path(r["glb"]).name
        return {}

    tq = TaskQueue(store, {"generate": gen})
    bridge = TabBridge(store, tq, [root], lambda: {"engine": "mock"})
    name = "rtest1~gen~q=fast~s=3~t=1024~n=" + b64name("Little figure") + ".png"
    shutil.copyfile(PICTURE, req_dir / name)
    old = time.time() - 5
    import os
    os.utime(req_dir / name, (old, old))
    bridge.tick(now=time.time() + 10)
    status_file = project / ".evani" / "tabs" / "emesh" / "status.json"
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["requests"]["rtest1"]["ok"] is True
    mid = status["requests"]["rtest1"]["model"]
    assert not (req_dir / name).exists(), "request file is consumed"
    assert _wait(lambda: store.get(mid).state == "done")
    bridge.tick(now=time.time() + 20)
    status = json.loads(status_file.read_text(encoding="utf-8"))
    entry = next(m for m in status["models"] if m["id"] == mid)
    assert entry["name"] == "Little figure"
    assert entry["settings"]["quality"] == "fast" and entry["settings"]["seed"] == 3
    glb = entry["files"]["glb"]
    assert glb["path"].startswith(".evani/tabs/emesh/models/")
    assert (project / glb["path"]).exists()
    assert export.glb_info(project / glb["path"])["textures"] >= 1
    assert (project / ".evani" / "tabs" / "emesh" / ".gitignore").exists()

    # a model command travels the same way: export to OBJ is refused here (no export task registered),
    # but deleting works and is reported.
    del_name = f"rtest2~del~j={mid}.png"
    shutil.copyfile(PICTURE, req_dir / del_name)
    os.utime(req_dir / del_name, (old, old))
    bridge.tick(now=time.time() + 30)
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["requests"]["rtest2"]["ok"] is True
    assert not any(m["id"] == mid for m in status["models"])


def test_tab_refuses_other_projects_models(tmp_path):
    root = tmp_path / "projects"
    a = root / "A"
    b = root / "B"
    for p in (a, b):
        (p / ".evani" / "tabs" / "emesh" / "requests").mkdir(parents=True)
    store = JobStore(tmp_path / "jobs")
    tq = TaskQueue(store, {"generate": lambda m, o, p: {}})
    bridge = TabBridge(store, tq, [root], lambda: {})
    m = store.new_model("x", {}, base_dir=a / ".evani" / "tabs" / "emesh" / "models")
    answer = bridge.handle(b, {"cmd": "del", "params": {"j": m.id}, "ext": ".png", "id": "r1"}, b / "x.png")
    assert answer["ok"] is False
    assert store.get(m.id) is not None


def test_tab_recovers_models_from_other_job_folders(tmp_path):
    from tools.register_models import register

    project = tmp_path / "E.Mesh"
    tab = project / ".evani" / "tabs" / "emesh"
    private = project / "evaluation" / "jobs"
    old_store = JobStore(private)
    m = old_store.new_model("Knight", {})
    m.state = "done"
    m.files = {"input": "input.png", "glb": "model.glb"}
    shutil.copyfile(PICTURE, m.path / m.input)
    mesh = b"x" * (PART_BYTES + 15)
    (m.path / "model.glb").write_bytes(mesh)
    old_store.save(m)
    job = m.path / "job.json"
    before = job.read_bytes()

    catalog = register(project, [private])
    entry, = catalog["models"]
    assert entry["name"] == "Knight"
    assert (project / entry["files"]["input"]["path"]).is_file()
    assert b"".join((project / p).read_bytes() for p in entry["files"]["glb"]["parts"]) == mesh
    assert job.read_bytes() == before
    assert not list(m.path.glob("*.part*"))

    store = JobStore(project / "outputs" / "jobs")
    rig_opts = []
    tq = TaskQueue(store, {"rig": lambda m, opts, progress: rig_opts.append(opts) or {}})
    bridge = TabBridge(store, tq, [tmp_path], lambda: {})
    req_dir = tab / "requests"
    req_dir.mkdir()
    request = req_dir / f"rtest3~rig~j={m.id}~a=humanoid.png"
    shutil.copyfile(PICTURE, request)
    bridge.tick(now=time.time() + 10)
    assert _wait(lambda: bool(rig_opts))
    assert rig_opts == [{"preset": "humanoid"}]
    status = json.loads((tab / "status.json").read_text(encoding="utf-8"))
    assert status["catalog_at"] == catalog["at"]
    assert status["requests"]["rtest3"]["ok"] is True
    assert [entry["id"] for entry in status["models"]] == [m.id]


# ---------------------------------------------------------------- HTTP API (stand-in engine)
@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from emesh.server import create_app

    settings = config.Settings(models_dir=tmp_path / "models", outputs_dir=tmp_path / "out", port=0,
                               project_roots=[tmp_path / "none"], blender=tmp_path / "no-blender.exe")
    with TestClient(create_app(settings, engine="mock", bridge=False)) as c:
        yield c


def test_api_generate_and_download(client):
    h = client.get("/api/health").json()
    assert h["engine"] == "mock"
    with open(PICTURE, "rb") as f:
        r = client.post("/api/models", files={"file": ("figure.png", f, "image/png")},
                        data={"name": "Figure", "quality": "fast", "seed": "5", "texture_size": "1024"})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] == "done")
    m = client.get(f"/api/models/{mid}").json()
    assert m["has_model"] and m["settings"]["seed"] == 5
    app = client.app.state.emesh
    folder = app.project / ".evani" / "tabs" / "emesh" / "models" / mid
    record = folder / "viewer.json"
    assert _wait(record.is_file)
    saved = json.loads(record.read_text(encoding="utf-8"))
    assert saved["files"]["glb"]["path"] == (folder / "model.glb").relative_to(app.project).as_posix()
    assert (app.project / saved["files"]["input"]["path"]).is_file()
    glb = client.get(m["urls"]["glb"])
    assert glb.status_code == 200 and glb.content[:4] == b"glTF"
    # OBJ export goes through the same queue
    assert client.post(f"/api/models/{mid}/export", json={"format": "obj"}).status_code == 200
    assert _wait(lambda: "obj" in client.get(f"/api/models/{mid}").json()["urls"])
    z = client.get(client.get(f"/api/models/{mid}").json()["urls"]["obj"]).content
    import io
    import zipfile
    names = zipfile.ZipFile(io.BytesIO(z)).namelist()
    assert "model.obj" in names and "model.mtl" in names and any(n.endswith(".png") for n in names)
    assert _wait(lambda: "obj" in json.loads(record.read_text(encoding="utf-8"))["files"])
    # FBX needs Blender, which this test settings lacks: the task fails with a plain reason
    client.post(f"/api/models/{mid}/export", json={"format": "fbx"})
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] == "failed")
    assert "Blender" in client.get(f"/api/models/{mid}").json()["error"]
    assert client.delete(f"/api/models/{mid}").status_code == 200
    assert client.get(f"/api/models/{mid}").status_code == 404


def test_api_keeps_new_exports_for_historical_models_in_the_viewer_folder(client):
    app = client.app.state.emesh
    historical = app.project / "outputs" / "jobs"
    old_store = JobStore(historical)
    m = old_store.new_model("Old model", {})
    from emesh.engines.mock import MockEngine

    shutil.copyfile(PICTURE, m.path / m.input)
    result = MockEngine().generate(str(m.path / m.input), str(m.path), {}, lambda p, s: None)
    m.files = {"input": m.input, "glb": Path(result["glb"]).name}
    m.state = "done"
    old_store.save(m)
    before = (m.path / "job.json").read_bytes()
    app.store.discover(historical)

    assert client.post(f"/api/models/{m.id}/export", json={"format": "obj"}).status_code == 200
    output = app.store.model_root / m.id
    assert _wait(lambda: (output / "viewer.json").is_file())
    assert (output / "model_obj.zip").is_file()
    assert not (m.path / "model_obj.zip").exists()
    assert (m.path / "job.json").read_bytes() == before

    assert client.delete(f"/api/models/{m.id}").status_code == 200
    app.store.discover(historical, app.store.model_root)
    assert app.store.get(m.id) is None
    assert m.path.is_dir()


def test_api_refuses_non_pictures(client):
    r = client.post("/api/models", files={"file": ("x.png", b"not a picture", "image/png")})
    assert r.status_code == 400
    r = client.post("/api/models", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400


def test_api_serves_the_page(client):
    r = client.get("/app/")
    assert r.status_code == 200 and "E.Mesh" in r.text
    assert client.get("/app/dist/emesh.js").status_code == 200


def test_queue_runs_one_at_a_time(tmp_path):
    store = JobStore(tmp_path / "jobs")
    running = []
    peak = []

    def slow(m, opts, progress):
        running.append(m.id)
        peak.append(len(running))
        time.sleep(0.2)
        running.remove(m.id)
        return {}

    tq = TaskQueue(store, {"generate": slow})
    ms = [store.new_model(f"m{i}", {}) for i in range(3)]
    for m in ms:
        tq.submit(m, "generate")
    assert tq.position(ms[2].id) in (1, 2)
    assert _wait(lambda: all(store.get(m.id).state == "done" for m in ms), 10)
    assert max(peak) == 1


def test_cancel_queued(tmp_path):
    store = JobStore(tmp_path / "jobs")
    tq = TaskQueue(store, {"generate": lambda m, o, p: time.sleep(0.5) or {}})
    a, b = store.new_model("a", {}), store.new_model("b", {})
    tq.submit(a, "generate")
    tq.submit(b, "generate")
    assert tq.cancel(b.id)
    assert _wait(lambda: store.get(a.id).state == "done", 5)
    time.sleep(0.2)
    assert store.get(b.id).state == "cancelled"


def test_restart_requeues_and_marks_running(tmp_path):
    store = JobStore(tmp_path / "jobs")
    a, b = store.new_model("a", {}), store.new_model("b", {})
    a.state = "running"
    store.save(a)
    b.state = "queued"
    store.save(b)
    store2 = JobStore(tmp_path / "jobs")
    assert store2.get(a.id).state == "failed"
    done = []
    TaskQueue(store2, {"generate": lambda m, o, p: done.append(m.id) or {}})
    assert _wait(lambda: done == [b.id], 5)
