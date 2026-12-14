"""Blender (headless), rigging pass 1: a flat front picture of the model for the pose finder.

blender -b --factory-startup -P rig_render.py -- --in model.glb --out front.png --meta front.json [--size 768]

The model faces -Y after glTF import (glTF's front is +Z). An orthographic camera looks along +Y, so a
picture pixel maps straight back to world X (left-right) and Z (up). Workbench render: no Cycles.

meta also says whether the model stands on four legs (quad_geom.quadruped_probe: four feet in front and hind
pairs, legs free of the body up to a belly line). With --side, a four-legged model also gets a picture from its left
side (camera looking along -X, so a pixel maps to world Y and Z), for drawing its skeleton on.
"""
import argparse
import json
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quad_geom  # noqa: E402


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--size", type=int, default=768)
    ap.add_argument("--side", default=None, help="side picture for a four-legged model")
    a = ap.parse_args(argv)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=a.src)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not meshes:
        raise SystemExit("no mesh in the model")
    lo = Vector((1e9, 1e9, 1e9))
    hi = Vector((-1e9, -1e9, -1e9))
    for o in meshes:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            lo = Vector((min(lo[i], w[i]) for i in range(3)))
            hi = Vector((max(hi[i], w[i]) for i in range(3)))
    size = hi - lo
    center = (lo + hi) / 2
    ortho = max(size.x, size.z) * 1.08

    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("front")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = ortho
    cam_data.clip_start = 0.001
    cam_data.clip_end = size.y * 10 + 100
    cam = bpy.data.objects.new("front", cam_data)
    scene.collection.objects.link(cam)
    cam.location = (center.x, lo.y - size.y * 2 - 1.0, center.z)
    cam.rotation_euler = (1.5707963, 0.0, 0.0)  # looks along +Y
    scene.camera = cam

    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "FLAT"
    scene.display.shading.color_type = "TEXTURE"
    scene.render.film_transparent = True
    scene.render.resolution_x = a.size
    scene.render.resolution_y = a.size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "Standard"
    scene.render.filepath = a.out
    bpy.ops.render.render(write_still=True)

    meta = {"size": a.size, "ortho_scale": ortho, "center_x": center.x, "center_z": center.z,
            "bbox_min": list(lo), "bbox_max": list(hi)}
    try:
        V, F, base = [], [], 0
        for o in meshes:
            me = o.data
            n = len(me.vertices)
            co = np.empty(n * 3)
            me.vertices.foreach_get("co", co)
            M = np.array(o.matrix_world)
            V.append(co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])
            me.calc_loop_triangles()
            t = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
            me.loop_triangles.foreach_get("vertices", t)
            F.append(t.reshape(-1, 3) + base)
            base += n
        meta["quadruped"] = quad_geom.quadruped_probe(np.concatenate(V), np.concatenate(F))
    except Exception as e:  # noqa: BLE001  the check must never stop the front picture
        meta["quadruped"] = {"quadruped": False, "reason": f"check failed: {e}"[:200]}
    if a.side and meta["quadruped"].get("quadruped"):
        side_ortho = max(size.y, size.z) * 1.08
        cam_data.ortho_scale = side_ortho
        cam.location = (hi.x + size.x * 2 + 1.0, center.y, center.z)
        cam.rotation_euler = (1.5707963, 0.0, 1.5707963)  # looks along -X from the left side: picture right is world +Y (head on the left)
        cam_data.clip_end = size.x * 10 + 100
        scene.render.filepath = a.side
        bpy.ops.render.render(write_still=True)
        meta["side"] = {"ortho_scale": side_ortho, "center_y": center.y, "center_z": center.z}
    with open(a.meta, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    print("rig_render: wrote", a.out)


main()
