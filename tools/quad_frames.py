"""Blender (headless, Workbench): side-view frame strips of an animated GLB's clips, for checking rigs by eye.

blender -b --factory-startup -P tools/quad_frames.py -- --in rigged.glb --out-dir DIR [--frames 6] [--size 320]
       [--clips Walk,Trot] [--view side|front|three]

Writes DIR/<clip>_<n>.png (one picture per sampled frame); tools/quad_strip.py joins them into one strip per clip.
"""
import argparse
import math
import os
import sys

import bpy
from mathutils import Vector


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("--size", type=int, default=320)
    ap.add_argument("--clips", default="")
    ap.add_argument("--view", default="side")
    a = ap.parse_args(argv)
    if not os.path.isabs(a.out_dir):
        raise SystemExit("quad_frames: give --out-dir as a full path")
    os.makedirs(a.out_dir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=a.src)
    arm = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
    # (the glTF importer adds a small "Icosphere" for bone display; only the model's own meshes count)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.vertices) > 200]
    for o in bpy.context.scene.objects:
        if o.type == "MESH" and o not in meshes:
            o.hide_render = True
    lo = Vector((1e9, 1e9, 1e9))
    hi = -lo
    dg = bpy.context.evaluated_depsgraph_get()
    for o in meshes:
        ev = o.evaluated_get(dg)
        for v in ev.data.vertices:
            w = o.matrix_world @ v.co
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
    print("quad_frames: size", tuple(round(c, 3) for c in hi - lo))
    size = hi - lo
    center = (lo + hi) / 2
    scene = bpy.context.scene
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(cam)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = max(size.y, size.z) * 1.3
    dist = max(size) * 4 + 2
    if a.view == "front":
        cam.location = (center.x, center.y - dist, center.z + size.z * 0.15)
        cam.rotation_euler = (math.radians(90), 0, 0)
    elif a.view == "three":
        cam.location = (center.x + dist * 0.6, center.y - dist * 0.75, center.z + dist * 0.3)
        d = Vector(center) + Vector((0, 0, size.z * 0.15)) - cam.location
        cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    else:  # the animal's left side, head to the left of the picture
        cam.location = (center.x + dist, center.y, center.z + size.z * 0.15)
        cam.rotation_euler = (math.radians(90), 0, math.radians(90))
    scene.camera = cam
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.display.shading.show_cavity = True
    scene.render.resolution_x = scene.render.resolution_y = a.size
    scene.render.film_transparent = False
    scene.world = bpy.data.worlds.new("w")
    scene.display.shading.background_type = "VIEWPORT"
    scene.view_settings.view_transform = "Standard"
    # a ground line: a thin dark plane at the feet
    bpy.ops.mesh.primitive_plane_add(size=max(size) * 4, location=(center.x, center.y, lo.z - 0.002))
    names = [n for n in a.clips.split(",") if n] or [act.name for act in bpy.data.actions]
    if arm is None or not arm.animation_data:
        scene.render.filepath = os.path.join(a.out_dir, "rest_0.png")
        bpy.ops.render.render(write_still=True)
        return
    ad = arm.animation_data
    for t in list(ad.nla_tracks):
        t.mute = True
    for name in names:
        act = bpy.data.actions.get(name)
        if act is None:
            continue
        ad.action = act
        if hasattr(ad, "action_slot") and getattr(act, "slots", None):
            ad.action_slot = act.slots[0]
        f0, f1 = act.frame_range
        for i in range(a.frames):
            fr = f0 + (f1 - f0) * i / max(a.frames, 1)
            scene.frame_set(int(math.floor(fr)), subframe=fr - math.floor(fr))
            scene.render.filepath = os.path.join(a.out_dir, f"{name.replace(' ', '_')}_{i}.png")
            bpy.ops.render.render(write_still=True)


main()
