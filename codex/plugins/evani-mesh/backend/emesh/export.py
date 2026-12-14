"""Exports: OBJ (with its material and textures, zipped) and FBX (through Blender), and GLB checks."""
from __future__ import annotations

import io
import json
import os
import struct
import subprocess
import zipfile
from pathlib import Path

BLENDER_SCRIPTS = Path(__file__).with_name("blender")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def inspect_glb(data: bytes) -> dict:
    """Keep imports self-contained before handing them to the viewer, Blender or trimesh."""
    if len(data) < 28:
        raise ValueError("This file is too short to be a GLB.")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError("not a valid glTF 2.0 binary file")
    chunk_len, chunk_type = struct.unpack_from("<I4s", data, 12)
    if chunk_type != b"JSON" or chunk_len > 16 * 1024**2 or chunk_len % 4:
        raise ValueError("Invalid GLB JSON chunk.")
    off = 20 + chunk_len
    if off + 8 > length:
        raise ValueError("Missing embedded mesh data.")
    bin_size, kind = struct.unpack_from("<I4s", data, off)
    if kind != b"BIN\0" or off + 8 + bin_size != length:
        raise ValueError("GLB must contain one embedded binary chunk.")
    gltf = json.loads(data[20:20 + chunk_len])
    if gltf["asset"]["version"] != "2.0" or not gltf.get("meshes"):
        raise ValueError("Use a glTF 2.0 binary with at least one mesh.")
    def embedded(obj):
        if isinstance(obj, dict):
            if "uri" in obj:
                raise ValueError("Embed all textures and buffers in the GLB before importing it.")
            for value in obj.values():
                embedded(value)
        elif isinstance(obj, list):
            for value in obj:
                embedded(value)
    embedded(gltf)
    buffers = gltf.get("buffers", [])
    if len(buffers) != 1 or not 0 <= bin_size - buffers[0]["byteLength"] <= 3:
        raise ValueError("Invalid GLB buffer size.")
    for view in gltf.get("bufferViews", []):
        start = view.get("byteOffset", 0)
        if view.get("buffer") != 0 or start < 0 or not 0 < view["byteLength"] <= bin_size - start:
            raise ValueError("Invalid GLB buffer view.")
    components = {"SCALAR":1, "VEC2":2, "VEC3":3, "VEC4":4, "MAT2":4, "MAT3":9, "MAT4":16}
    sizes = {5120:1, 5121:1, 5122:2, 5123:2, 5125:4, 5126:4}
    for a in gltf.get("accessors", []):
        if type(a["count"]) is not int or not 0 < a["count"] <= 16_000_000:
            raise ValueError("Invalid or oversized GLB accessor.")
        if "bufferView" in a:
            view = gltf["bufferViews"][a["bufferView"]]
            row = sizes[a["componentType"]] * components[a["type"]]
            stride = view.get("byteStride", row)
            offset = a.get("byteOffset", 0)
            if (not row <= stride <= 252 or offset < 0 or
                    offset + (a["count"] - 1) * stride + row > view["byteLength"]):
                raise ValueError("Accessor extends outside its GLB buffer view.")
    unsupported = {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu"}
    if unsupported.intersection(gltf.get("extensionsRequired", [])):
        raise ValueError("Export a GLB without Draco, meshopt or KTX2 compression.")
    primitives = [p for mesh in gltf["meshes"] for p in mesh["primitives"]]
    verts = tris = 0
    for p in primitives:
        n = gltf["accessors"][p["attributes"]["POSITION"]]["count"]
        verts += n
        count = gltf["accessors"][p["indices"]]["count"] if "indices" in p else n
        mode = p.get("mode", 4)
        tris += count // 3 if mode == 4 else max(0, count - 2) if mode in (5, 6) else 0
    if not tris or tris > 5_000_000:
        raise ValueError("Use a nonempty mesh with at most five million triangles.")
    mats = gltf.get("materials", [])
    return {
        "vertices": verts,
        "triangles": tris,
        "bytes": len(data),
        "meshes": len(gltf.get("meshes", [])),
        "materials": len(mats),
        "textures": len(gltf.get("textures", [])),
        "images": len(gltf.get("images", [])),
        "skins": len(gltf.get("skins", [])),
        "joints": sum(len(s.get("joints", [])) for s in gltf.get("skins", [])),
        "animations": [a.get("name", f"anim{i}") for i, a in enumerate(gltf.get("animations", []))],
        "pbr": any("pbrMetallicRoughness" in m for m in mats),
        "has_base_color_texture": any("baseColorTexture" in m.get("pbrMetallicRoughness", {}) for m in mats),
        "has_metal_rough_texture": any("metallicRoughnessTexture" in m.get("pbrMetallicRoughness", {}) for m in mats),
        "has_normal_texture": any("normalTexture" in m for m in mats),
    }


def glb_info(path: str | Path) -> dict:
    return inspect_glb(Path(path).read_bytes())


def normalize_rig(path: Path) -> dict:
    """Blender nests the skin under a static identity Armature.

    glTF applies joint transforms directly to the skin. Put it at scene root
    for viewers that also inherit its parent transform. Only touch our own
    single-scene exports, never imported assets or animated parents.
    """
    from .colour_match import _read_glb, _write_glb
    doc, binary = _read_glb(path)
    if len(doc.get("scenes", [])) == 1:
        nodes = doc["nodes"]
        roots = doc["scenes"][0]["nodes"]
        animated = {ch["target"].get("node") for a in doc.get("animations", []) for ch in a["channels"]}
        changed = False
        for root in list(roots):
            parent = nodes[root]
            if root in animated or any(k in parent for k in ("matrix", "scale", "translation", "rotation", "mesh")):
                continue
            for child in list(parent.get("children", [])):
                if "skin" in nodes[child] and "mesh" in nodes[child]:
                    roots.append(child)
                    parent["children"].remove(child)
                    changed = True
        if changed:
            _write_glb(path, doc, binary)
    return glb_info(path)


def mesh_stats(path: str | Path) -> dict:
    import trimesh
    scene = trimesh.load(str(path), force="scene")
    verts = sum(len(g.vertices) for g in scene.geometry.values())
    faces = sum(len(g.faces) for g in scene.geometry.values())
    textured = any(getattr(getattr(g.visual, "material", None), "baseColorTexture", None) is not None
                   for g in scene.geometry.values())
    return {"vertices": int(verts), "faces": int(faces), "textured": bool(textured),
            "extents": [round(float(x), 4) for x in scene.extents]}


def _emissive_png(glb: str | Path) -> bytes | None:
    """The GLB's emissive image, if it has one."""
    from .colour_match import _read_glb, _view
    doc, binary = _read_glb(Path(glb))
    for mat in doc.get("materials", []):
        et = mat.get("emissiveTexture")
        if et is not None:
            img = doc["images"][doc["textures"][et["index"]]["source"]]
            if "bufferView" in img:
                return _view(doc, binary, img["bufferView"])
    return None


def glb_to_obj_zip(glb: str | Path, out_zip: str | Path, base_name: str = "model") -> Path:
    import trimesh
    from trimesh.exchange.obj import export_obj

    scene = trimesh.load(str(glb), force="scene")
    meshes = list(scene.dump()) if hasattr(scene, "dump") else [scene]
    mesh = meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)
    obj_text, assets = export_obj(mesh, include_texture=True, return_texture=True, mtl_name=f"{base_name}.mtl")
    glow = _emissive_png(glb)
    if glow:  # the picture's lit parts (projection.py): an emissive map, as map_Ke
        assets = dict(assets)
        assets["emissive.png"] = glow
        for name in [n for n in assets if n.endswith(".mtl")]:
            text = assets[name].decode("utf-8") if isinstance(assets[name], bytes) else str(assets[name])
            assets[name] = (text.rstrip("\n") + "\nKe 1.000000 1.000000 1.000000\nmap_Ke emissive.png\n").encode("utf-8")
    out_zip = Path(out_zip)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{base_name}.obj", obj_text)
        for name, blob in (assets or {}).items():
            if Path(name).name != name or ":" in name or "\\" in name:
                raise ValueError("Invalid resource name in the OBJ archive.")
            zf.writestr(name, blob)
    return out_zip


def run_blender(blender: Path, script: str, args: list[str], log: Path, timeout: int = 1800) -> None:
    if not Path(blender).is_file():
        raise RuntimeError("Install Blender 4.5 LTS or set EVANI_MESH_BLENDER to its executable.")
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(blender), "-b", "--factory-startup", "--disable-autoexec", "-noaudio", "--python-exit-code", "3",
           "-P", str(BLENDER_SCRIPTS / script), "--", *[str(a) for a in args]]
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    with open(log, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n$ " + " ".join(cmd) + "\n")
        f.flush()
        proc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout, env=env,
                              creationflags=NO_WINDOW)
    if proc.returncode != 0:
        tail = log.read_text(encoding="utf-8", errors="replace")[-1200:]
        raise RuntimeError(f"Blender step '{script}' failed (exit {proc.returncode}). {tail.splitlines()[-1] if tail else ''}")


def glb_to_fbx(blender: Path, glb: str | Path, fbx: str | Path, log: Path) -> Path:
    run_blender(blender, "convert.py", ["--in", glb, "--out", fbx], log)
    if not Path(fbx).exists():
        raise RuntimeError("Blender did not write the FBX file")
    return Path(fbx)


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, blob in files.items():
            zf.writestr(name, blob)
    return buf.getvalue()
