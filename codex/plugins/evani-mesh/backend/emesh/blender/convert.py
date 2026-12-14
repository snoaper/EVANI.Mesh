"""Blender (headless): GLB in, FBX (or GLB) out, textures and any animations kept.

blender -b --factory-startup -P convert.py -- --in model.glb --out model.fbx
"""
import argparse
import sys

import bpy


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    a = ap.parse_args(argv)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=a.src)
    has_anim = any(o.animation_data and o.animation_data.action for o in bpy.data.objects) or len(bpy.data.actions) > 0
    if a.dst.lower().endswith(".fbx"):
        bpy.ops.export_scene.fbx(
            filepath=a.dst,
            path_mode="COPY",
            embed_textures=True,
            add_leaf_bones=False,
            bake_anim=has_anim,
            bake_anim_use_all_actions=has_anim,
            bake_anim_use_nla_strips=False,
            axis_forward="-Z",
            axis_up="Y",
        )
    else:
        bpy.ops.export_scene.gltf(filepath=a.dst, export_format="GLB", export_animations=has_anim)
    print("convert: wrote", a.dst)


main()
