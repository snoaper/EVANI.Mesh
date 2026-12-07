"""Convert to code: the packed text, the byte budget, seeds, the part split, the server job and the mailbox.

All on the processor with the small test mannequin; no graphics card, no browser. (How a program draws is
checked in a hidden browser by tests/codegen_page.mjs and tools/codegen-measure.mjs.)
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from emesh import code_job, config
from emesh.codegen import DEFAULT_TIER, TIERS, convert, emit
from emesh.jobs import JobStore, TaskQueue
from emesh.tab_bridge import TabBridge

REPO = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "data"
MANNEQUIN = DATA / "mannequin.glb"
PICTURE = DATA / "figure.png"


def _wait(cond, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture(scope="module")
def low(tmp_path_factory):
    """The mannequin converted once at the low tier: (page path, report)."""
    out = tmp_path_factory.mktemp("code") / "low.html"
    steps = []
    report = convert(MANNEQUIN, out, "low", title="Mannequin <test>", progress=lambda p, words: steps.append((p, words)))
    report["_steps"] = steps
    return out, report


# ---------------------------------------------------------------- the packed text
@pytest.mark.parametrize("tail", [b"", b"\x00", b"<", b"\n\r", bytes([0, 10, 13, 60]) * 3])
def test_pack122_round_trip(tail):
    rng = np.random.default_rng(len(tail))
    for size in (0, 1, 6, 7, 8, 1000, 4097):
        data = rng.integers(0, 256, size, dtype=np.uint8).tobytes() + tail
        text = emit.pack122(data)
        assert not set(text) & {"\x00", "\n", "\r", "<"}
        assert emit.unpack122(text)[:len(data)] == data
        assert len(text.encode("utf-8")) <= len(data) * 8 / 7 * 1.03 + 4


def test_pack122_survives_line_breaks_a_page_may_gain():
    data = bytes(range(256)) * 9
    text = emit.pack122(data)
    assert emit.unpack122(text[:500] + "\r\n" + text[500:])[:len(data)] == data


# ---------------------------------------------------------------- one conversion
def test_tier_names_are_the_same_everywhere():
    assert tuple(TIERS) == code_job.TIERS and DEFAULT_TIER == code_job.DEFAULT_TIER
    assert [TIERS[t]["budget"] for t in TIERS] == [100_000, 250_000, 500_000]


def test_conversion_stays_within_its_budget(low):
    page, report = low
    size = page.stat().st_size
    assert size == report["bytes"] <= report["budget"] == TIERS["low"]["budget"]
    text = page.read_text(encoding="utf-8")
    assert text.startswith("<!doctype html>") and "<title>Mannequin &lt;test&gt;</title>" in text
    assert "http://" not in text and "https://" not in text and "eval(" not in text    # one offline file, no tricks
    fit, data = emit.read_fit(text)
    assert sum(fit["z"]) <= len(data) < sum(fit["z"]) + 8        # the streams, back out of the page whole
    assert "seed" not in fit and fit["vary"]["parts"] == report["parts"]["parts"]
    steps = report["_steps"]
    assert steps[0][0] < .1 and steps[-1] == (1.0, "Done") and all(a[0] <= b[0] for a, b in zip(steps, steps[1:]))


def test_a_smaller_budget_gives_a_smaller_program(tmp_path, low):
    report = convert(MANNEQUIN, tmp_path / "tiny.html", "low", budget=25_500, vary=False)
    assert report["bytes"] <= 25_500 and report["resolution"] < low[1]["resolution"]
    assert report["varies"] is False and report["parts"] is None


def test_with_seed_changes_only_the_opening_seed(low):
    text = low[0].read_text(encoding="utf-8")
    seven = emit.with_seed(text, 7)
    assert emit.read_fit(seven)[0]["seed"] == 7
    assert emit.read_fit(seven)[1] == emit.read_fit(text)[1]
    assert emit.with_seed(seven, 0) == text and emit.with_seed(seven, 7) == seven
    # the same page as converting with that seed in the first place
    start = seven.index("const FIT=")
    assert text[:start] == seven[:start] and len(seven) - len(text) == len(',"seed":7')


# ---------------------------------------------------------------- parts and seeds
@pytest.fixture(scope="module")
def parts():
    from emesh.codegen.fit import Scene, closest_barycentric
    from emesh.codegen.parts import split
    from emesh.codegen.symmetry import detect
    scene = Scene(MANNEQUIN)
    symmetry = detect(scene, closest_barycentric, 0)
    return split(scene, symmetry), symmetry


def test_a_mirrored_model_gets_mirrored_pairs(parts):
    found, symmetry = parts
    assert symmetry is not None
    table = found.table
    assert 4 <= len(table) <= 30
    pairs = [(i, p["twin"]) for i, p in enumerate(table) if p["twin"] > i]
    assert len(pairs) >= 2                                       # its arms and its legs at least
    for i, twin in pairs:
        assert table[twin]["twin"] == i
        assert table[i]["length"] == table[twin]["length"] and table[i]["slide"] == table[twin]["slide"]
    # both sides are cut alike: the mirror image of every solid cell lies in the twin part
    axis = found.mirror
    cells = np.argwhere(found.solid)
    other = cells.copy()
    other[:, axis] = found.size[axis] - 1 - other[:, axis]
    both = found.solid[tuple(other.T)]
    twin = np.array([p["twin"] for p in table])
    assert np.mean(found.full[tuple(other[both].T)] == twin[found.full[tuple(cells[both].T)]]) > .995
    assert all(-1 <= p["parent"] < len(table) for p in table) and sum(p["parent"] < 0 for p in table) == 1


def test_seed_zero_moves_nothing_and_other_seeds_stay_mild(parts):
    from emesh.codegen import vary
    found, _ = parts
    rest, pairs = vary.surface_steps(found)
    assert np.array_equal(vary.moved(found, 0, rest), rest.astype(np.float32))
    gain, stretch, folds = vary.calm(found)
    assert 0 < gain <= 1 and stretch <= vary.STRETCH and folds <= vary.FOLDS
    a, b = vary.moved(found, 7, rest, gain=gain), vary.moved(found, 8, rest, gain=gain)
    assert .001 < np.abs(a - rest).max() < .2 and np.abs(a - b).max() > .001      # it moves, mildly, and by seed
    assert np.array_equal(a, vary.moved(found, 7, rest, gain=gain))               # the same seed, the same shape
    # a mirrored pair moves as a mirror image
    axis, centre = found.mirror, .5 * (2 * found.origin[found.mirror] + (found.size[found.mirror] - 1) / found.resolution)
    mirrored = rest.copy()
    mirrored[:, axis] = 2 * centre - mirrored[:, axis]
    back = vary.moved(found, 7, mirrored, gain=gain).astype(float)
    back[:, axis] = 2 * centre - back[:, axis]
    assert np.abs(back - a).mean() < .002


def test_the_packed_runtime_is_up_to_date():
    node = shutil.which("node")
    if not node or not (REPO / "node_modules" / "esbuild").exists():
        pytest.skip("node and esbuild are needed to check page.min.js")
    r = subprocess.run([node, "tools/build-codegen.mjs", "--check"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# ---------------------------------------------------------------- the server's job and the HTTP API
@pytest.fixture()
def client(tmp_path):
    from fastapi.testclient import TestClient

    from emesh.server import create_app

    settings = config.Settings(models_dir=tmp_path / "models", outputs_dir=tmp_path / "out", port=0,
                               project_roots=[tmp_path / "none"], blender=tmp_path / "no-blender.exe")
    with TestClient(create_app(settings, engine="mock", bridge=False)) as c:
        yield c


def test_api_converts_a_model_and_reseeds_it(client):
    with open(PICTURE, "rb") as f:
        r = client.post("/api/models", files={"file": ("figure.png", f, "image/png")}, data={"name": "Figure"})
    mid = r.json()["id"]
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] == "done")
    assert client.post(f"/api/models/{mid}/code", json={"tier": "huge"}).status_code == 400
    assert client.post("/api/models/nope/code", json={}).status_code == 404

    r = client.post(f"/api/models/{mid}/code", json={"tier": "low", "seed": 5})
    assert r.status_code == 200, r.text
    assert r.json()["queued"] is True and r.json()["task"] == "code"
    assert client.post(f"/api/models/{mid}/code", json={"tier": "low"}).status_code == 409    # busy
    assert _wait(lambda: client.get(f"/api/models/{mid}").json()["state"] in ("done", "failed"))
    m = client.get(f"/api/models/{mid}").json()
    assert m["state"] == "done", m["error"]
    assert m["files"]["code_low"] == "code/low.html" and m["files"]["code_low_report"] == "code/low.json"
    done = m["result"]["code"]
    assert done["last"] == "low" and done["low"]["seed"] == 5 and done["low"]["varies"] is True
    assert done["low"]["bytes"] == m["sizes"]["code_low"] <= 100_000 and done["low"]["parts"] >= 1
    page = client.get(m["urls"]["code_low"])
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert emit.read_fit(page.text)[0]["seed"] == 5
    saved = client.get(m["urls"]["code_low"] + "?download=1")
    assert "figure-code-low.html" in saved.headers["content-disposition"]
    assert json.loads(client.get(m["urls"]["code_low_report"]).text)["tier"] == "low"

    # only the seed changes: answered at once, no new fit, the same streams
    r = client.post(f"/api/models/{mid}/code", json={"tier": "low", "seed": 0})
    assert r.status_code == 200 and r.json()["queued"] is False and r.json()["state"] == "done"
    again = client.get(m["urls"]["code_low"]).text
    assert "seed" not in emit.read_fit(again)[0] and emit.read_fit(again)[1] == emit.read_fit(page.text)[1]
    assert client.get(f"/api/models/{mid}").json()["result"]["code"]["low"]["seed"] == 0


def test_a_failed_conversion_keeps_the_last_good_program(tmp_path):
    store = JobStore(tmp_path / "jobs")
    m = store.new_model("Broken", {})
    (m.path / "model.glb").write_bytes(b"not a model")
    (m.path / "code").mkdir()
    (m.path / "code" / "low.html").write_text("the last good one", encoding="utf-8")
    m.files.update(glb="model.glb", code_low="code/low.html")
    with pytest.raises(RuntimeError, match="Converting to code failed"):
        code_job.Runner().task(m, {"tier": "low", "seed": 0}, lambda p, words: None)
    assert (m.path / "code" / "low.html").read_text(encoding="utf-8") == "the last good one"
    assert not list((m.path / "code").glob("*.new*"))


# ---------------------------------------------------------------- the tab's mailbox
def test_tab_mailbox_converts_and_reseeds(tmp_path, low):
    project = tmp_path / "MyGame"
    tab = project / ".evani" / "tabs" / "emesh"
    (tab / "requests").mkdir(parents=True)
    store = JobStore(tmp_path / "jobs")
    asked = []

    def fake_code(m, opts, progress):
        asked.append(opts)
        return {"high": {"bytes": 1}, "last": "high"}

    gpu_queue = TaskQueue(store, {"rig": lambda m, o, p: {}})
    cpu_queue = TaskQueue(store, {"code": fake_code}, name="emesh-cpu-queue")
    bridge = TabBridge(store, gpu_queue, [tmp_path], lambda: {"version": "test"}, anim_queue=cpu_queue)
    m = store.new_model("Mannequin", {}, base_dir=tab / "models")
    shutil.copyfile(MANNEQUIN, m.path / "model.glb")
    shutil.copyfile(PICTURE, m.path / m.input)
    (m.path / "code").mkdir()
    shutil.copyfile(low[0], m.path / "code" / "low.html")
    m.files.update(input=m.input, glb="model.glb", code_low="code/low.html")
    m.state = "done"
    store.save(m)

    def send(name):
        shutil.copyfile(PICTURE, tab / "requests" / name)
        bridge.tick(now=time.time() + 10)
        return json.loads((tab / "status.json").read_text(encoding="utf-8"))

    # this tier is already there: only its seed changes, at once
    status = send(f"rcode1~code~j={m.id}~t=low~s=42.png")
    assert status["requests"]["rcode1"] == {**status["requests"]["rcode1"], "ok": True, "queued": False, "cmd": "code"}
    assert emit.read_fit((m.path / "code" / "low.html").read_text(encoding="utf-8"))[0]["seed"] == 42
    entry, = status["models"]
    assert entry["files"]["code_low"]["path"].endswith(f"models/{m.id}/code/low.html")
    assert entry["result"]["code"]["low"]["seed"] == 42 and not asked

    # another tier is a job on the CPU queue
    status = send(f"rcode2~code~j={m.id}~t=high~s=3.png")
    assert status["requests"]["rcode2"]["ok"] is True and status["requests"]["rcode2"]["queued"] is True
    assert _wait(lambda: m.state == "done" and bool(asked))
    assert asked == [{"tier": "high", "seed": 3}] and m.result["code"]["last"] == "high"

    # r=1 fits a tier again even though it is there; a wrong tier and a stranger's model are refused
    send(f"rcode3~code~j={m.id}~t=low~s=1~r=1.png")
    assert _wait(lambda: len(asked) == 2) and asked[1] == {"tier": "low", "seed": 1}
    assert _wait(lambda: m.state == "done")
    status = send(f"rcode4~code~j={m.id}~t=best~s=1.png")
    assert status["requests"]["rcode4"]["ok"] is False and "low, standard or high" in status["requests"]["rcode4"]["error"]
    status = send("rcode5~code~j=20261204-120000-abcdef~t=low.png")
    assert status["requests"]["rcode5"]["ok"] is False
