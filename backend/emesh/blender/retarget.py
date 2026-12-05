"""Blender (headless): retarget library animations (Meshy's humanoid skeleton) onto an E.Mesh rigged model.

blender -b --factory-startup -P retarget.py -- --target rigged.glb --jobs jobs.json

jobs.json: [{"clip": "<library clip .glb>", "out": "<clip for this model .glb>", "report": "<.json>", "name": "Walk"}]

Per frame:
1. Rotations, not positions: each source bone's world rotation away from its rest pose is copied onto the
   matching E.Mesh bone. Limbs first line up their rest directions (the library dummy stands in a T-pose,
   E.Mesh characters keep the pose of their picture), so an arm that points down in the clip points down here too.
   The torso keeps the character's own lean: its bones take the source's change only.
2. Hip motion (root motion included) is scaled by the ratio of the two characters' leg lengths.
3. Feet: each ankle follows the source ankle's path, scaled the same way and measured from the character's own
   stance, through a two-bone leg solve (the knee stays in its bend plane). While the source foot is planted
   (low and still), the target foot is pinned where it landed; no foot goes under the ground.
4. Arms: where an elbow or hand would pass inside the torso (the character may be much wider than the dummy),
   the arm is turned out from the body just enough, smoothed over time.
The output holds only the skeleton and the new clip; the bones are the model's own, so the clip plays on the
model's skeleton by bone name (the viewer) and merges into its animated GLB (rig_library.py).
"""
import argparse
import json
import math
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

FPS = 30
UP = Vector((0, 0, 1))
FWD = Vector((0, -1, 0))

HIERARCHY = [  # E.Mesh bone, parent (rig_build.HIERARCHY)
    ("Hips", None), ("Spine", "Hips"), ("Spine1", "Spine"), ("Spine2", "Spine1"), ("Neck", "Spine2"), ("Head", "Neck"),
    ("LeftShoulder", "Spine2"), ("LeftArm", "LeftShoulder"), ("LeftForeArm", "LeftArm"), ("LeftHand", "LeftForeArm"),
    ("RightShoulder", "Spine2"), ("RightArm", "RightShoulder"), ("RightForeArm", "RightArm"), ("RightHand", "RightForeArm"),
    ("LeftUpLeg", "Hips"), ("LeftLeg", "LeftUpLeg"), ("LeftFoot", "LeftLeg"), ("LeftToeBase", "LeftFoot"),
    ("RightUpLeg", "Hips"), ("RightLeg", "RightUpLeg"), ("RightFoot", "RightLeg"), ("RightToeBase", "RightFoot"),
]
PARENT = dict(HIERARCHY)
# E.Mesh bone -> Meshy bone (Meshy counts its spine from the top: Spine02 sits on the hips).
SOURCE = {"Hips": "Hips", "Spine": "Spine02", "Spine1": "Spine01", "Spine2": "Spine", "Neck": "neck", "Head": "Head"}
for _s in ("Left", "Right"):
    for _b in ("Shoulder", "Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot", "ToeBase"):
        SOURCE[_s + _b] = _s + _b
# Limb bones line their rest direction up with the source's; the torso keeps its own.
ALIGN = {s + b for s in ("Left", "Right") for b in ("Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot", "ToeBase")}
TORSO = ("Hips", "Spine", "Spine1", "Spine2")


def _fcurves(action):
    """An action's curves, in Blender 4.4+ (layered actions with slots) and older versions alike."""
    try:
        out = []
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    out.extend(bag.fcurves)
        if out:
            return out
    except AttributeError:
        pass
    return list(action.fcurves)


def rot(m):
    return m.to_3x3().normalized().to_quaternion()


# ---------------------------------------------------------------- scene
def import_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    arm = next(o for o in new if o.type == "ARMATURE")
    meshes = [o for o in new if o.type == "MESH" and o.parent == arm]
    return arm, meshes, new


def world_verts(obj):
    n = len(obj.data.vertices)
    co = np.empty(n * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    M = np.array(obj.matrix_world)
    return co @ M[:3, :3].T + M[:3, 3]


class Rest:
    """Rest-pose facts of one armature, in world space."""

    def __init__(self, arm, names):
        mw = arm.matrix_world
        self.arm = arm
        self.R = {}      # world rest rotation
        self.head = {}   # world rest head
        self.dir = {}    # world rest direction
        self.len = {}
        for n in names:
            b = arm.data.bones[n]
            m = mw @ b.matrix_local
            self.R[n] = rot(m)
            self.head[n] = m.translation.copy()
            tail = mw @ b.tail_local
            self.dir[n] = (tail - self.head[n]).normalized()
            self.len[n] = (tail - self.head[n]).length


def leg_length(rest, side):
    return (rest.head[side + "Leg"] - rest.head[side + "UpLeg"]).length + (rest.head[side + "Foot"] - rest.head[side + "Leg"]).length


# ---------------------------------------------------------------- torso shape (for arms)
class Torso:
    """The character's torso as stacked ellipses (from vertices skinned mostly to Hips..Spine2), in rest space."""

    def __init__(self, body, arm, H):
        V = world_verts(body)
        groups = {g.index: g.name for g in body.vertex_groups}
        best = np.full(len(V), -1)
        best_w = np.zeros(len(V))
        for v in body.data.vertices:
            for g in v.groups:
                if g.weight > best_w[v.index]:
                    best_w[v.index] = g.weight
                    best[v.index] = g.group
        torso_ids = {i for i, n in groups.items() if n in TORSO}
        mask = np.isin(best, list(torso_ids))
        P = V[mask]
        self.ok = len(P) > 50
        if not self.ok:
            return
        self.z0, self.z1 = float(P[:, 2].min()), float(P[:, 2].max())
        self.n = 24
        self.cx, self.cy, self.wx, self.wy = [], [], [], []
        step = (self.z1 - self.z0) / self.n
        for i in range(self.n):
            sl = P[(P[:, 2] >= self.z0 + i * step) & (P[:, 2] < self.z0 + (i + 1) * step + 1e-9)]
            if len(sl) < 6:
                self.cx.append(None)
                continue
            cx, cy = float(np.median(sl[:, 0])), float(np.median(sl[:, 1]))
            self.cx.append(cx)
            self.cy.append(cy)
            self.wx.append(float(np.percentile(np.abs(sl[:, 0] - cx), 96)) + 0.01 * H)
            self.wy.append(float(np.percentile(np.abs(sl[:, 1] - cy), 96)) + 0.01 * H)
        # forward-fill the empty slices
        keep = [(i, c) for i, c in enumerate(self.cx) if c is not None]
        if not keep:
            self.ok = False
            return
        cy, wx, wy = iter(self.cy), iter(self.wx), iter(self.wy)
        table = {}
        for i, c in keep:
            table[i] = (c, next(cy), next(wx), next(wy))
        last = table[keep[0][0]]
        self.slices = []
        for i in range(self.n):
            last = table.get(i, last)
            self.slices.append(last)
        self.step = step

    def inside(self, p):
        """How deep (0 = on the surface, >0 inside) a rest-space point is in the torso; <0 outside."""
        if not self.ok or p.z < self.z0 or p.z > self.z1:
            return -1.0
        i = min(self.n - 1, max(0, int((p.z - self.z0) / self.step)))
        cx, cy, wx, wy = self.slices[i]
        r = ((p.x - cx) / wx) ** 2 + ((p.y - cy) / wy) ** 2
        return 1.0 - math.sqrt(r)


# ---------------------------------------------------------------- forward kinematics (world)
def fk(rest, D, hips_pos):
    """World head positions of every bone from world rotations D (relative to rest) and the hips' position."""
    pos = {}
    for n, p in HIERARCHY:
        if p is None:
            pos[n] = hips_pos.copy()
        else:
            pos[n] = pos[p] + D[p] @ (rest.head[n] - rest.head[p])
    return pos


def tail_of(rest, D, pos, n):
    return pos[n] + D[n] @ (rest.dir[n] * rest.len[n])


def two_bone(hip, knee, ankle, goal, l1, l2):
    """New knee position so the leg reaches goal, keeping the bend plane of hip-knee-ankle."""
    d_vec = goal - hip
    d = d_vec.length
    d = min(max(d, abs(l1 - l2) + 1e-5), l1 + l2 - 1e-5)
    u = d_vec.normalized() if d_vec.length > 1e-9 else (ankle - hip).normalized()
    bend = knee - hip
    v = bend - u * bend.dot(u)
    if v.length < 1e-6:
        v = FWD.cross(u).cross(u) * -1  # knee forward
        if v.length < 1e-6:
            v = FWD.copy()
    v.normalize()
    ca = (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)
    ca = max(-1.0, min(1.0, ca))
    sa = math.sqrt(1 - ca * ca)
    new_knee = hip + (u * ca + v * sa) * l1
    reach = hip + u * d
    return new_knee, reach


# ---------------------------------------------------------------- one clip
def retarget(tgt_arm, tgt_body, clip_path, out_path, report_path, name):
    src_arm, src_meshes, src_objs = import_glb(clip_path)
    src_names = [o.name for o in src_objs]
    try:
        return _retarget(tgt_arm, tgt_body, src_arm, src_meshes, out_path, report_path, name)
    finally:
        for n in src_names:  # the library clip's objects and its action never stay for the next clip
            o = bpy.data.objects.get(n)
            if o is not None:
                bpy.data.objects.remove(o, do_unlink=True)
        for a in list(bpy.data.actions):
            bpy.data.actions.remove(a)


def _retarget(tgt_arm, tgt_body, src_arm, src_meshes, out_path, report_path, name):
    names = [n for n, _ in HIERARCHY]
    T = Rest(tgt_arm, names)
    act = src_arm.animation_data.action if src_arm.animation_data else None
    if act is None:
        raise RuntimeError("the library clip has no animation")
    missing = [SOURCE[n] for n in names if SOURCE[n] not in src_arm.data.bones]
    if missing:
        raise RuntimeError(f"the library clip's skeleton lacks {missing}")
    S = Rest(src_arm, [SOURCE[n] for n in names])

    # Ground for each: the lowest point of the skin at rest.
    tgt_ground = float(world_verts(tgt_body)[:, 2].min())
    src_arm.data.pose_position = "REST"
    bpy.context.view_layer.update()
    src_ground = min(float(world_verts(m)[:, 2].min()) for m in src_meshes) if src_meshes else \
        min(S.head[SOURCE["LeftToeBase"]].z, S.head[SOURCE["RightToeBase"]].z)
    src_arm.data.pose_position = "POSE"
    for m in src_meshes:  # not needed for sampling; skinning them only slows each frame
        bpy.data.objects.remove(m, do_unlink=True)

    k = (leg_length(T, "Left") + leg_length(T, "Right")) / (leg_length(S, "Left") + leg_length(S, "Right"))
    H = max(T.head["Head"].z - tgt_ground, 1e-3)
    src_H = 1.0 / max(k, 1e-6) * H

    # Rest-direction alignment for limbs: C turns the target's rest direction onto the source's.
    C = {}
    for n in names:
        C[n] = T.dir[n].rotation_difference(S.dir[SOURCE[n]]) if n in ALIGN else Quaternion()

    # ---- sample the source
    scene = bpy.context.scene
    f0, f1 = act.frame_range
    count = max(2, int(round(f1 - f0)) + 1)
    frames = [f0 + i for i in range(count)]
    src_D, src_hips, src_ankle = [], [], {"Left": [], "Right": []}
    src_toe = {"Left": [], "Right": []}
    mw = src_arm.matrix_world
    for f in frames:
        scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
        D = {}
        for n in names:
            pb = src_arm.pose.bones[SOURCE[n]]
            m = mw @ pb.matrix
            D[n] = rot(m) @ S.R[SOURCE[n]].inverted()
            if n == "Hips":
                src_hips.append(m.translation.copy())
        for side in ("Left", "Right"):
            src_ankle[side].append((mw @ src_arm.pose.bones[side + "Foot"].matrix).translation.copy())
            src_toe[side].append((mw @ src_arm.pose.bones[side + "ToeBase"].matrix).translation.copy())
        src_D.append(D)

    # ---- planted feet in the source: low and (nearly) still
    dt = 1.0 / FPS
    planted = {}
    for side in ("Left", "Right"):
        a0 = S.head[side + "Foot"].z - src_ground
        t0 = S.head[side + "ToeBase"].z - src_ground
        flags = []
        for i in range(count):
            a = src_ankle[side][i]
            low = (a.z - src_ground - a0) < 0.03 * src_H or (src_toe[side][i].z - src_ground - t0) < 0.02 * src_H
            j = min(i + 1, count - 1)
            h = max(i - 1, 0)
            v = Vector((src_ankle[side][j].x - src_ankle[side][h].x, src_ankle[side][j].y - src_ankle[side][h].y, 0)).length / (max(1, j - h) * dt)
            flags.append(low and v < 0.35 * src_H)
        planted[side] = flags

    torso = Torso(tgt_body, tgt_arm, H)

    # ---- per frame target pose
    out_D, out_hips = [], []
    lift = {"Left": [], "Right": []}
    arm_turn = {"Left": [0.0] * count, "Right": [0.0] * count}
    pin = {"Left": None, "Right": None}
    stats = {"planted_frames": 0, "pinned_slide_max": 0.0, "below_ground_fixed": 0, "arm_fixed_frames": 0,
             "reach_short_max": 0.0}
    for i in range(count):
        D = {n: (src_D[i][n] @ C[n]).normalized() for n in names}
        hips = T.head["Hips"] + (src_hips[i] - S.head["Hips"]) * k
        pos = fk(T, D, hips)
        # feet: follow the scaled source ankle path from the character's own stance
        for side in ("Left", "Right"):
            up_n, lo_n, ft_n = side + "UpLeg", side + "Leg", side + "Foot"
            goal = T.head[ft_n] + (src_ankle[side][i] - S.head[ft_n]) * k
            if planted[side][i]:
                stats["planted_frames"] += 1
                if pin[side] is None:
                    pin[side] = goal.copy()
                goal = Vector((pin[side].x, pin[side].y, goal.z))
            else:
                pin[side] = None
            floor = T.head[ft_n].z - 0.002 * H - (T.head[ft_n].z - tgt_ground) * 0.6  # ankle may not sink far
            if goal.z < floor:
                goal.z = floor
                stats["below_ground_fixed"] += 1
            l1 = (T.head[lo_n] - T.head[up_n]).length
            l2 = (T.head[ft_n] - T.head[lo_n]).length
            knee, reach = two_bone(pos[up_n], pos[lo_n], pos[ft_n], goal, l1, l2)
            stats["reach_short_max"] = max(stats["reach_short_max"], (goal - reach).length / H)
            d_up = (knee - pos[up_n]).normalized()
            d_lo = (reach - knee).normalized()
            cur_up = (pos[lo_n] - pos[up_n]).normalized()
            cur_lo = (pos[ft_n] - pos[lo_n]).normalized()
            D[up_n] = (cur_up.rotation_difference(d_up) @ D[up_n]).normalized()
            D[lo_n] = (cur_lo.rotation_difference(d_lo) @ D[lo_n]).normalized()
            pos = fk(T, D, hips)
        # arms: how far each must turn out of the torso (worked out now, smoothed and applied below)
        if torso.ok:
            spine_q = D["Spine1"]
            sp_head = pos["Spine1"]
            back = spine_q.inverted()
            for side, sign in (("Left", 1), ("Right", -1)):
                axis = (D["Spine2"] @ FWD).normalized() * -sign  # turning about it lifts the arm out to its side
                need = 0.0
                for step in range(0, 16):
                    ang = math.radians(3 * step)
                    R = Quaternion(axis, ang)
                    sh = pos[side + "Arm"]
                    el = sh + R @ (pos[side + "ForeArm"] - sh)
                    wr = sh + R @ (pos[side + "Hand"] - sh)
                    tip = sh + R @ (tail_of(T, D, pos, side + "Hand") - sh)
                    pts = [sh.lerp(el, 0.5), el, el.lerp(wr, 0.5), wr, tip]
                    deepest = max(torso.inside(back @ (p - sp_head) + T.head["Spine1"]) for p in pts)
                    if deepest <= 0:
                        need = ang
                        break
                    need = ang
                arm_turn[side][i] = need
        out_D.append(D)
        out_hips.append(hips)

    # smooth the arm turns over time (hold the largest nearby value, then soften), then apply them
    for side, sign in (("Left", 1), ("Right", -1)):
        a = np.array(arm_turn[side])
        if not a.any():
            continue
        held = np.array([a[max(0, i - 3):i + 4].max() for i in range(count)])
        kern = np.ones(5) / 5
        soft = np.convolve(np.pad(held, 2, mode="edge"), kern, mode="valid")
        soft = np.maximum(soft, a)
        for i in range(count):
            if soft[i] <= 1e-4:
                continue
            stats["arm_fixed_frames"] += 1
            D = out_D[i]
            axis = (D["Spine2"] @ FWD).normalized() * -sign
            R = Quaternion(axis, float(soft[i]))
            for n in (side + "Arm", side + "ForeArm", side + "Hand"):
                D[n] = (R @ D[n]).normalized()

    # ---- key the target action (the source's own action must not be exported with it)
    src_arm.animation_data.action = None
    bpy.data.actions.remove(act)
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    arm = tgt_arm
    arm.animation_data_create()
    new = bpy.data.actions.new(name)
    arm.animation_data.action = new
    Rb = {b.name: b.matrix_local.to_quaternion() for b in arm.data.bones}
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    data = {n: {"q": [], "loc": []} for n in names}
    for i in range(count):
        D = out_D[i]
        for n, p in HIERARCHY:
            Dp = D[p] if p else Quaternion()
            local = Rb[n].inverted() @ Dp.inverted() @ D[n] @ Rb[n]
            if data[n]["q"] and data[n]["q"][-1].dot(local) < 0:
                local = -local  # keep neighbouring keys on the same side, so they blend the short way
            data[n]["q"].append(local)
        data["Hips"]["loc"].append(Rb["Hips"].inverted() @ (out_hips[i] - T.head["Hips"]))
    # The first key goes in the usual way (it makes the action's slot and curves, which Blender 4.4+ needs to
    # tie the action to the armature); the rest are written straight into those curves.
    for n in names:
        pb = arm.pose.bones[n]
        pb.rotation_quaternion = data[n]["q"][0]
        pb.keyframe_insert("rotation_quaternion", frame=1, group=n)
    arm.pose.bones["Hips"].location = data["Hips"]["loc"][0]
    arm.pose.bones["Hips"].keyframe_insert("location", frame=1, group="Hips")
    curves = {(fc.data_path, fc.array_index): fc for fc in _fcurves(new)}

    def fill(path, c, values):
        fc = curves[(path, c)]
        fc.keyframe_points.add(count - 1)
        co = np.empty(count * 2)
        co[0::2] = np.arange(1, count + 1)
        co[1::2] = values
        fc.keyframe_points.foreach_set("co", co)
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
        fc.update()

    for n in names:
        for c in range(4):
            fill(f'pose.bones["{n}"].rotation_quaternion', c, [q[c] for q in data[n]["q"]])
    for c in range(3):
        fill('pose.bones["Hips"].location', c, [v[c] for v in data["Hips"]["loc"]])

    # ---- check: ground and foot sliding on the result itself (evaluated, as it will play)
    scene.frame_start, scene.frame_end = 1, count
    slide = 0.0
    sink = 0.0
    last = {}
    for i in range(count):
        scene.frame_set(i + 1)
        for side in ("Left", "Right"):
            a = (arm.matrix_world @ arm.pose.bones[side + "Foot"].matrix).translation
            sink = max(sink, (T.head[side + "Foot"].z - a.z) / H - 0.0)
            if planted[side][i] and side in last and planted[side][i - 1]:
                slide = max(slide, Vector((a.x - last[side].x, a.y - last[side].y)).length / H)
            last[side] = a.copy()
    stats["pinned_slide_max"] = round(slide, 5)
    stats["ankle_drop_max"] = round(sink, 4)
    stats["reach_short_max"] = round(stats["reach_short_max"], 4)

    for o in bpy.context.scene.objects:
        o.select_set(o == arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(
        filepath=out_path, export_format="GLB", use_selection=True,
        export_animations=True, export_animation_mode="ACTIONS", export_skins=False,
        export_force_sampling=True, export_frame_range=False, export_reset_pose_bones=True,
        export_def_bones=False, export_optimize_animation_size=False, export_apply=False,
    )
    arm.animation_data.action = None
    bpy.data.actions.remove(new)
    for pb in arm.pose.bones:
        pb.rotation_quaternion = Quaternion()
        pb.location = Vector()
    report = {"name": name, "frames": count, "duration": round((count - 1) / FPS, 3), "scale": round(k, 5),
              "height": round(H, 4), **stats}
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print("retarget:", json.dumps(report))


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--jobs", required=True)
    a = ap.parse_args(argv)
    with open(a.jobs, encoding="utf-8") as f:
        jobs = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = FPS
    tgt_arm, tgt_meshes, _ = import_glb(a.target)
    body = tgt_meshes[0] if tgt_meshes else next(o for o in bpy.data.objects if o.type == "MESH")
    if tgt_arm.animation_data:
        tgt_arm.animation_data.action = None
        for t in list(tgt_arm.animation_data.nla_tracks):
            tgt_arm.animation_data.nla_tracks.remove(t)
    for pb in tgt_arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = Quaternion()
        pb.location = Vector()
    bpy.context.view_layer.update()
    failed = 0
    for job in jobs:
        try:
            retarget(tgt_arm, body, job["clip"], job["out"], job["report"], job["name"])
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("retarget: FAILED", job.get("name"), e)
            with open(job["report"], "w", encoding="utf-8") as f:
                json.dump({"name": job.get("name"), "error": str(e)[:400]}, f)
    if failed == len(jobs):
        sys.exit(3)


main()
