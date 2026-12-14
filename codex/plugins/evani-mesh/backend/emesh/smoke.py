"""Run a real job from a bundled example. The report excludes private filenames and directory paths."""
from __future__ import annotations

import hashlib
import sys
import time
import zipfile

from . import __version__, config, export, tools


def finished(model):
    deadline = time.monotonic() + 7200
    while model["state"] in ("running", "queued"):
        print(model["stage"], f'{100 * model["progress"]:.0f}%', file=sys.stderr, flush=True)
        if time.monotonic() >= deadline:
            raise TimeoutError("The test is still running. Inspect the job " + model["id"] + " in History.")
        model = tools.call("evani_model", {"id": model["id"], "wait": 10})
    if model["state"] != "done":
        raise RuntimeError(model["error"] or model["stage"])
    return model


def test_workspace(gpu=False, rig=False, engine="auto"):
    assets = config.PLUGIN / "assets"
    if gpu:
        model = finished(tools.call("evani_generate", {
            "image": str(assets / "scout.png"), "name": "Scout · GPU test", "quality": "fast",
            "seed": 42, "texture_size": 1024, "engine": engine}))
    else:
        model = tools.call("evani_import", {"name": "Scout · import test", "path": str(assets / "scout.glb")})
    mid = model["id"]
    folder = config.load().jobs_dir / mid
    src = folder / model["files"]["glb"]
    info = export.glb_info(src)
    if not (info["triangles"] > 0 and info["has_base_color_texture"] and info["has_metal_rough_texture"]):
        raise RuntimeError("The test model is missing its mesh or its PBR textures.")
    report = {"version": __version__, "platform": config.host_target(), "model": mid,
              "generation": model["result"].get("generate"), "glb": info,
              "sha256": hashlib.sha256(src.read_bytes()).hexdigest()}
    model = finished(tools.call("evani_export", {"id":mid, "format":"obj"}))
    with zipfile.ZipFile(folder / model["files"]["obj"]) as z:
        if z.testzip() is not None or not {"model.obj","model.mtl"}.issubset(z.namelist()):
            raise RuntimeError("The OBJ export is incomplete.")
        report["obj_files"] = z.namelist()
    if rig:
        model = finished(tools.call("evani_rig", {"id":mid}))
        animated = export.glb_info(folder / model["files"]["rigged"])
        if not animated["joints"] or not set(animated["animations"]) >= {"Idle","Walk","Jump","Wave"}:
            raise RuntimeError("The animated GLB did not contain every expected clip.")
        report["rig"] = animated
        for fmt in ("fbx", "rigfbx"):
            model = finished(tools.call("evani_export", {"id":mid, "format":fmt}))
            target = folder / model["files"][fmt]
            with target.open("rb") as f:
                if not f.read(18).startswith(b"Kaydara FBX Binary"):
                    raise RuntimeError("Blender did not return a binary FBX.")
            report[fmt+"_bytes"] = target.stat().st_size
    return {"ok": True, **report}
