"""Blender (headless), rigging pass 2: skeleton, skin weights and preset animations; writes an animated GLB.

blender -b --factory-startup -P rig_build.py -- --in model.glb --joints joints.json --out rigged.glb --report rig.json

joints.json holds the joints found on the front picture, in world X (left-right) and Z (up), with a score;
their depth (Y) is found here by casting rays through the mesh. When the pose finder could not see a body
(source "template"), joints come from the mesh's own shape and usual human proportions.

Bone names follow the common game convention (Hips, Spine, LeftArm, ...), so the clips can be swapped for
other ones later. The character faces -Y (glTF front +Z after import); its left side is +X.
"""
import argparse
import json
import math
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

FWD = Vector((0, -1, 0))
UP = Vector((0, 0, 1))
XAX = Vector((1, 0, 0))
FPS = 30

HIERARCHY = [  # bone, parent
    ("Hips", None), ("Spine", "Hips"), ("Spine1", "Spine"), ("Spine2", "Spine1"), ("Neck", "Spine2"), ("Head", "Neck"),
    ("LeftShoulder", "Spine2"), ("LeftArm", "LeftShoulder"), ("LeftForeArm", "LeftArm"), ("LeftHand", "LeftForeArm"),
    ("RightShoulder", "Spine2"), ("RightArm", "RightShoulder"), ("RightForeArm", "RightArm"), ("RightHand", "RightForeArm"),
    ("LeftUpLeg", "Hips"), ("LeftLeg", "LeftUpLeg"), ("LeftFoot", "LeftLeg"), ("LeftToeBase", "LeftFoot"),
    ("RightUpLeg", "Hips"), ("RightLeg", "RightUpLeg"), ("RightFoot", "RightLeg"), ("RightToeBase", "RightFoot"),
]
PARENT = dict(HIERARCHY)
LIMB_JOINTS = {"left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_knee", "right_knee", "left_ankle", "right_ankle"}


def q(axis, deg):
    return Quaternion(Vector(axis).normalized(), math.radians(deg))


def smooth(a, b, t):
    t = max(0.0, min(1.0, t))
    t = t * t * (3 - 2 * t)
    return a + (b - a) * t


# ---------------------------------------------------------------- scene
def load_mesh(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=path)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    for o in bpy.context.scene.objects:
        o.select_set(False)
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    for o in list(bpy.context.scene.objects):
        if o != obj:
            bpy.data.objects.remove(o, do_unlink=True)
    obj.name = "Body"
    return obj


def verts_world(obj):
    n = len(obj.data.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


# ---------------------------------------------------------------- joints
def ray_hits(bvh, x, z, y0, y1):
    """Every surface crossing along +Y through (x, z)."""
    hits = []
    origin = Vector((x, y0, z))
    left = y1 - y0
    for _ in range(24):
        loc, _n, _i, dist = bvh.ray_cast(origin, Vector((0, 1, 0)), left)
        if loc is None:
            break
        hits.append(loc.y)
        origin = Vector((x, loc.y + 1e-4, z))
        left = y1 - origin.y
        if left <= 0:
            break
    return hits


def depth_of(bvh, V, x, z, limb, fallback_y, radius):
    lo, hi = float(V[:, 1].min()) - 1.0, float(V[:, 1].max()) + 1.0
    hits = ray_hits(bvh, x, z, lo, hi)
    if len(hits) >= 2:
        if limb:
            return (hits[0] + hits[1]) / 2
        return (hits[0] + hits[-1]) / 2
    # No crossing: use the vertices near this point in the front view.
    d = (V[:, 0] - x) ** 2 + (V[:, 2] - z) ** 2
    near = V[d < radius ** 2]
    if len(near):
        return float(np.median(near[:, 1]))
    return fallback_y


def template_joints(V):
    """Usual human proportions fitted to the mesh outline (used when no body was found in the picture)."""
    zmin, zmax = float(V[:, 2].min()), float(V[:, 2].max())
    H = zmax - zmin
    cx = float(np.median(V[:, 0]))

    def slice_x(frac, band=0.02):
        z = zmin + frac * H
        return V[np.abs(V[:, 2] - z) < band * H][:, 0]

    def legs_x(frac):
        xs = np.sort(slice_x(frac))
        if len(xs) > 20:
            gaps = np.diff(xs)
            mid = (xs[:-1] + xs[1:]) / 2
            ok = np.abs(mid - cx) < 0.12 * H
            if ok.any() and gaps[ok].max() > 0.015 * H:
                g = np.argmax(np.where(ok, gaps, 0))
                left, right = xs[g + 1:], xs[:g + 1]
                return float(np.median(left)), float(np.median(right))
        return cx + 0.09 * H, cx - 0.09 * H

    lk, rk = legs_x(0.27)
    la, ra = legs_x(0.06)
    waist = slice_x(0.55)
    half = float(np.percentile(np.abs(waist - cx), 90)) if len(waist) else 0.12 * H
    half = max(half, 0.06 * H)
    sh_z = zmin + 0.80 * H
    J = {
        "nose": [cx, zmin + 0.93 * H], "left_hip": [cx + (lk - cx) * 0.85, zmin + 0.50 * H],
        "right_hip": [cx + (rk - cx) * 0.85, zmin + 0.50 * H], "left_knee": [lk, zmin + 0.27 * H],
        "right_knee": [rk, zmin + 0.27 * H], "left_ankle": [la, zmin + 0.05 * H], "right_ankle": [ra, zmin + 0.05 * H],
        "left_shoulder": [cx + half * 1.15, sh_z], "right_shoulder": [cx - half * 1.15, sh_z],
    }
    for side, sign in (("left", 1), ("right", -1)):
        sx, sz = J[f"{side}_shoulder"]
        arm = V[(sign * (V[:, 0] - cx) > half * 1.35) & (V[:, 2] > zmin + 0.38 * H) & (V[:, 2] < zmin + 0.9 * H)]
        if len(arm) > 50:
            d = (arm[:, 0] - sx) ** 2 + (arm[:, 2] - sz) ** 2
            hand = arm[np.argmax(d)]
            wx, wz = float(hand[0]), float(hand[2])
            # pull the wrist a little back from the finger tips
            wx, wz = sx + (wx - sx) * 0.88, sz + (wz - sz) * 0.88
        else:
            wx, wz = sx + sign * 0.03 * H, sz - 0.33 * H
        J[f"{side}_wrist"] = [wx, wz]
        J[f"{side}_elbow"] = [(sx + wx) / 2 + sign * 0.005 * H, (sz + wz) / 2]
    return {k: [v[0], v[1], 0.0] for k, v in J.items()}


def joints_3d(obj, data):
    V = verts_world(obj)
    H = float(V[:, 2].max() - V[:, 2].min())
    deps = bpy.context.evaluated_depsgraph_get()
    bvh = BVHTree.FromObject(obj, deps)
    pts = {k: list(v) for k, v in (data.get("points") or {}).items()}
    source = data.get("source", "pose")
    repaired = []
    if source not in ("pose", "outline") or not pts:
        pts = template_joints(V)
        source = "template"
    else:
        # The pose finder sometimes puts both knees (or both hands) on one limb when the two look alike.
        # A pair that collapsed onto one side takes its left-right place from the mesh outline instead.
        T = template_joints(V)
        for a, b, ra, rb in (("left_knee", "right_knee", "left_hip", "right_hip"),
                             ("left_ankle", "right_ankle", "left_hip", "right_hip"),
                             ("left_elbow", "right_elbow", "left_shoulder", "right_shoulder"),
                             ("left_wrist", "right_wrist", "left_shoulder", "right_shoulder")):
            span = pts[ra][0] - pts[rb][0]
            if span <= 0 or pts[a][0] - pts[b][0] < 0.3 * span:
                if "wrist" in a or "elbow" in a:
                    pts[a], pts[b] = list(T[a]), list(T[b])
                else:
                    pts[a] = [T[a][0], pts[a][1], 0.0]
                    pts[b] = [T[b][0], pts[b][1], 0.0]
                repaired.append(a.split("_")[1])
    data["repaired"] = repaired
    center_y = float(np.median(V[:, 1]))
    out = {}
    for name, (x, z, _s) in pts.items():
        y = depth_of(bvh, V, x, z, name in LIMB_JOINTS, center_y, 0.04 * H)
        out[name] = Vector((x, y, z))
    return out, source, V, H


# ---------------------------------------------------------------- skeleton
def build_armature(J, V, H):
    zmin, zmax = float(V[:, 2].min()), float(V[:, 2].max())
    hip_c = (J["left_hip"] + J["right_hip"]) / 2
    sh_c = (J["left_shoulder"] + J["right_shoulder"]) / 2
    up = sh_c - hip_c
    nose = J["nose"]
    head_c = Vector((nose.x, (nose.y + sh_c.y) / 2, nose.z))
    neck_base = hip_c + up * 0.92
    neck_top = neck_base + (head_c - neck_base) * 0.45
    top = Vector((head_c.x, head_c.y, zmax))
    P = {
        "Hips": (hip_c, hip_c + up * 0.15),
        "Spine": (hip_c + up * 0.15, hip_c + up * 0.4),
        "Spine1": (hip_c + up * 0.4, hip_c + up * 0.65),
        "Spine2": (hip_c + up * 0.65, neck_base),
        "Neck": (neck_base, neck_top),
        "Head": (neck_top, top if top.z > neck_top.z + 0.02 * H else neck_top + UP * 0.12 * H),
    }
    for side, S in (("left", "Left"), ("right", "Right")):
        sh, el, wr = J[f"{side}_shoulder"], J[f"{side}_elbow"], J[f"{side}_wrist"]
        hp, kn, an = J[f"{side}_hip"], J[f"{side}_knee"], J[f"{side}_ankle"]
        clav = Vector((sh_c.x + (sh.x - sh_c.x) * 0.2, sh_c.y, neck_base.z - 0.01 * H))
        P[f"{S}Shoulder"] = (clav, sh)
        P[f"{S}Arm"] = (sh, el)
        P[f"{S}ForeArm"] = (el, wr)
        fore = wr - el
        P[f"{S}Hand"] = (wr, wr + fore.normalized() * max(fore.length * 0.35, 0.03 * H))
        P[f"{S}UpLeg"] = (hp, kn)
        P[f"{S}Leg"] = (kn, an)
        toe = Vector((an.x, an.y - 0.07 * H, zmin + 0.015 * H))
        P[f"{S}Foot"] = (an, toe)
        P[f"{S}ToeBase"] = (toe, toe + FWD * 0.04 * H)

    arm_data = bpy.data.armatures.new("Armature")
    arm = bpy.data.objects.new("Armature", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    for o in bpy.context.scene.objects:
        o.select_set(o == arm)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for name, parent in HIERARCHY:
        head, tail = P[name]
        if (tail - head).length < 1e-4:
            tail = head + UP * 0.02 * H
        b = eb.new(name)
        b.head, b.tail = head, tail
        b.align_roll(UP if "Foot" in name or "Toe" in name else FWD)
        if parent:
            b.parent = eb[parent]
            b.use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm, P


# ---------------------------------------------------------------- weights
def weight_coverage(obj, names):
    idx = {obj.vertex_groups[n].index for n in names if n in obj.vertex_groups}
    covered = sum(1 for v in obj.data.vertices if any(g.group in idx and g.weight > 1e-4 for g in v.groups))
    return covered / max(1, len(obj.data.vertices))


def distance_weights(obj, arm, names, only=None):
    """Fallback skinning: each vertex follows its nearest bone, blending into the next ones only near joints
    (falloff relative to the nearest bone, so a hand never pulls the clothes it hangs beside).
    only: vertex indices to fill (the ones heat weighting missed); all when None."""
    V = verts_world(obj)
    idx = np.arange(len(V)) if only is None else np.asarray(only, dtype=np.int64)
    if len(idx) == 0:
        return
    P = V[idx]
    D = np.zeros((len(P), len(names)), dtype=np.float32)
    for j, n in enumerate(names):
        b = arm.data.bones[n]
        a, c = np.array(b.head_local), np.array(b.tail_local)
        ab = c - a
        t = np.clip(((P - a) @ ab) / max(float(ab @ ab), 1e-9), 0, 1)
        D[:, j] = np.linalg.norm(P - (a + t[:, None] * ab), axis=1)
    H = float(V[:, 2].max() - V[:, 2].min()) or 1.0
    sigma = 0.012 * H
    for n in names:
        if n not in obj.vertex_groups:
            obj.vertex_groups.new(name=n)
    groups = [obj.vertex_groups[n] for n in names]
    near = np.argsort(D, axis=1)[:, :3]
    for row, vi in enumerate(idx):
        ds = D[row, near[row]]
        w = np.exp(-(ds - ds[0]) / sigma)
        w = w / w.sum()
        for j, wj in zip(near[row], w):
            if wj > 0.02:
                groups[j].add([int(vi)], float(wj), "REPLACE")


def skin(obj, arm, report):
    names = [b.name for b in arm.data.bones]
    # Heat weights on a lighter copy, then copied onto the full mesh.
    proxy = obj.copy()
    proxy.data = obj.data.copy()
    proxy.name = "Proxy"
    bpy.context.scene.collection.objects.link(proxy)
    # A clean, closed copy for heat weighting: generated meshes often have tiny gaps and folds that make
    # Blender's heat solver give up. Voxel remesh closes them; the weights are copied back afterwards.
    PV = verts_world(proxy)
    H = float(PV[:, 2].max() - PV[:, 2].min()) or 1.0
    bpy.context.view_layer.objects.active = proxy
    rem = proxy.modifiers.new("remesh", "REMESH")
    rem.mode = "VOXEL"
    rem.voxel_size = H / 110
    rem.adaptivity = 0.0
    bpy.ops.object.modifier_apply(modifier=rem.name)
    faces = len(proxy.data.polygons)
    if faces > 24000:
        dec = proxy.modifiers.new("dec", "DECIMATE")
        dec.ratio = 24000 / faces
        bpy.ops.object.modifier_apply(modifier=dec.name)
    report["proxy_faces"] = len(proxy.data.polygons)
    # Heat weighting gives up on small models: bind a copy scaled to about 4 units tall, then scale back.
    S = 4.0 / H
    tmp = arm.copy()
    tmp.data = arm.data.copy()
    bpy.context.scene.collection.objects.link(tmp)
    proxy.data.transform(Matrix.Scale(S, 4))
    for o in bpy.context.scene.objects:
        o.select_set(o == tmp)
    bpy.context.view_layer.objects.active = tmp
    tmp.scale = (S, S, S)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    for o in bpy.context.scene.objects:
        o.select_set(o in (proxy, tmp))
    bpy.context.view_layer.objects.active = tmp
    heat_ok = True
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    except RuntimeError as e:
        print("rig_build: heat weights failed:", e)
        heat_ok = False
    proxy.parent = None
    for m in list(proxy.modifiers):
        proxy.modifiers.remove(m)
    proxy.data.transform(Matrix.Scale(1.0 / S, 4))
    bpy.data.objects.remove(tmp, do_unlink=True)
    cover = weight_coverage(proxy, names) if heat_ok else 0.0
    report["heat_coverage"] = round(cover, 4)
    if cover >= 0.6:
        # Heat weights where they reached; the few vertices they missed follow their nearest bone.
        bone_groups = {proxy.vertex_groups[n].index for n in names if n in proxy.vertex_groups}
        missed = [v.index for v in proxy.data.vertices
                  if not any(g.group in bone_groups and g.weight > 1e-4 for g in v.groups)]
        distance_weights(proxy, arm, names, only=missed)
        report["weights"] = "heat" if not missed else f"heat + nearest bone for {len(missed)} vertices"
    else:
        print(f"rig_build: heat weights covered {cover:.1%}; using distance weights")
        for g in list(proxy.vertex_groups):
            proxy.vertex_groups.remove(g)
        distance_weights(proxy, arm, names)
        report["weights"] = "distance"
    proxy.parent = None
    for m in list(proxy.modifiers):
        proxy.modifiers.remove(m)

    for n in names:
        if n not in obj.vertex_groups:
            obj.vertex_groups.new(name=n)
    dt = obj.modifiers.new("weights", "DATA_TRANSFER")
    dt.object = proxy
    dt.use_vert_data = True
    dt.data_types_verts = {"VGROUP_WEIGHTS"}
    dt.vert_mapping = "POLYINTERP_NEAREST"
    dt.layers_vgroup_select_src = "ALL"
    dt.layers_vgroup_select_dst = "NAME"
    for o in bpy.context.scene.objects:
        o.select_set(o == obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=dt.name)
    if report["source"] == "outline":
        # A broad head overhangs the upper arms. The corners must move with
        # the head even where an arm bone is closer than the skull's centre.
        joints = report["joints"]
        shoulder = .5 * (joints["left_shoulder"][2] + joints["right_shoulder"][2])
        cutoff = shoulder + .27 * (joints["nose"][2] - shoulder)
        above = np.flatnonzero(verts_world(obj)[:,2] >= cutoff).tolist()
        if above:
            for name in names:
                obj.vertex_groups[name].remove(above)
            obj.vertex_groups["Head"].add(above, 1.0, "REPLACE")
    bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)
    report["coverage"] = round(weight_coverage(obj, names), 4)
    bpy.data.objects.remove(proxy, do_unlink=True)

    obj.parent = arm
    obj.matrix_parent_inverse = arm.matrix_world.inverted()
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm


# ---------------------------------------------------------------- animation
class Poser:
    def __init__(self, arm, H):
        self.arm = arm
        self.H = H
        self.R = {b.name: b.matrix_local.to_quaternion() for b in arm.data.bones}
        self.rest_dir = {b.name: (b.tail_local - b.head_local).normalized() for b in arm.data.bones}
        for pb in arm.pose.bones:
            pb.rotation_mode = "QUATERNION"
        # Arms hang relaxed (about 12 degrees out from the body) whatever the model's own pose.
        self.relax = {}
        for S, sign in (("Left", 1), ("Right", -1)):
            d = self.rest_dir[f"{S}Arm"]
            target = (-UP * math.cos(math.radians(12)) + XAX * sign * math.sin(math.radians(12))).normalized()
            self.relax[S] = d.rotation_difference(target)
            fd = self.rest_dir[f"{S}ForeArm"]
            # forearm: straight along the relaxed upper arm (its own bend in the model is undone)
            self.relax[S + "Fore"] = fd.rotation_difference(target)

    def arm_pose(self, D, S, swing=0.0, flex=10.0, raise_to=None, wave=0.0, spine=None):
        """World rotations for one arm: relaxed, swung forward/back (deg about X), elbow flexed (deg)."""
        base = self.relax[S]
        fore_base = self.relax[S + "Fore"]
        if raise_to is not None:
            base = self.rest_dir[f"{S}Arm"].rotation_difference(raise_to.normalized())
            fore_base = self.rest_dir[f"{S}ForeArm"].rotation_difference(raise_to.normalized())
        up_arm = q(XAX, swing) @ base
        d_up = up_arm @ self.rest_dir[f"{S}Arm"]
        hinge = d_up.cross(FWD)
        if hinge.length < 1e-3:
            hinge = XAX.copy()
        fore = q(hinge, flex) @ q(XAX, swing) @ fore_base
        if wave:
            fore = q(FWD, wave) @ fore
        D[f"{S}Arm"] = up_arm
        D[f"{S}ForeArm"] = fore
        D[f"{S}Hand"] = fore

    def key(self, frame, D, hips_offset=Vector()):
        """D: world rotation (from rest) per bone; a bone left out follows its parent."""
        full = {}
        for name, parent in HIERARCHY:
            full[name] = D.get(name, full[parent] if parent else Quaternion())
        for name, parent in HIERARCHY:
            pb = self.arm.pose.bones[name]
            Rb = self.R[name]
            Dp = full[parent] if parent else Quaternion()
            local = Rb.inverted() @ Dp.inverted() @ full[name] @ Rb
            pb.rotation_quaternion = local
            pb.keyframe_insert("rotation_quaternion", frame=frame, group=name)
            if name == "Hips":
                pb.location = Rb.inverted() @ hips_offset
                pb.keyframe_insert("location", frame=frame, group=name)

    def clip(self, name, frames, step, fn):
        act = bpy.data.actions.new(name)
        act.use_fake_user = True
        self.arm.animation_data.action = act
        for f in range(0, frames + 1, step):
            D, off = fn(f / frames)
            self.key(f + 1, D, off)
        track = self.arm.animation_data.nla_tracks.new()
        track.name = name
        track.strips.new(name, 1, act)
        self.arm.animation_data.action = None
        return act


def legs(D, sL, kL, sR, kR, feet_level=True):
    D["LeftUpLeg"] = q(XAX, sL)
    D["LeftLeg"] = q(XAX, kL) @ D["LeftUpLeg"]
    D["RightUpLeg"] = q(XAX, sR)
    D["RightLeg"] = q(XAX, kR) @ D["RightUpLeg"]
    if feet_level:
        D["LeftFoot"] = Quaternion()
        D["RightFoot"] = Quaternion()


def make_clips(poser):
    H = poser.H
    arm = poser.arm
    arm.animation_data_create()

    def spine(D, bend=0.0, twist=0.0, sway=0.0):
        D["Spine"] = q(XAX, -bend * 0.3) @ q(UP, twist * 0.3) @ q(FWD, sway * 0.3)
        D["Spine1"] = q(XAX, -bend * 0.35) @ q(UP, twist * 0.35) @ q(FWD, sway * 0.3) @ D["Spine"]
        D["Spine2"] = q(XAX, -bend * 0.35) @ q(UP, twist * 0.35) @ q(FWD, sway * 0.4) @ D["Spine1"]

    def idle(t):
        p = 2 * math.pi * t
        b = math.sin(p)
        D = {}
        spine(D, bend=2.5 * b)
        D["Head"] = q(UP, 5 * math.sin(p + 1.0)) @ q(XAX, -1.5 * b) @ D["Spine2"]
        poser.arm_pose(D, "Left", swing=2.5 * math.sin(p + 0.5), flex=8 + 3 * b)
        poser.arm_pose(D, "Right", swing=-2.5 * math.sin(p + 0.5), flex=8 + 3 * b)
        legs(D, 0, 0, 0, 0)
        return D, Vector((0, 0, -0.004 * H * (1 + b) / 2))

    def walk(t):
        p = 2 * math.pi * t
        s, c = math.sin(p), math.cos(p)
        D = {"Hips": q(UP, 6 * s)}
        spine(D, bend=4, twist=-12 * s)
        D["Head"] = q(UP, 6 * s) @ D["Spine2"]
        poser.arm_pose(D, "Left", swing=22 * s, flex=18 + 10 * max(0, -s))
        poser.arm_pose(D, "Right", swing=-22 * s, flex=18 + 10 * max(0, s))
        sL, sR = -22 * s, 22 * s
        kL = 6 + 42 * max(0.0, c) ** 1.5
        kR = 6 + 42 * max(0.0, -c) ** 1.5
        legs(D, sL, kL, sR, kR)
        bob = 0.012 * H * math.cos(2 * p)
        return D, Vector((0.008 * H * s, 0, bob - 0.012 * H))

    def wave(t):
        p = 2 * math.pi * t
        D = {}
        spine(D, bend=1.5 * math.sin(p), sway=-3)
        D["Head"] = q(FWD, -5) @ q(UP, -6) @ D["Spine2"]
        poser.arm_pose(D, "Left", swing=2 * math.sin(p), flex=10)
        up_out = Vector((-0.55, -0.18, 0.82))  # character's right is -X
        poser.arm_pose(D, "Right", raise_to=up_out, flex=25, wave=28 * math.sin(2 * p * 2))
        legs(D, 0, 0, 0, 0)
        return D, Vector((0.005 * H * math.sin(p), 0, 0))

    def jump(t):
        # crouch, push off, in the air, land, stand
        keys = [(0.0, 0.0, 0.0, 0.0), (0.22, 1.0, 0.0, -0.10), (0.32, 0.0, 1.0, 0.04), (0.5, 0.35, 1.0, 0.16),
                (0.68, 0.2, 0.6, 0.10), (0.78, 0.9, 0.0, -0.08), (1.0, 0.0, 0.0, 0.0)]
        for i in range(len(keys) - 1):
            if keys[i][0] <= t <= keys[i + 1][0]:
                a, b = keys[i], keys[i + 1]
                u = (t - a[0]) / (b[0] - a[0])
                crouch = smooth(a[1], b[1], u)
                reach = smooth(a[2], b[2], u)
                lift = smooth(a[3], b[3], u)
                break
        D = {}
        spine(D, bend=18 * crouch - 6 * reach)
        D["Head"] = q(XAX, 10 * crouch) @ D["Spine2"]
        arm_swing = 35 * crouch - 150 * reach
        poser.arm_pose(D, "Left", swing=arm_swing, flex=15 + 20 * crouch)
        poser.arm_pose(D, "Right", swing=arm_swing, flex=15 + 20 * crouch)
        th = -38 * crouch  # with the knee at twice this, the hips drop about 0.1 of the height
        legs(D, th, -2 * th, th, -2 * th)
        return D, Vector((0, 0.02 * H * crouch, lift * H))

    made = [
        poser.clip("Idle", 90, 3, idle),
        poser.clip("Walk", 32, 1, walk),
        poser.clip("Wave", 60, 2, wave),
        poser.clip("Jump", 42, 1, jump),
    ]
    for pb in arm.pose.bones:  # leave the rest pose showing
        pb.rotation_quaternion = Quaternion()
        pb.location = Vector()
    return [a.name for a in made]


# ---------------------------------------------------------------- main
def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--joints", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--skeleton-only", action="store_true")
    a = ap.parse_args(argv)

    with open(a.joints, encoding="utf-8") as f:
        data = json.load(f)
    obj = load_mesh(a.src)
    J, source, V, H = joints_3d(obj, data)
    report = {"source": source, "repaired": data.get("repaired", []), "faces": len(obj.data.polygons), "height": H,
              "joints": {k: [round(c, 4) for c in v] for k, v in J.items()}}
    arm, _ = build_armature(J, V, H)
    skin(obj, arm, report)
    bpy.context.scene.render.fps = FPS
    clips = [] if a.skeleton_only else make_clips(Poser(arm, H))
    report["clips"] = clips
    report["bones"] = [b.name for b in arm.data.bones]

    for o in bpy.context.scene.objects:
        o.select_set(o in (arm, obj))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(
        filepath=a.out, export_format="GLB", use_selection=True,
        export_animations=not a.skeleton_only, export_animation_mode="ACTIONS", export_skins=True,
        export_force_sampling=True, export_frame_range=False, export_reset_pose_bones=True,
        export_def_bones=False, export_optimize_animation_size=False,
    )
    with open(a.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print("rig_build: wrote", a.out, report.get("weights"), report.get("coverage"))


main()
