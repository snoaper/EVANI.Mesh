"""Blender (headless), rigging pass 1: a flat front picture of the model for the pose finder.

blender -b --factory-startup -P rig_render.py -- --in model.glb --out front.png --meta front.json [--size 768]

The model faces -Y after glTF import (glTF's front is +Z). An orthographic camera looks along +Y, so a
picture pixel maps straight back to world X (left-right) and Z (up). Workbench render: no Cycles.
"""
import argparse
import json
import sys

import bpy
from mathutils import Vector


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--size", type=int, default=768)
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
    with open(a.meta, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    print("rig_render: wrote", a.out)


main()
