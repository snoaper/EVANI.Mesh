"""Produce a lower-poly copy through Blender's surface-aware collapse modifier."""
import argparse
import sys
import bpy

parser=argparse.ArgumentParser()
parser.add_argument("--source",required=True)
parser.add_argument("--target",required=True)
parser.add_argument("--ratio",type=float,required=True)
args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=args.source)
bpy.ops.object.select_all(action="DESELECT")
for obj in list(bpy.context.scene.objects):
    if obj.type!="MESH" or len(obj.data.polygons)<1000 or obj.data.shape_keys:
        continue
    bpy.context.view_layer.objects.active=obj
    obj.select_set(True)
    mod=obj.modifiers.new("Evani Mesh detail","DECIMATE")
    mod.decimate_type="COLLAPSE"
    mod.ratio=args.ratio
    mod.use_collapse_triangulate=True
    if len(obj.modifiers)>1:
        bpy.ops.object.modifier_move_to_index(modifier=mod.name,index=0)
    bpy.ops.object.modifier_apply(modifier=mod.name)
    obj.select_set(False)
bpy.ops.export_scene.gltf(filepath=args.target,export_format="GLB",export_skins=True,
    export_animations=True,export_animation_mode="ACTIONS",export_force_sampling=True,
    export_frame_range=False,export_reset_pose_bones=True,export_optimize_animation_size=True)
