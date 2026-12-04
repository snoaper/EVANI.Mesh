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
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def glb_info(path: str | Path) -> dict:
    """Reads a GLB's JSON chunk: counts of meshes, materials, textures, skins and animations."""
    data = Path(path).read_bytes()
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError("not a valid glTF 2.0 binary file")
    chunk_len, chunk_type = struct.unpack_from("<I4s", data, 12)
    if chunk_type != b"JSON":
        raise ValueError("first chunk is not JSON")
    gltf = json.loads(data[20:20 + chunk_len])
    mats = gltf.get("materials", [])
    return {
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
        for name, blob in assets.items():
            zf.writestr(name, blob)
    return out_zip


def run_blender(blender: Path, script: str, args: list[str], log: Path, timeout: int = 1800) -> None:
    if not Path(blender).exists():
        raise RuntimeError("Blender is not installed for E.Mesh; run 'emesh setup' to add it.")
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(blender), "-b", "--factory-startup", "-noaudio", "--python-exit-code", "3",
           "-P", str(BLENDER_SCRIPTS / script), "--", *[str(a) for a in args]]
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    with open(log, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n$ " + " ".join(cmd) + "\n")
        f.flush()
        proc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout, env=env,
                              creationflags=BELOW_NORMAL | NO_WINDOW)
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
