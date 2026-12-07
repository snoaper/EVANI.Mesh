"""Animation library: list and names, the tab's anim request, and the GLB merge (no Blender needed).

pytest tests/test_anim_library.py      (or: python tests/test_anim_library.py)
"""
import json
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from emesh import anim_library as A  # noqa: E402
from emesh.tab_bridge import parse_request  # noqa: E402


class _S:  # just the settings fields the library reads
    def __init__(self, folder: Path):
        self.anim_library = folder


def _glb(path: Path, nodes: list, animations: list | None = None, data: bytes = b"") -> None:
    doc = {"asset": {"version": "2.0"}, "nodes": nodes, "scenes": [{"nodes": [0]}], "scene": 0,
           "buffers": [{"byteLength": len(data)}], "bufferViews": [], "accessors": []}
    if animations:
        doc.update(animations)
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    data += b"\0" * (-len(data) % 4)
    out = struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(data)) + struct.pack("<I4s", len(js), b"JSON") + js
    out += struct.pack("<I4s", len(data), b"BIN\0") + data
    path.write_bytes(out)


def _clip_glb(path: Path, hips_rest=(0, 0, 0)):
    times = struct.pack("<2f", 0.0, 1.0)
    rots = struct.pack("<8f", 0, 0, 0, 1, 0, 0.7071, 0, 0.7071)
    extra = {
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 8}, {"buffer": 0, "byteOffset": 8, "byteLength": 32}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2, "type": "SCALAR", "min": [0], "max": [1]},
                      {"bufferView": 1, "componentType": 5126, "count": 2, "type": "VEC4"}],
        "animations": [{"name": "Wave", "samplers": [{"input": 0, "output": 1}],
                        "channels": [{"sampler": 0, "target": {"node": 1, "path": "rotation"}}]}],
    }
    _glb(path, [{"name": "Armature", "children": [1]}, {"name": "Hips", "translation": list(hips_rest)}], extra, times + rots)


def test_library_lists_done_clips_with_unique_names():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "clips").mkdir()
        for f in ("a.glb", "b.glb", "c.glb"):
            (d / "clips" / f).write_bytes(b"x")
        man = {"clips": [
            {"action_id": 5, "name": "BackLeft Run", "category": "WalkAndRun", "sub_category": "Running", "status": "done", "file": "clips/a.glb", "duration": 0.8},
            {"action_id": 606, "name": "BackLeft Run", "category": "WalkAndRun", "sub_category": "Running", "status": "done", "file": "clips/b.glb"},
            {"action_id": 92, "name": "Double Combo Attack", "category": "Fighting", "sub_category": "AttackingwithWeapon", "status": "done", "file": "clips/c.glb"},
            {"action_id": 7, "name": "Not yet", "category": "Dancing", "status": "todo"},
        ]}
        (d / "manifest.json").write_text(json.dumps(man))
        lib = A.library(_S(d))
        names = {c["id"]: c["name"] for c in lib["clips"]}
        assert names == {5: "BackLeft Run", 606: "BackLeft Run 2", 92: "Double Combo Attack"}
        assert [c["cat"] for c in lib["categories"]] == ["WalkAndRun", "Fighting"]
        assert lib["ready"] == 3 and lib["total"] == 4
        fight = next(c for c in lib["clips"] if c["id"] == 92)
        assert fight["group"] == "Attacking with weapon" and fight["catName"] == "Fighting"


def test_clip_names_never_clash_with_presets():
    taken = {"Idle", "Walk", "Wave", "Jump"}
    assert A.clip_name({"name": "Idle"}, taken) == "Idle (library)"
    assert A.clip_name({"name": "Idle"}, taken) == "Idle (2)"
    assert A.clip_name({"name": "Run Fast"}, taken) == "Run Fast"


def test_tab_anim_request_parses():
    r = parse_request("rabc123~anim~j=20261204-123102-4df4ef~a=30.16.44~r=.png")
    assert r["cmd"] == "anim" and r["params"]["a"] == "30.16.44" and r["params"]["r"] == ""


def test_merge_appends_clip_by_bone_name_and_refuses_other_skeletons():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        _glb(d / "rigged.glb", [{"name": "Armature", "children": [1]}, {"name": "Hips"}])
        _clip_glb(d / "clip.glb")
        out = A.merge(d / "rigged.glb", [({"name": "Big Wave Hello"}, d / "clip.glb")], d / "lib.glb")
        assert out["animations"] == ["Big Wave Hello"]
        from emesh.colour_match import _read_glb
        doc, binary = _read_glb(d / "lib.glb")
        ch = doc["animations"][0]["channels"][0]
        assert doc["nodes"][ch["target"]["node"]]["name"] == "Hips"
        acc = doc["accessors"][doc["animations"][0]["samplers"][0]["output"]]
        view = doc["bufferViews"][acc["bufferView"]]
        assert struct.unpack_from("<4f", binary, view["byteOffset"] + 16) == struct.unpack("<4f", struct.pack("<4f", 0, 0.7071, 0, 0.7071))
        # a clip made for a skeleton with its hips elsewhere is refused, not played wrong
        _clip_glb(d / "other.glb", hips_rest=(0, 0.5, 0))
        try:
            A.merge(d / "rigged.glb", [({"name": "X"}, d / "other.glb")], d / "lib2.glb")
            raise AssertionError("merge should refuse another skeleton")
        except RuntimeError as e:
            assert "different skeleton" in str(e)



def test_four_legged_clips_are_tagged_and_never_fitted_to_the_wrong_skeleton():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "clips").mkdir()
        (root / "clips_quadruped").mkdir()
        (root / "clips" / "0000_Idle.glb").write_bytes(b"x")
        (root / "clips_quadruped" / "1174_Walk.glb").write_bytes(b"x")
        (root / "manifest.json").write_text(json.dumps({"clips": [
            {"action_id": 0, "name": "Idle", "key": "Idle", "category": "DailyActions", "sub_category": "Idle",
             "status": "done", "file": "clips/0000_Idle.glb", "duration": 4.0}]}), encoding="utf-8")
        (root / A.QUAD_MANIFEST).write_text(json.dumps({"stopped": {"reason": "credit floor"}, "clips": [
            {"action_id": 1174, "name": "Horse-Walk", "key": "Walk", "category": "horse", "sub_category": "Walk",
             "status": "done", "file": "clips_quadruped/1174_Walk.glb", "duration": 1.0},
            {"action_id": 1152, "name": "Horse-Canter", "key": "Canter", "category": "horse", "sub_category": "Canter",
             "status": "todo"}]}), encoding="utf-8")
        A._cache["key"] = None
        s = _S(root)
        lib = A.library(s)
        rigs = {c["id"]: c["rig"] for c in lib["clips"]}
        assert rigs == {0: "biped", 1174: "quadruped"}
        assert lib["ready_by_rig"] == {"biped": 1, "quadruped": 1}
        assert {c["rig"] for c in lib["categories"]} == {"biped", "quadruped"}
        assert A.manifest(s)["quadruped"]["stopped"]["reason"] == "credit floor"

        class M:
            def __init__(self, kind):
                self.result = {"rig": {"kind": kind}} if kind else {}
                self.files = {"rigged": "rigged.glb"}
                self.path = root
        assert A.rig_of(M(None)) == "biped" and A.rig_of(M("quadruped")) == "quadruped"
        for kind, aid, words in (("quadruped", 0, "two-legged"), ("biped", 1174, "four-legged"),
                                 ("quadruped", 1174, "can't be fitted yet")):
            try:
                A.add_clips(s, M(kind), [aid], [], lambda p, st: None)
            except RuntimeError as e:
                assert words in str(e), (kind, aid, str(e))
            else:
                raise AssertionError("a clip was fitted to the wrong skeleton")
        A._cache["key"] = None

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
