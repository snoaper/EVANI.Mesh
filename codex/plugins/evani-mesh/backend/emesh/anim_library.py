"""User-supplied local animation library, separate from the public biped templates.

- library(): the clips there are, with names and categories, for the page's library list.
- add_clips(): retargets picked clips onto one model (Blender, retarget.py), cached per model in <model>/anims/,
  then writes <model>/animated_library.glb: the model's own animated GLB (presets kept) plus the picked clips.
  The model's own files (model.glb, rigged.glb, rigged.fbx) are never changed.
"""
from __future__ import annotations

import json
import math
import re
import struct
import time
from pathlib import Path

from . import config, export

CATEGORY_WORDS = {
    "WalkAndRun": "Walk and run",
    "Fighting": "Fighting",
    "BodyMovements": "Jumps, climbing and moves",
    "DailyActions": "Everyday",
    "Dancing": "Dancing",
}
CATEGORY_ORDER = ["WalkAndRun", "Fighting", "BodyMovements", "DailyActions", "Dancing"]
LIB_GLB = "animated_library.glb"
LIB_FBX = "animated_library.fbx"
CLIP_KIND = re.compile(r"^clip(\d{1,5})$")
PRESETS = {"Idle", "Walk", "Wave", "Jump"}

_cache: dict = {"key": None, "data": None}
_listing = {}


def _words(camel: str) -> str:
    """'AttackingwithWeapon' -> 'Attacking with weapon'."""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", camel or "")
    s = re.sub(r"(?i)with", " with ", s) if "with" in s and " with " not in s else s
    s = " ".join(s.split())
    return s[:1].upper() + s[1:].lower() if s else ""


QUAD_MANIFEST = "manifest_quadruped.json"  # Meshy's four-legged clips (tools/meshy/download_quad.mjs)


def _stat_key(path: Path):
    try:
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def manifest(settings: config.Settings) -> dict:
    """Every library clip: the two-legged ones (manifest.json) and, when downloaded, the four-legged ones
    (manifest_quadruped.json). Each clip says which skeleton it is for: rig "biped" or "quadruped"."""
    path = settings.anim_library / "manifest.json"
    qpath = settings.anim_library / QUAD_MANIFEST
    key = (_stat_key(path), _stat_key(qpath))
    if key == (None, None):
        return {"clips": []}
    if _cache["key"] != key:
        data = json.loads(path.read_text(encoding="utf-8")) if key[0] else {"clips": []}
        for c in data.get("clips", []):
            c.setdefault("rig", "biped")
        if key[1]:
            q = json.loads(qpath.read_text(encoding="utf-8"))
            for c in q.get("clips", []):
                c["rig"] = "quadruped"
            data = {**data, "clips": data.get("clips", []) + q.get("clips", []), "quadruped": {
                k: v for k, v in q.items() if k != "clips"}}
        _cache["data"] = data
        _cache["key"] = key
    return _cache["data"]


def rig_of(m) -> str:
    """Which skeleton a rigged model has: "quadruped" for four-legged animals, else "biped"."""
    return ((getattr(m, "result", None) or {}).get("rig") or {}).get("kind") or "biped"


def library(settings: config.Settings) -> dict:
    """The clips ready to use: [{id, name, cat, catName, group, dur}], sorted by category, then name."""
    man = manifest(settings)
    # Health polling should not stat hundreds of local files every few seconds.
    # The source file is separately verified each time a template is applied.
    now=time.monotonic()
    if _listing.get("manifest") is man and now-_listing["time"]<25:
        return _listing["data"]
    clips = []
    for c in man.get("clips", []):
        if c.get("status") != "done" or not c.get("file"):
            continue
        if not _valid_clip(settings, c):
            continue
        clips.append({
            "id": c["action_id"], "name": " ".join(str(c.get("name", "")).split()).rstrip("."),
            "cat": c.get("category", ""), "catName": CATEGORY_WORDS.get(c.get("category"), _words(c.get("category", ""))),
            "group": _words(c.get("sub_category", "")), "dur": c.get("duration"), "rig": c.get("rig", "biped"),
        })
    # Meshy reuses a few names for different clips: the later ones (by id) get " 2", " 3", so every name is unique.
    seen: dict[str, int] = {}
    for c in sorted(clips, key=lambda c: c["id"]):
        n = seen.get(c["name"].lower(), 0) + 1
        seen[c["name"].lower()] = n
        if n > 1:
            c["name"] = f"{c['name']} {n}"
    order = {k: i for i, k in enumerate(CATEGORY_ORDER)}
    clips.sort(key=lambda c: (c["rig"] != "biped", order.get(c["cat"], 99), c["cat"], c["name"].lower()))
    cats = []
    for c in clips:
        if not cats or cats[-1]["cat"] != c["cat"] or cats[-1]["rig"] != c["rig"]:
            cats.append({"cat": c["cat"], "name": c["catName"], "count": 0, "rig": c["rig"]})
        cats[-1]["count"] += 1
    rigs = {r: sum(1 for c in clips if c["rig"] == r) for r in ("biped", "quadruped")}
    result={"source": "Local animation library", "clips": clips, "categories": cats,
            "total": len(man.get("clips", [])), "ready": len(clips), "ready_by_rig": rigs}
    _listing.update(manifest=man,time=now,data=result)
    return result


def _valid_clip(settings, clip):
    source = (settings.anim_library / clip["file"]).resolve()
    return (source.is_file() and source.suffix.lower() == ".glb"
            and source.is_relative_to(settings.anim_library.resolve())
            and isinstance(clip.get("action_id"), int) and 0 <= clip["action_id"] <= 99999
            and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", clip.get("key", "")) is not None)


def find_clip(settings: config.Settings, action_id: int) -> dict | None:
    for c in manifest(settings).get("clips", []):
        if c.get("action_id") == action_id and c.get("status") == "done" and _valid_clip(settings, c):
            return c
    return None


def clip_name(c: dict, taken: set[str]) -> str:
    """The clip's name in the animated file: its library name, made unique (a preset may share it)."""
    base = " ".join(str(c.get("name") or c.get("key") or f"Clip {c.get('action_id')}").split()).rstrip(".")
    name = base if base not in taken else f"{base} (library)"
    i = 2
    while name in taken:
        name = f"{base} ({i})"
        i += 1
    taken.add(name)
    return name


def picked(m) -> list[int]:
    """The library clips picked for this model, in the order they were picked."""
    out = []
    for kind in m.files:
        hit = CLIP_KIND.match(kind)
        if hit:
            out.append(int(hit.group(1)))
    return out


def add_clips(settings: config.Settings, m, add: list[int], remove: list[int], progress) -> dict:
    if "rigged" not in m.files:
        raise RuntimeError("Rig the model first.")
    rigged = (m.path / (m.files.get("edited") or m.files["rigged"])).resolve()
    folder = m.path / "anims"
    folder.mkdir(exist_ok=True)
    for aid in remove:
        m.files.pop(f"clip{aid}", None)

    todo, ready, reports = [], [], {}
    kind = rig_of(m)
    for aid in add:
        c = find_clip(settings, aid)
        if not c:
            raise RuntimeError("That animation is not in the library.")
        if c.get("rig", "biped") != kind:
            raise RuntimeError(f"{c.get('name', 'That animation')} is for "
                               f"{'four-legged animals' if c.get('rig') == 'quadruped' else 'two-legged characters'}, "
                               f"and this model is {'a four-legged animal' if kind == 'quadruped' else 'a two-legged character'}.")
        if kind == "quadruped":
            raise RuntimeError("Four-legged animals use the built-in gaits. Library retargeting is for bipeds.")
        out = folder / f"{aid:04d}_{c['key']}.glb"
        rep = folder / f"{aid:04d}_{c['key']}.json"
        fresh = out.exists() and rep.exists() and out.stat().st_mtime >= rigged.stat().st_mtime
        (ready if fresh else todo).append((aid, c, out, rep))
    if todo:
        log = settings.outputs_dir / "logs" / "blender.log"
        jobs = [{"clip": str((settings.anim_library / c["file"]).resolve()), "out": str(out.resolve()),
                 "report": str(rep.resolve()), "name": c["name"]} for aid, c, out, rep in todo]
        jobs_file = folder / "jobs.json"
        jobs_file.write_text(json.dumps(jobs, indent=1), encoding="utf-8")
        names = ", ".join(c["name"] for _, c, _, _ in todo[:3]) + (" …" if len(todo) > 3 else "")
        progress(0.15, f"Fitting {names} to this character")
        export.run_blender(settings.blender, "retarget.py", ["--target", rigged, "--jobs", jobs_file], log,
                           timeout=300 + 120 * len(todo))
    for aid, c, out, rep in todo + ready:
        r = json.loads(rep.read_text(encoding="utf-8")) if rep.exists() else {"error": "no report"}
        if r.get("error") or not out.exists():
            raise RuntimeError(f"{c['name']} could not be fitted to this character: {r.get('error', 'no file')}")
        reports[c["name"]] = r
        m.files[f"clip{aid}"] = f"anims/{out.name}"

    progress(0.85, "Adding the animations to the downloads")
    rebuild(settings, m)
    return {"added": [find_clip(settings, a)["name"] for a in add], "removed": remove, "clips": picked(m),
            "reports": reports}


def rebuild(settings: config.Settings, m) -> None:
    """animated_library.glb = the model's animated GLB + every picked clip; gone when none are picked."""
    ids = picked(m)
    m.files.pop("riglibfbx", None)  # made again from the new file when asked for
    if not ids:
        m.files.pop("riglib", None)
        return
    rigged = m.path / (m.files.get("edited") or m.files["rigged"])
    names = {c["id"]: c["name"] for c in library(settings)["clips"]}  # the same unique names the page shows
    clips = []
    for aid in ids:
        c = dict(find_clip(settings, aid) or {"action_id": aid})
        c["name"] = names.get(aid, c.get("name") or f"Clip {aid}")
        clips.append((c, m.path / m.files[f"clip{aid}"]))
    merge(rigged, clips, m.path / LIB_GLB)
    m.files["riglib"] = LIB_GLB


# ---------------------------------------------------------------- GLB merge
def _read(path: Path):
    from .colour_match import _read_glb
    return _read_glb(path)


def _write(path: Path, doc: dict, binary: bytes) -> None:
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    binary += b"\x00" * (-len(binary) % 4)
    total = 12 + 8 + len(js) + 8 + len(binary)
    out = (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
           + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(out)
    tmp.replace(path)


def _rest(node: dict) -> tuple:
    return (node.get("translation", [0, 0, 0]), node.get("rotation", [0, 0, 0, 1]), node.get("scale", [1, 1, 1]))


def merge(rigged: Path, clips: list[tuple[dict, Path]], out: Path) -> dict:
    """Append each clip file's animation to a copy of the rigged GLB, matching bones by name.
    A clip made for another skeleton (bones at other rest places) is refused rather than played wrong."""
    doc, binary = _read(rigged)
    binary = bytearray(binary)
    by_name = {n.get("name"): i for i, n in enumerate(doc["nodes"])}
    taken = {a.get("name") for a in doc.get("animations", [])}
    doc.setdefault("animations", [])
    for c, path in clips:
        cdoc, cbin = _read(path)
        if not cdoc.get("animations"):
            raise RuntimeError(f"{c.get('name')}: the fitted clip has no animation")
        anim = cdoc["animations"][0]
        samplers, channels = [], []
        acc_map: dict[int, int] = {}

        def copy_accessor(i: int) -> int:
            if i in acc_map:
                return acc_map[i]
            a = dict(cdoc["accessors"][i])
            v = cdoc["bufferViews"][a["bufferView"]]
            o = v.get("byteOffset", 0)
            data = bytes(cbin[o:o + v["byteLength"]])
            while len(binary) % 4:
                binary.append(0)
            view = {"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)}
            binary.extend(data)
            doc["bufferViews"].append(view)
            a["bufferView"] = len(doc["bufferViews"]) - 1
            doc["accessors"].append(a)
            acc_map[i] = len(doc["accessors"]) - 1
            return acc_map[i]

        for ch in anim["channels"]:
            src_node = cdoc["nodes"][ch["target"]["node"]]
            name = src_node.get("name")
            if name not in by_name:
                continue
            dst = doc["nodes"][by_name[name]]
            for x, y in zip(_rest(src_node), _rest(dst)):
                if any(math.isfinite(p) and abs(p - q) > 2e-3 for p, q in zip(x, y)):
                    raise RuntimeError(f"{c.get('name')}: made for a different skeleton (bone {name}); fit it again")
            s = anim["samplers"][ch["sampler"]]
            samplers.append({"input": copy_accessor(s["input"]), "output": copy_accessor(s["output"]),
                             "interpolation": s.get("interpolation", "LINEAR")})
            channels.append({"sampler": len(samplers) - 1, "target": {"node": by_name[name], "path": ch["target"]["path"]}})
        if not channels:
            raise RuntimeError(f"{c.get('name')}: no bone of this character is moved by it")
        doc["animations"].append({"name": clip_name(c, taken), "channels": channels, "samplers": samplers})
    doc["buffers"][0]["byteLength"] = len(binary) + (-len(binary) % 4)
    _write(out, doc, bytes(binary))
    return {"animations": [a["name"] for a in doc["animations"]]}
