"""Blender (headless, Workbench): an animation sheet of clips played on a rigged model, to check by eye.

blender -b --factory-startup -P tools/anim_sheet.py -- --model animated.glb --out sheet.png --actions "Walk" "Run 2" [--cols 6] [--view side|front|three]

Each row is one of the model's own animations, each column a moment of it (evenly spread). A grey floor at the
model's ground (its lowest point at rest) shows whether the feet stay on it.
"""
import argparse
import math
import re
import os
import sys

import bpy
import numpy as np
from mathutils import Vector


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--actions", nargs="+", required=True)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--size", type=int, default=300)
    ap.add_argument("--view", default="three")
    a = ap.parse_args(argv)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=a.model)
    model = [o for o in bpy.data.objects if o not in before]
    arm = next(o for o in model if o.type == "ARMATURE")
    body = next(o for o in model if o.type == "MESH" and o.parent == arm)
    found = {x.name: x for x in bpy.data.actions}
    actions = []
    for want in a.actions:
        act = found.get(want) or next((x for n, x in found.items() if n.startswith(want)), None)
        if act is None:
            raise SystemExit(f"no animation called {want}; the file has {sorted(found)}")
        act.use_fake_user = True
        actions.append((want, act))
    if arm.animation_data:
        arm.animation_data.action = None
        for t in list(arm.animation_data.nla_tracks):
            arm.animation_data.nla_tracks.remove(t)
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.location = (0, 0, 0)
    bpy.context.view_layer.update()
    co = np.empty(len(body.data.vertices) * 3)
    body.data.vertices.foreach_get("co", co)
    V = co.reshape(-1, 3)
    # rest-pose bounds come from the armature's rest positions of the skin (the mesh data is the bind pose)
    M = np.array(body.matrix_world)
    V = V @ M[:3, :3].T + M[:3, 3]
    lo, hi = V.min(0), V.max(0)
    H = float(hi[2] - lo[2])
    ground = float(lo[2])

    # floor, light, camera
    bpy.ops.mesh.primitive_plane_add(size=H * 30, location=(float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2), ground))
    floor = bpy.context.active_object
    mat = bpy.data.materials.new("floor")
    mat.diffuse_color = (0.55, 0.57, 0.6, 1)
    floor.data.materials.append(mat)
    scene.render.engine = "BLENDER_WORKBENCH"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.show_shadows = True
    shading.show_cavity = False
    scene.display.shading.show_object_outline = True
    bmat = bpy.data.materials.new("body")
    bmat.diffuse_color = (0.85, 0.62, 0.38, 1)
    body.data.materials.clear()
    body.data.materials.append(bmat)
    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = H * 1.35
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    cx, cy = float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2)
    d = {"front": Vector((0, -1, 0.12)), "side": Vector((1, 0, 0.12)), "three": Vector((0.8, -0.8, 0.35))}[a.view]
    target = Vector((cx, cy, ground + H * 0.55))
    cam.location = target + d.normalized() * H * 6
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x = scene.render.resolution_y = a.size
    scene.render.film_transparent = False

    tmp = os.path.splitext(a.out)[0] + "_frames"
    os.makedirs(tmp, exist_ok=True)
    tiles = []
    for name, act in actions:
        arm.animation_data_create()
        arm.animation_data.action = act
        try:
            if act.slots and arm.animation_data.action_slot is None:
                arm.animation_data.action_slot = act.slots[0]
        except AttributeError:
            pass
        f0, f1 = act.frame_range
        row = []
        for c in range(a.cols):
            f = f0 + (f1 - f0) * c / max(1, a.cols - 1)
            scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
            p = os.path.join(tmp, re.sub(r"[^A-Za-z0-9_-]+", "_", name) + f"_{c}.png")
            scene.render.filepath = p
            bpy.ops.render.render(write_still=True)
            row.append(p)
        tiles.append((name, row))

    # compose with Blender's own image API (no extra packages)
    W, Hh = a.size * a.cols, a.size * len(tiles)
    sheet = np.ones((Hh, W, 4), dtype=np.float32)
    for r, (name, row) in enumerate(tiles):
        for c, p in enumerate(row):
            img = bpy.data.images.load(p)
            px = np.array(img.pixels[:], dtype=np.float32).reshape(a.size, a.size, 4)
            y0 = (len(tiles) - 1 - r) * a.size
            sheet[y0:y0 + a.size, c * a.size:(c + 1) * a.size] = px
            bpy.data.images.remove(img)
    out = bpy.data.images.new("sheet", W, Hh, alpha=True)
    out.pixels = sheet.ravel()
    out.filepath_raw = a.out
    out.file_format = "PNG"
    out.save()
    print("anim_sheet: rows", [t[0] for t in tiles], "->", a.out)


main()
