"""Several pictures of one object (no graphics card): the averaging maths against TRELLIS.2's own flow sampler,
the upload and inbox routes, and the tab mailbox. Runs under pytest, or directly: python tests/test_multiview.py"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from emesh import config  # noqa: E402
from emesh.engines.trellis2_multi import average, multi_cond, views_averaged  # noqa: E402
from emesh.jobs import JobStore, TaskQueue  # noqa: E402
from emesh.tab_bridge import TabBridge, b64name  # noqa: E402

DATA = Path(__file__).parent / "data"
PICTURE = DATA / "figure.png"
SAMPLERS = config.REPO / "vendor" / "trellis2" / "trellis2" / "pipelines" / "samplers"


def _wait(fn, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def _vendor_sampler():
    """TRELLIS.2's real flow_euler module, loaded on its own (the vendor package's __init__ pulls in CUDA code)."""
    if not (SAMPLERS / "flow_euler.py").exists():
        pytest.skip("TRELLIS.2 code not set up (vendor/trellis2)")
    name = "_emesh_t2_samplers"
    if name not in sys.modules:
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(SAMPLERS)]
        sys.modules[name] = pkg
    return importlib.import_module(name + ".flow_euler")


# ---------------------------------------------------------------- the maths
def test_average_plain_and_sparse():
    torch = pytest.importorskip("torch")
    a, b = torch.ones(2, 3), torch.full((2, 3), 3.0)
    assert torch.allclose(average([a, b]), torch.full((2, 3), 2.0))
    assert average([a]) is a

    class Sparse:  # stands in for trellis2's SparseTensor: same voxels, features averaged
        def __init__(self, feats):
            self.feats = feats

        def replace(self, feats):
            return Sparse(feats)

    out = average([Sparse(a), Sparse(b), Sparse(torch.full((2, 3), 5.0))])
    assert torch.allclose(out.feats, torch.full((2, 3), 3.0))


def test_multi_cond_keeps_one_empty_picture():
    torch = pytest.importorskip("torch")
    c = {"cond": torch.randn(3, 5, 4), "neg_cond": torch.zeros(3, 5, 4)}
    m = multi_cond(c)
    assert m["cond"].shape[0] == 3 and m["neg_cond"].shape[0] == 1


def test_views_averaged_with_trellis2_sampler():
    """With the vendor's guided sampler, 3 pictures give: strength * mean(each picture) + (1 - strength) * empty."""
    torch = pytest.importorskip("torch")
    fe = _vendor_sampler()
    sampler = fe.FlowEulerGuidanceIntervalSampler(sigma_min=1e-5)
    calls = []

    def model(x_t, t, cond, **kw):  # prediction = x + mean of the picture tokens
        calls.append(cond.shape[0])
        return x_t + cond.mean(dim=(1, 2)).view(-1, 1)

    x = torch.zeros(1, 4)
    cond = torch.stack([torch.full((5, 2), v) for v in (1.0, 2.0, 6.0)])  # three "pictures"
    neg = torch.zeros(1, 5, 2)
    kw = dict(guidance_strength=7.5, guidance_interval=[0.0, 1.0], guidance_rescale=0.0)
    with views_averaged(fe.FlowEulerSampler, 3):
        pred = sampler._inference_model(model, x, 0.8, cond, neg_cond=neg, **kw)
    expect = 7.5 * 3.0 + (1 - 7.5) * 0.0  # mean(1, 2, 6) = 3
    assert torch.allclose(pred, torch.full((1, 4), expect))
    assert calls == [1, 1, 1, 1], "one pass per picture plus one empty-picture pass, never a 3-row batch"
    # the patch is gone afterwards, and one picture is untouched by it
    assert "views_averaged" not in fe.FlowEulerSampler._inference_model.__qualname__
    with views_averaged(fe.FlowEulerSampler, 1):
        one = sampler._inference_model(model, x, 0.8, cond[:1], neg_cond=neg, **kw)
    assert torch.allclose(one, torch.full((1, 4), 7.5 * 1.0))


def test_views_averaged_full_sampling_matches_mean_velocity():
    """A whole sampling run (Euler steps) with 2 pictures equals a run whose picture is their average,
    for a model that is linear in its picture (here the maths is exact)."""
    torch = pytest.importorskip("torch")
    fe = _vendor_sampler()
    sampler = fe.FlowEulerGuidanceIntervalSampler(sigma_min=1e-5)
    fe.tqdm = lambda it, **k: it

    def model(x_t, t, cond, **kw):
        return 0.5 * x_t + cond.mean(dim=(1, 2)).view(-1, 1)

    noise = torch.randn(1, 6, generator=torch.Generator().manual_seed(3))
    two = torch.stack([torch.full((4, 2), 1.0), torch.full((4, 2), 3.0)])
    mean = torch.full((1, 4, 2), 2.0)
    neg = torch.zeros(1, 4, 2)
    params = dict(steps=6, guidance_strength=3.0, guidance_interval=[0.6, 1.0], guidance_rescale=0.0,
                  rescale_t=3.0, verbose=False)
    with views_averaged(fe.FlowEulerSampler, 2):
        a = sampler.sample(model, noise, cond=two, neg_cond=neg, **params).samples
    b = sampler.sample(model, noise, cond=mean, neg_cond=neg, **params).samples
    assert torch.allclose(a, b, atol=1e-5)


# ---------------------------------------------------------------- HTTP API (stand-in engine)
@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from emesh.server import create_app

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setattr(config.Settings, "inbox_dir", property(lambda self: inbox))
    settings = config.Settings(models_dir=tmp_path / "models", outputs_dir=tmp_path / "out", port=0,
                               project_roots=[tmp_path / "none"], blender=tmp_path / "no-blender.exe")
    with TestClient(create_app(settings, engine="mock", bridge=False)) as c:
        c.inbox = inbox
        yield c


def test_api_upload_several_pictures(client):
    data = PICTURE.read_bytes()
    files = [("file", ("front.png", data, "image/png")), ("views", ("side.png", data, "image/png")),
             ("views", ("top.png", data, "image/png"))]
    r = client.post("/api/models", files=files, data={"name": "Ship", "quality": "fast"})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] == "done")
    m = client.get(f"/api/models/{mid}").json()
    assert m["settings"]["views"] == 3
    assert {"input", "view2", "view3", "glb"} <= set(m["urls"])
    assert m["result"]["generate"]["views"] == 3
    assert client.get(m["urls"]["view3"]).status_code == 200


def test_api_one_picture_unchanged(client):
    r = client.post("/api/models", files={"file": ("one.png", PICTURE.read_bytes(), "image/png")})
    assert r.status_code == 200
    m = r.json()
    assert "views" not in m["settings"]
    assert not any(k.startswith("view") for k in m["files"])


def test_api_refuses_too_many_or_bad_pictures(client):
    data = PICTURE.read_bytes()
    five = [("file", ("a.png", data, "image/png"))] + [("views", (f"{i}.png", data, "image/png")) for i in range(4)]
    assert client.post("/api/models", files=five).status_code == 400
    bad = [("file", ("a.png", data, "image/png")), ("views", ("b.png", b"not a picture", "image/png"))]
    assert client.post("/api/models", files=bad).status_code == 400


def test_inbox_several_pictures(client):
    for n in ("front.png", "side.png"):
        shutil.copyfile(PICTURE, client.inbox / n)
    r = client.post("/api/inbox/generate", json={"name": "front.png", "views": ["side.png"], "quality": "fast"})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] == "done")
    m = client.get(f"/api/models/{mid}").json()
    assert m["settings"]["views"] == 2 and "view2" in m["urls"]
    assert client.post("/api/inbox/generate", json={"name": "front.png", "views": ["../x.png"]}).status_code == 404


# ---------------------------------------------------------------- the tab mailbox
def test_tab_mailbox_waits_for_its_views(tmp_path):
    from emesh.engines.mock import MockEngine

    root = tmp_path / "projects"
    project = root / "P"
    req_dir = project / ".evani" / "tabs" / "emesh" / "requests"
    req_dir.mkdir(parents=True)
    store = JobStore(tmp_path / "jobs")
    eng = MockEngine()
    seen = {}

    def gen(m, opts, progress):
        views = [str(m.path / m.files[k]) for k in sorted(m.files) if k.startswith("view")]
        seen[m.id] = views
        r = eng.generate(str(m.path / m.input), str(m.path), m.settings, progress, views=views)
        m.files["glb"] = Path(r["glb"]).name
        return {}

    bridge = TabBridge(store, TaskQueue(store, {"generate": gen}), [root], lambda: {})
    old = time.time() - 5
    gen_name = "rmv1~gen~q=fast~v=2~n=" + b64name("Ship") + ".png"
    shutil.copyfile(PICTURE, req_dir / gen_name)
    view2 = req_dir / "rmv1~view~i=2.png"
    shutil.copyfile(PICTURE, view2)
    for f in (req_dir / gen_name, view2):
        os.utime(f, (old, old))
    status_file = project / ".evani" / "tabs" / "emesh" / "status.json"

    bridge.tick(now=time.time() + 1)  # view 3 has not arrived: no answer yet, nothing consumed
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert "rmv1" not in status["requests"]
    assert (req_dir / gen_name).exists() and view2.exists()

    view3 = req_dir / "rmv1~view~i=3.png"
    shutil.copyfile(PICTURE, view3)
    os.utime(view3, (old, old))
    bridge.tick(now=time.time() + 2)
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["requests"]["rmv1"]["ok"] is True
    mid = status["requests"]["rmv1"]["model"]
    assert not list(req_dir.iterdir()), "the request and both views are consumed"
    assert _wait(lambda: store.get(mid).state == "done")
    assert len(seen[mid]) == 2
    m = store.get(mid)
    assert m.settings["views"] == 3 and {"view2", "view3"} <= set(m.files)
    assert (m.path / "prepared-3.png").exists()


def test_tab_mailbox_gives_up_on_missing_views(tmp_path):
    root = tmp_path / "projects"
    project = root / "P"
    req_dir = project / ".evani" / "tabs" / "emesh" / "requests"
    req_dir.mkdir(parents=True)
    store = JobStore(tmp_path / "jobs")
    bridge = TabBridge(store, TaskQueue(store, {"generate": lambda m, o, p: {}}), [root], lambda: {})
    f = req_dir / "rmv2~gen~v=1.png"
    shutil.copyfile(PICTURE, f)
    stale = time.time() - 120
    os.utime(f, (stale, stale))
    bridge.tick(now=time.time())
    status = json.loads((project / ".evani" / "tabs" / "emesh" / "status.json").read_text(encoding="utf-8"))
    assert status["requests"]["rmv2"]["ok"] is False
    # a view nobody claims is cleared after a while
    lone = req_dir / "rmv3~view~i=2.png"
    shutil.copyfile(PICTURE, lone)
    os.utime(lone, (stale - 1200, stale - 1200))
    bridge.tick(now=time.time() + 10)
    assert not lone.exists()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
