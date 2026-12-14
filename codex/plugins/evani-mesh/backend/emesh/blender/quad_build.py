"""Blender (headless): rig a four-legged animal and give it gaits; writes an animated GLB.

blender -b --factory-startup -P quad_build.py -- --in model.glb --out rigged.glb --report rig.json [--side side.json]

1. Shape (quad_geom.py): the model is turned to face -Y (glTF +Z) if it doesn't already; its four feet are found on
   the ground and each leg is followed up to where it joins the body; the joints are placed from those centre lines
   with the zig-zag of a real animal's legs (hind: hip, stifle forward, hock back; front: shoulder blade,
   shoulder, elbow back, knee, fetlock). The neck and head follow the mass in front of the shoulders, the tail
   the narrow part behind the rump.
2. Skeleton: 28 bones (E.Mesh's own names; QUAD_BONES): Hips, three spine bones, two neck bones, head,
   three tail bones, and per leg the bones from its top joint down to the toe.
3. Skin: every vertex low on a leg belongs to that leg alone and follows only its bones; the body follows the
   spine, neck, head, tail and the top bone of the leg on its own side; a few rounds of smoothing over the mesh
   blend the two where a leg meets the body; at most four bones per vertex. The posed mesh is then measured
   (edge stretch in the hardest frames); if it stretches too much the weights are made firmer and tried again.
4. Gaits (quad_geom.GAITS): every foot has a phase and a share of the cycle on the ground; a planted foot slides
   straight back under the body (the clips play in place), a lifted one swings forward on an arc. Each leg is
   solved from its top joint: the cannon's angle is chosen (lean while planted, folded while lifted), then a
   two-bone solve with the knee kept on its own side places the upper joints. The body bobs and pitches with how
   many feet carry it, the head nods with the front feet, the tail swings. Stride and cycle time scale with the
   leg length. Idle and Jump keep planted feet pinned where they stand.
Checks on the result go in the report: joints bending the wrong way, feet that couldn't reach, edge stretch.
"""
import argparse
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quad_geom as G  # noqa: E402

FPS = G.FPS
XAX = Vector((1, 0, 0))
UP = Vector((0, 0, 1))
FWD = Vector((0, -1, 0))
SIDES = (("Left", "L"), ("Right", "R"))

QUAD_BONES = [("Hips", None), ("Spine", "Hips"), ("Spine1", "Spine"), ("Spine2", "Spine1"),
              ("Neck", "Spine2"), ("Neck1", "Neck"), ("Head", "Neck1"),
              ("Tail", "Hips"), ("Tail1", "Tail"), ("Tail2", "Tail1")]
for _S, _ in SIDES:
    QUAD_BONES += [(f"{_S}HindUpper", "Hips"), (f"{_S}HindLower", f"{_S}HindUpper"),
                   (f"{_S}HindCannon", f"{_S}HindLower"), (f"{_S}HindFoot", f"{_S}HindCannon"),
                   (f"{_S}FrontScapula", "Spine2"), (f"{_S}FrontUpper", f"{_S}FrontScapula"),
                   (f"{_S}FrontLower", f"{_S}FrontUpper"), (f"{_S}FrontCannon", f"{_S}FrontLower"),
                   (f"{_S}FrontFoot", f"{_S}FrontCannon")]
PARENT = dict(QUAD_BONES)
TORSO = ("Hips", "Spine", "Spine1", "Spine2")


def leg_bones(k):
    S = "Left" if k[0] == "L" else "Right"
    if k in G.FRONT:
        return [f"{S}FrontScapula", f"{S}FrontUpper", f"{S}FrontLower", f"{S}FrontCannon", f"{S}FrontFoot"]
    return [f"{S}HindUpper", f"{S}HindLower", f"{S}HindCannon", f"{S}HindFoot"]


def q(axis, deg):
    return Quaternion(Vector(axis).normalized(), math.radians(deg))


def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def keys_at(keys, t):
    """Smooth value of a list of (t, value...) keys at t (values may be tuples)."""
    if t <= keys[0][0]:
        return keys[0][1:]
    for a, b in zip(keys, keys[1:]):
        if a[0] <= t <= b[0]:
            u = smoothstep((t - a[0]) / max(b[0] - a[0], 1e-9))
            return tuple(x + (y - x) * u for x, y in zip(a[1:], b[1:]))
    return keys[-1][1:]


# ---------------------------------------------------------------- scene
def load_mesh(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=path)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    for o in bpy.context.scene.objects:
        o.select_set(o in meshes)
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


def triangles(obj):
    me = obj.data
    me.calc_loop_triangles()
    t = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", t)
    return t.reshape(-1, 3)


def verts(obj):
    n = len(obj.data.vertices)
    co = np.empty(n * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


# ---------------------------------------------------------------- joints
def find_shape(obj):
    """Turn the model to face -Y, then find legs, joints, neck, head and tail. Returns (J, legs, info)."""
    V = verts(obj)
    turn = G.facing_turn(V)
    if turn:
        obj.data.transform(Matrix.Rotation(math.radians(turn), 4, "Z"))
        obj.data.update()
        V = verts(obj)
    lo, hi = V.min(0), V.max(0)
    H = float(hi[2] - lo[2])
    # shape finding on points spread over the surface (the same on dense and low-poly meshes)
    P = G.surface_points(V, triangles(obj))
    feet = G.find_feet(P)
    if feet is None:
        raise SystemExit("quad_build: no four feet found on the ground")
    legs = G.trace_legs(P, feet)
    LJ = G.leg_joints(P, legs, H)
    owner = G.leg_owner(V, legs, H)
    owned = owner >= 0
    cx = float(np.median(V[:, 0]))
    hind_top = float(np.mean([legs[k]["top"] for k in ("LH", "RH")]))
    front_top = float(np.mean([legs[k]["top"] for k in ("LF", "RF")]))
    hip_y = float(np.mean([LJ[k]["hip"][1] for k in ("LH", "RH")]))
    sh_y = float(np.mean([LJ[k]["shoulder"][1] for k in ("LF", "RF")]))
    croup = G.body_top(P, hip_y, 0.04 * H)
    withers = min(G.body_top(P, sh_y + 0.04 * H, 0.03 * H), croup * 1.0 + 0.12 * H)
    hips_c = np.array([cx, hip_y, (hind_top + croup) / 2])
    chest_c = np.array([cx, sh_y + 0.03 * H, (front_top + withers) / 2 + 0.05 * (withers - front_top)])

    J = {}
    for t, (a, b) in zip(("Hips", "Spine", "Spine1", "Spine2"), ((0.0, 0.2), (0.2, 0.45), (0.45, 0.72), (0.72, 1.0))):
        J[t] = (hips_c + (chest_c - hips_c) * a, hips_c + (chest_c - hips_c) * b)

    # neck and head: the mass in front of the shoulders, above the chest
    neck_base = np.array([cx, sh_y - 0.02 * H, withers - 0.15 * (withers - front_top)])
    front_mask = (~owned) & (V[:, 1] < sh_y - 0.02 * H) & (V[:, 2] > front_top + 0.35 * (withers - front_top))
    R = V[front_mask]
    if len(R) < 50:
        R = V[V[:, 1] < sh_y - 0.05 * H]
    pts = G.chain_through(R, neck_base, 5)
    J["Neck"] = (neck_base, pts[2])
    J["Neck1"] = (pts[2], pts[3])
    J["Head"] = (pts[3], pts[5])

    # tail
    tail = G.tail_region(V, owned, H, hip_y)
    if len(tail):
        P = V[tail]
        y0 = float(P[:, 1].min())
        rootband = P[P[:, 1] < y0 + 0.03 * H]
        root = rootband.mean(0) if len(rootband) else P.mean(0)
        root[2] = max(root[2], rootband[:, 2].max() - 0.03 * H) if len(rootband) else root[2]
        tp = G.chain_through(P, root, 3)
        # the root bone starts inside the rump, so the tail turns from where it leaves the body
        start = hips_c + (root - hips_c) * 0.75
        J["Tail"], J["Tail1"], J["Tail2"] = (start, tp[1]), (tp[1], tp[2]), (tp[2], tp[3])
    else:
        back_y = float(V[np.abs(V[:, 2] - croup) < 0.1 * H][:, 1].max())
        s = np.array([cx, back_y - 0.02 * H, croup - 0.05 * H])
        J["Tail"] = (s, s + np.array([0, 0.03 * H, -0.01 * H]))
        J["Tail1"] = (J["Tail"][1], J["Tail"][1] + np.array([0, 0.03 * H, -0.01 * H]))
        J["Tail2"] = (J["Tail1"][1], J["Tail1"][1] + np.array([0, 0.03 * H, -0.01 * H]))

    for k in G.LEGS:
        p = LJ[k]
        names = leg_bones(k)
        chain = [p["scap"], p["shoulder"], p["elbow"], p["knee"], p["fetlock"], p["toe"]] if k in G.FRONT else \
            [p["hip"], p["stifle"], p["hock"], p["fetlock"], p["toe"]]
        for n, a, b in zip(names, chain, chain[1:]):
            J[n] = (np.asarray(a, dtype=float), np.asarray(b, dtype=float))
    info = {"turn": turn, "H": H, "ground": float(lo[2]), "cx": cx, "hind_top": hind_top, "front_top": front_top,
            "croup": croup, "withers": withers, "tail_verts": int(len(tail)), "owner": owner, "tail": tail,
            "leg_tops": {k: float(legs[k]["top"]) for k in G.LEGS}, "wrong_bends_rest": G.bends_ok(LJ, H),
            "leg_joints": LJ}
    return J, info


def build_armature(J, H):
    data = bpy.data.armatures.new("Armature")
    arm = bpy.data.objects.new("Armature", data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    for o in bpy.context.scene.objects:
        o.select_set(o == arm)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = data.edit_bones
    for name, parent in QUAD_BONES:
        a, b = (Vector(tuple(float(c) for c in v)) for v in J[name])
        if (b - a).length < 0.004 * H:
            b = a + (b - a).normalized() * 0.01 * H if (b - a).length > 1e-9 else a + UP * 0.01 * H
        e = eb.new(name)
        e.head, e.tail = a, b
        e.align_roll(XAX if abs((b - a).normalized().dot(XAX)) < 0.9 else UP)
        if parent:
            e.parent = eb[parent]
            e.use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


# ---------------------------------------------------------------- skin
LEVELS = [  # (name, falloff as a share of the height, smoothing rounds)
    ("soft", 0.030, 4), ("medium", 0.018, 2), ("firm", 0.009, 1)]


def edges_of(obj):
    e = np.empty(len(obj.data.edges) * 2, dtype=np.int64)
    obj.data.edges.foreach_get("vertices", e)
    return e.reshape(-1, 2)


def _falloff(Dx, allow, width):
    """Each vertex: its nearest allowed bone gets most weight, the next ones less the further they are."""
    Dx = np.where(allow, Dx, np.inf)
    dmin = Dx.min(1, keepdims=True)
    W = np.where(allow, np.exp(-(Dx - dmin) / width), 0.0).astype(np.float32)
    return W / np.maximum(W.sum(1, keepdims=True), 1e-12)


BLEND = 0.05  # half the height (share of the model's height) of the band where a leg fades into the body


def compute_weights(V, E, arm, info, sigma, rounds):
    names = [b.name for b in arm.data.bones]
    col = {n: i for i, n in enumerate(names)}
    H = info["H"]
    N, B = len(V), len(names)
    Dm = np.zeros((N, B), dtype=np.float32)
    for j, n in enumerate(names):
        b = arm.data.bones[n]
        a, c = np.array(b.head_local), np.array(b.tail_local)
        ab = c - a
        t = np.clip(((V - a) @ ab) / max(float(ab @ ab), 1e-12), 0, 1)
        Dm[:, j] = np.linalg.norm(V - (a + t[:, None] * ab), axis=1)
    owner = info["owner"]
    cx = info["cx"]
    tail = np.zeros(N, dtype=bool)
    tail[info["tail"]] = True

    # The body: spine, neck, head and the tail's root, plus the top bones of the legs on its own side. Those reach
    # into the body only away from the middle line: under the belly, between the legs, the skin follows the spine
    # (else the left and right legs pull it apart when they swing opposite ways). The closer to the middle, the
    # further away the leg bones count.
    allow = np.zeros((N, B), dtype=bool)
    for n in TORSO + ("Neck", "Neck1", "Head", "Tail"):
        allow[:, col[n]] = True
    Dm_body = Dm.copy()
    for S, k_h, k_f in (("Left", "LH", "LF"), ("Right", "RH", "RF")):
        for n, k in ((f"{S}HindUpper", k_h), (f"{S}FrontScapula", k_f), (f"{S}FrontUpper", k_f)):
            leg_x = float(arm.data.bones[leg_bones(k)[-1]].head_local.x)
            side = (V[:, 0] - cx) / (leg_x - cx) if abs(leg_x - cx) > 1e-6 else np.ones(N)
            allow[side > 0.35, col[n]] = True
            Dm_body[:, col[n]] *= (1.25 + 1.5 * np.clip(1.0 - side, 0.0, 1.0)).astype(np.float32)
    W = _falloff(Dm_body, allow, sigma * H)

    # the tail: its own bones and the hips
    if tail.any():
        at = np.zeros((int(tail.sum()), B), dtype=bool)
        for n in ("Hips", "Tail", "Tail1", "Tail2"):
            at[:, col[n]] = True
        W[tail] = _falloff(Dm[tail], at, sigma * H)

    # Legs: a leg's own vertices follow only its own bones (and, high up, the body bone it hangs from). Across a band
    # around the leg's top they fade into the body's weights, on both sides of where the leg joins the body.
    band = BLEND * H
    for i, k in enumerate(G.LEGS):
        own = leg_bones(k)
        top = info["leg_tops"][k]
        joint = arm.data.bones[own[-3]].head_local  # elbow or stifle: where the free leg starts
        # body vertices near the leg's top take part too, fading out with distance from the leg (no hard edge)
        dist = np.hypot(V[:, 0] - joint.x, V[:, 1] - joint.y)
        s_r = np.clip((dist - 0.04 * H) / (0.05 * H), 0.0, 1.0)
        side = (V[:, 0] - cx) / (joint.x - cx) if abs(joint.x - cx) > 1e-6 else np.ones(N)
        s_r = np.maximum(s_r, np.clip((0.6 - side) / 0.4, 0.0, 1.0))  # never past the middle line
        m = (owner == i) | ((owner < 0) & ~tail & (s_r < 1.0) & (V[:, 2] < top + band))
        if not m.any():
            continue
        al = np.zeros((int(m.sum()), B), dtype=bool)
        for n in own:
            al[:, col[n]] = True
        al[:, col["Spine2" if k in G.FRONT else "Hips"]] = True
        if k in G.FRONT:
            al[:, col[own[0]]] = V[m, 2] > top - 3 * band  # the shoulder blade only up high
        Wl = _falloff(Dm[m], al, sigma * H)
        s = np.clip((V[m, 2] - (top - band)) / (2 * band), 0.0, 1.0)
        s = np.where(owner[m] == i, s, np.maximum(s, s_r[m]))[:, None]
        W[m] = (1 - s) * Wl + s * W[m]

    # smoothing over the mesh: a few rounds of averaging with the neighbours
    if rounds:
        deg = np.bincount(E.ravel(), minlength=N).astype(np.float32)
        for _ in range(rounds):
            acc = W.copy()
            np.add.at(acc, E[:, 0], W[E[:, 1]])
            np.add.at(acc, E[:, 1], W[E[:, 0]])
            W = acc / (1.0 + deg)[:, None]
    # at most four bones, then normalised
    if B > 4:
        keep = np.argpartition(-W, 3, axis=1)[:, :4]  # exactly the four strongest (ties can't let a fifth in)
        top4 = np.zeros_like(W)
        rows = np.arange(N)[:, None]
        top4[rows, keep] = W[rows, keep]
        W = top4
    W = np.where(W < 0.01, 0.0, W)
    W /= np.maximum(W.sum(1, keepdims=True), 1e-9)
    return W, names


def apply_weights(obj, W, names):
    for g in list(obj.vertex_groups):
        obj.vertex_groups.remove(g)
    Wq = np.round(W * 1000) / 1000
    for j, n in enumerate(names):
        g = obj.vertex_groups.new(name=n)
        col = Wq[:, j]
        nz = np.nonzero(col > 0)[0]
        if not len(nz):
            continue
        vals = col[nz]
        for v in np.unique(vals):
            g.add(nz[vals == v].tolist(), float(v), "REPLACE")


# ---------------------------------------------------------------- posing
class Rig:
    def __init__(self, arm, info):
        self.arm = arm
        self.info = info
        self.H = info["H"]
        bones = arm.data.bones
        self.R = {b.name: b.matrix_local.to_quaternion() for b in bones}
        self.head = {b.name: b.head_local.copy() for b in bones}
        self.tail = {b.name: b.tail_local.copy() for b in bones}
        self.dir = {n: (self.tail[n] - self.head[n]).normalized() for n in self.head}
        self.len = {n: (self.tail[n] - self.head[n]).length for n in self.head}
        for pb in arm.pose.bones:
            pb.rotation_mode = "QUATERNION"
        # leg facts
        self.leg = {}
        for k in G.LEGS:
            names = leg_bones(k)
            up, lo_, can, foot = names[-4:]
            top = self.head[up]
            mid = self.head[lo_]
            K = self.head[can]
            F = self.head[foot]
            axis = (K - top).normalized()
            pole = (mid - top) - axis * (mid - top).dot(axis)
            if pole.length < 1e-4 * self.H:
                pole = FWD.copy() if k not in G.FRONT else -FWD
            self.leg[k] = {"names": names, "up": up, "lo": lo_, "can": can, "foot": foot,
                           "l1": self.len[up], "l2": self.len[lo_], "l3": self.len[can],
                           "pole": pole.normalized(), "F": F.copy(), "toe": self.tail[foot].copy(),
                           "length": (F - top).length + 0.0}
        self.leg_len = float(np.mean([(self.leg[k]["F"].z - self.info["ground"]) +
                                      (self.head[self.leg[k]["up"]].z - self.leg[k]["F"].z) for k in G.LEGS]))
        self.hip_height = float(np.mean([self.head[self.leg[k]["up"]].z - self.info["ground"] for k in G.LEGS]))
        self.mid = (self.head["Hips"] + self.tail["Spine2"]) / 2

    def fk(self, D, root):
        """World head positions from world rotations D; a bone not posed yet follows its parent."""
        pos, full = {}, {}
        for n, p in QUAD_BONES:
            full[n] = D.get(n, full[p] if p else Quaternion())
            pos[n] = root.copy() if p is None else pos[p] + full[p] @ (self.head[n] - self.head[p])
        return pos

    @staticmethod
    def turn(D, parent, rest_dir, new_dir):
        cur = D[parent] @ rest_dir
        return (cur.rotation_difference(new_dir) @ D[parent]).normalized()

    def solve_leg(self, D, pos, k, F, alpha, curl, stats, scap=0.0):
        L = self.leg[k]
        names = L["names"]
        if k in G.FRONT:
            sc = names[0]
            D[sc] = (q(XAX, scap) @ D["Spine2"]).normalized()
            pos[L["up"]] = pos[sc] + D[sc] @ (self.head[L["up"]] - self.head[sc])
            parent = sc
        else:
            pos[L["up"]] = pos["Hips"] + D["Hips"] @ (self.head[L["up"]] - self.head["Hips"])
            parent = "Hips"
        P0 = pos[L["up"]]
        l1, l2, l3 = L["l1"], L["l2"], L["l3"]
        pole = (D["Hips"] @ L["pole"]).normalized()
        best = None
        # The cannon's angle as asked; if that bends the middle joint the wrong way, it is turned a little at a
        # time toward the safe side until the bend is right.
        for tries in range(16):
            c_dir = (q(XAX, alpha) @ self.dir[L["can"]]).normalized()
            K = F - c_dir * l3
            d_vec = K - P0
            d = d_vec.length
            short = 0.0
            lim = (l1 + l2) * 0.999
            if d > lim:
                short = d - lim
                K = P0 + d_vec.normalized() * lim
                d = lim
            d = max(d, abs(l1 - l2) + 1e-5)
            u = (K - P0).normalized()
            v = pole - u * pole.dot(u)
            v = v.normalized() if v.length > 1e-6 else FWD.copy()
            ca = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)))
            mid = P0 + (u * ca + v * math.sqrt(1 - ca * ca)) * l1
            Fr = K + c_dir * l3
            if k in G.FRONT:
                ok = G._bend(np.array(mid), np.array(K), np.array(Fr)) >= -0.002 * self.H
                step = 3.0
            else:
                ok = G._bend(np.array(mid), np.array(K), np.array(Fr)) <= 0.0
                step = -3.0
            best = (mid, K, c_dir, Fr, short)
            if ok:
                break
            alpha += step
        mid, K, c_dir, Fr, short = best
        if not ok:
            stats["leg_fix_failed"] += 1
        D[L["up"]] = self.turn(D, parent, self.dir[L["up"]], (mid - P0).normalized())
        D[L["lo"]] = self.turn(D, L["up"], self.dir[L["lo"]], (K - mid).normalized())
        D[L["can"]] = self.turn(D, L["lo"], self.dir[L["can"]], c_dir)
        D[L["foot"]] = self.turn(D, L["can"], self.dir[L["foot"]], (q(XAX, curl) @ self.dir[L["foot"]]).normalized())
        return short

    def toe_clear(self, k, F, curl):
        """Raise the fetlock goal so a curled foot's toe never goes below where it stands at rest (the heel lifts
        off the ground at the end of a step instead of the toe digging in)."""
        L = self.leg[k]
        toe = F + q(XAX, curl) @ (L["toe"] - L["F"])
        if toe.z < L["toe"].z:
            F = F + Vector((0, 0, L["toe"].z - toe.z))
        return F

    def pose_legs(self, D, root, goals, stats):
        """Solve every leg; if a planted foot can't reach the ground, the body comes down until it does
        (planted feet never float). goals: [(leg, fetlock goal, cannon angle, foot curl, shoulder blade, planted)].
        Returns the root position used."""
        for attempt in range(4):
            pos = self.fk(D, root)
            need, worst = 0.0, 0.0
            for k, F, alpha, curl, scap, planted in goals:
                short = self.solve_leg(D, pos, k, F, alpha, curl, stats, scap=scap)
                worst = max(worst, short)
                if planted:
                    need = max(need, short)
            if need <= 1e-6 * self.H or attempt == 3:
                break
            root = root - Vector((0, 0, need * 1.15))
        stats["reach_short_max"] = max(stats["reach_short_max"], worst / self.H)
        stats["planted_short_max"] = max(stats.get("planted_short_max", 0.0), need / self.H)
        return root

    def body(self, D, pitch=0.0, yaw=0.0, roll=0.0, flex=0.0, lift=Vector()):
        """Torso rotation (about its middle, degrees) and the root's position for it."""
        Rb = (q(UP, yaw) @ q(FWD, roll) @ q(XAX, pitch)).normalized()
        D["Hips"] = Rb
        D["Spine"] = (q(XAX, flex) @ Rb).normalized()
        D["Spine1"] = (q(XAX, flex) @ D["Spine"]).normalized()
        D["Spine2"] = (q(XAX, flex) @ D["Spine1"]).normalized()
        c = self.mid
        h = self.head["Hips"]
        return h + (c - h) - Rb @ (c - h) + lift

    def neck(self, D, nod=0.0, turn=0.0):
        D["Neck"] = (q(UP, turn * 0.5) @ q(XAX, nod * 0.6) @ D["Spine2"]).normalized()
        D["Neck1"] = (q(UP, turn * 0.3) @ q(XAX, nod * 0.4) @ D["Neck"]).normalized()
        D["Head"] = (q(UP, turn * 0.2) @ D["Neck1"]).normalized()

    def tail_pose(self, D, t, swing=8.0, raise_=0.0, speed=1.0):
        prev = "Hips"
        for i, n in enumerate(("Tail", "Tail1", "Tail2")):
            s = swing * math.sin(2 * math.pi * (t * speed - 0.08 * i))
            D[n] = (q(UP, s * (0.5 + 0.3 * i)) @ q(XAX, raise_ * (0.6 if i == 0 else 0.25)) @ D[prev]).normalized()
            prev = n


def key_pose(rig, frame, D, root):
    arm = rig.arm
    for n, p in QUAD_BONES:
        pb = arm.pose.bones[n]
        Rb = rig.R[n]
        Dp = D[p] if p else Quaternion()
        pb.rotation_quaternion = (Rb.inverted() @ Dp.inverted() @ D[n] @ Rb).normalized()
        pb.keyframe_insert("rotation_quaternion", frame=frame, group=n)
    pb = arm.pose.bones["Hips"]
    pb.location = rig.R["Hips"].inverted() @ (root - rig.head["Hips"])
    pb.keyframe_insert("location", frame=frame, group="Hips")


def new_stats():
    return {"frames": 0, "wrong_bends": 0, "leg_fix_failed": 0, "reach_short_max": 0.0, "pinned_slide_max": 0.0,
            "below_ground": 0}


def check_pose(rig, D, root, stats, pins=None):
    """Wrong-way bends and pinned feet, from the posed joint positions."""
    pos = rig.fk(D, root)
    H = rig.H
    for k in G.LEGS:
        L = rig.leg[k]
        n = L["names"]
        P = lambda b: np.array(pos[b])  # noqa: E731
        F = pos[L["foot"]]
        if k in G.FRONT:
            # shoulder, elbow, knee, fetlock: the elbow behind the shoulder-knee line, the knee straight or forward
            if G._bend(P(n[1]), P(n[2]), P(n[3])) > 0.002 * H or G._bend(P(n[2]), P(n[3]), P(n[4])) < -0.004 * H:
                stats["wrong_bends"] += 1
        else:
            if G._bend(P(n[0]), P(n[1]), P(n[2])) < -0.002 * H or G._bend(P(n[1]), P(n[2]), P(n[3])) > 0.002 * H:
                stats["wrong_bends"] += 1
        toe = F + D[L["foot"]] @ (rig.tail[L["foot"]] - rig.head[L["foot"]])
        if min(F.z, toe.z) < rig.info["ground"] - 0.01 * H:
            stats["below_ground"] += 1
        if pins and pins.get(k) is not None:
            slide = Vector((F.x - pins[k].x, F.y - pins[k].y)).length / H
            stats["pinned_slide_max"] = max(stats["pinned_slide_max"], slide)


# ---------------------------------------------------------------- clips
def gait_clip(rig, name):
    g = G.GAITS[name]
    leg = rig.hip_height
    N = G.cycle_frames(name, leg)
    S = G.stride_length(name, leg)
    # never a stride the legs can't reach: at most what the shortest leg covers while staying 6% bent
    for k in G.LEGS:
        L = rig.leg[k]
        top = rig.head[L["up"]]
        # how far the leg reaches from its top joint (cannon upright), with the body lowered by the gait's drop
        reach = (L["l1"] + L["l2"]) * 0.985 + L["l3"]
        dz = top.z - L["F"].z - g["hips_drop"] * leg
        horiz = math.sqrt(max(reach * reach - dz * dz, 0.0))
        S = min(S, 2 * max(horiz, 0.05 * rig.H))
    sup = G.support(name)
    bob = G.normalise(sup["all"])
    pitch = G.normalise(sup["front"] - sup["hind"])
    nod = G.normalise(sup["front"])
    stats = new_stats()
    stats["stride"] = round(S / rig.H, 4)

    def at(arr, t):
        x = (t % 1.0) * len(arr)
        i = int(x) % len(arr)
        j = (i + 1) % len(arr)
        f = x - int(x)
        return float(arr[i] * (1 - f) + arr[j] * f)

    frames = []
    for f in range(N + 1):
        t = f / N
        D = {}
        lift = Vector((0, 0, -g["hips_drop"] * leg - 0.5 * g["bob"] * leg * at(bob, t)))
        root = rig.body(D, pitch=0.5 * g["pitch"] * at(pitch, t), flex=0.25 * g["pitch"] * at(pitch, t), lift=lift)
        rig.neck(D, nod=0.5 * g["nod"] * at(nod, t))
        rig.tail_pose(D, t, swing=6.0 if name != "Gallop" else 4.0, raise_=6.0 * (g["lift"] / 0.07 - 1))
        goals = []
        for k in G.LEGS:
            L = rig.leg[k]
            on, u = G.foot_phase(t, g["phase"][k], g["duty"])
            F0 = L["F"]
            fold_f, fold_h = g["fold"]
            if on:
                y = -S / 2 + S * u
                F = Vector((F0.x, F0.y + y, F0.z))
                curl = 25.0 * smoothstep((u - 0.75) / 0.25)  # the heel lifts as the foot leaves the ground
                fold = 0.0
            else:
                y = S / 2 - S * smoothstep(u)
                F = Vector((F0.x, F0.y + y, F0.z + g["lift"] * leg * math.sin(math.pi * u)))
                curl = (55.0 if k in G.FRONT else 40.0) * math.sin(math.pi * min(1.0, u * 1.15))
                bend = math.sin(math.pi * u) ** 1.2
                fold = (fold_f if k in G.FRONT else -fold_h) * bend
            F = rig.toe_clear(k, F, curl)
            lean = math.degrees(math.atan2(y, max(leg, 1e-6))) * (0.7 if k in G.FRONT else 0.35)
            scap = -0.25 * math.degrees(math.atan2(y, max(leg, 1e-6))) if k in G.FRONT else 0.0
            goals.append((k, F, lean + fold, curl, -scap, on))
        root = rig.pose_legs(D, root, goals, stats)
        check_pose(rig, D, root, stats)
        stats["frames"] += 1
        frames.append((D, root))
    return frames, stats


def idle_clip(rig):
    N = 120
    stats = new_stats()
    leg = rig.hip_height
    frames = []
    for f in range(N + 1):
        t = f / N
        D = {}
        breath = 0.5 * (1 - math.cos(2 * math.pi * 2 * t))
        lift = Vector((0.006 * leg * math.sin(2 * math.pi * t), 0, -0.006 * leg * breath))
        root = rig.body(D, pitch=0.6 * breath, roll=1.2 * math.sin(2 * math.pi * t), lift=lift)
        rig.neck(D, nod=10 * 0.5 * (1 - math.cos(2 * math.pi * t)), turn=9 * math.sin(2 * math.pi * t + 1.0))
        rig.tail_pose(D, t, swing=12.0, speed=2.0)
        pins = {k: rig.leg[k]["F"].copy() for k in G.LEGS}  # planted: pinned where it stands
        root = rig.pose_legs(D, root, [(k, pins[k], 0.0, 0.0, 0.0, True) for k in G.LEGS], stats)
        check_pose(rig, D, root, stats, pins)
        stats["frames"] += 1
        frames.append((D, root))
    return frames, stats


def jump_clip(rig):
    """Gather, take off from the hind legs, fly with the legs tucked, land on the front feet, then the hind."""
    leg = rig.hip_height
    N = max(30, int(round(1.6 * math.sqrt(leg / G.REF_LEG) * FPS)))
    # t, rise (share of the leg), pitch (deg, + is nose down), front tuck, hind tuck
    body = [(0.0, 0.0, 0.0), (0.16, -0.07, 3.0), (0.28, 0.06, -20.0), (0.40, 0.30, -14.0), (0.50, 0.40, 0.0),
            (0.60, 0.25, 12.0), (0.68, 0.03, 9.0), (0.78, -0.06, -2.0), (0.90, -0.01, 0.0), (1.0, 0.0, 0.0)]
    # per foot: (t, on ground 1/0, y offset, z offset (share of the leg), cannon fold deg)
    front = [(0.0, 1, 0, 0, 0), (0.22, 1, 0, 0, 0), (0.30, 0, -0.05, 0.30, 110), (0.45, 0, -0.08, 0.36, 125),
             (0.58, 0, -0.18, 0.12, 30), (0.66, 1, 0, 0, 0), (1.0, 1, 0, 0, 0)]
    hind = [(0.0, 1, 0, 0, 0), (0.34, 1, 0, 0, 0), (0.42, 0, 0.12, 0.10, -20), (0.52, 0, 0.0, 0.30, -60),
            (0.66, 0, -0.08, 0.18, -30), (0.76, 1, 0, 0, 0), (1.0, 1, 0, 0, 0)]
    stats = new_stats()
    frames = []
    for f in range(N + 1):
        t = f / N
        D = {}
        rise, pitch = keys_at(body, t)
        root = rig.body(D, pitch=pitch, lift=Vector((0, 0, rise * leg)))
        rig.neck(D, nod=-0.6 * pitch)
        rig.tail_pose(D, t, swing=4.0, raise_=18.0 * max(0.0, rise / 0.4))
        pins = {}
        goals = []
        for k in G.LEGS:
            track = front if k in G.FRONT else hind
            seg = next(i for i in range(len(track) - 1) if track[i][0] <= t <= track[i + 1][0] or i == len(track) - 2)
            a, b = track[seg], track[seg + 1]
            planted = a[1] == 1 and b[1] == 1
            _, dy, dz, fold = keys_at([(p[0], *p[1:]) for p in track], t)
            L = rig.leg[k]
            if planted:
                F = L["F"].copy()
                pins[k] = F.copy()
                curl = 0.0
            else:
                # in the air the foot is carried with the body (its offset is in the body's frame)
                local = L["F"] + Vector((0, dy * leg, dz * leg)) - rig.head["Hips"]
                F = root + D["Hips"] @ local
                F.z = max(F.z, L["F"].z)
                curl = 45.0 * min(1.0, dz / 0.15) if dz > 0 else 0.0
                F = rig.toe_clear(k, F, curl)
            goals.append((k, F, fold, curl, 0.0, planted))
        root = rig.pose_legs(D, root, goals, stats)
        check_pose(rig, D, root, stats, pins)
        stats["frames"] += 1
        frames.append((D, root))
    return frames, stats


def bake(rig, name, frames):
    arm = rig.arm
    act = bpy.data.actions.new(name)
    act.use_fake_user = True
    arm.animation_data.action = act
    for i, (D, root) in enumerate(frames):
        key_pose(rig, i + 1, D, root)
    track = arm.animation_data.nla_tracks.new()
    track.name = name
    track.strips.new(name, 1, act)
    arm.animation_data.action = None
    return act


# ---------------------------------------------------------------- stretch check
def use_action(arm, act):
    ad = arm.animation_data
    ad.action = act
    if act is not None and hasattr(ad, "action_slot") and getattr(act, "slots", None) and ad.action_slot is None:
        ad.action_slot = act.slots[0]


def stretch(obj, arm, acts, E, rest_len, H, samples=6):
    """Per clip: how much the mesh's edges stretch in its frames (99.9th percentile and max of length/rest)."""
    out = {}
    scene = bpy.context.scene
    tracks = list(arm.animation_data.nla_tracks)
    for t in tracks:
        t.mute = True
    for act in acts:
        use_action(arm, act)
        f0, f1 = act.frame_range
        worst99 = worst = visible = grow_max = 0.0
        for i in range(samples):
            fr = int(round(f0 + (f1 - f0) * i / max(samples - 1, 1)))
            scene.frame_set(fr)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            me = ev.to_mesh()
            n = len(me.vertices)
            co = np.empty(n * 3)
            me.vertices.foreach_get("co", co)
            ev.to_mesh_clear()
            co = co.reshape(-1, 3)
            ln = np.linalg.norm(co[E[:, 0]] - co[E[:, 1]], axis=1)
            keep = rest_len > 0.25 * float(np.median(rest_len))  # slivers' ratios mean nothing
            r = ln[keep] / rest_len[keep]
            worst99 = max(worst99, float(np.percentile(r, 99.9)))
            worst = max(worst, float(r.max()))
            # visibly stretched: at least half as long again, and grown by more than 0.5% of the height
            grown = (ln - rest_len) / H
            vis = (ln > 1.5 * rest_len) & (grown > 0.005)
            visible = max(visible, float(vis.mean()))
            grow_max = max(grow_max, float(grown.max()))
            if DEBUG and act.name == DEBUG_CLIP:
                top = np.argsort(r)[-300:]
                ek = E[keep][top]
                DEBUG_OUT.setdefault(act.name, []).append({"frame": fr, "edges": [[float(x) for x in V0[e[0]]] + [float(r[t])] for e, t in zip(ek, top)]})
        out[act.name] = {"p999": round(worst99, 3), "max": round(worst, 3), "visible": round(visible, 6),
                         "grow_max": round(grow_max, 4)}
    use_action(arm, None)
    for t in tracks:
        t.mute = False
    return out


STRETCH_LIMIT = 0.015  # at most this share of the mesh's edges visibly stretched in any checked frame


def worst_visible(st):
    return max(v["visible"] for v in st.values())
DEBUG = os.environ.get("QUAD_DEBUG")
DEBUG_CLIP = os.environ.get("QUAD_DEBUG_CLIP", "Trot")
DEBUG_OUT = {}
V0 = None  # 99.9% of edges stay under this share of their rest length


# ---------------------------------------------------------------- main
def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--level", default=None, help="force a skin level (soft, medium, firm)")
    a = ap.parse_args(argv)

    obj = load_mesh(a.src)
    J, info = find_shape(obj)
    H = info["H"]
    arm = build_armature(J, H)
    V = verts(obj)
    E = edges_of(obj)
    rest_len = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    global V0
    V0 = V
    obj.parent = arm
    obj.matrix_parent_inverse = arm.matrix_world.inverted()
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    bpy.context.scene.render.fps = FPS

    rig = Rig(arm, info)
    arm.animation_data_create()
    made, checks = [], {}
    for name in ("Idle", "Walk", "Trot", "Canter", "Gallop", "Jump"):
        if name == "Idle":
            frames, st = idle_clip(rig)
        elif name == "Jump":
            frames, st = jump_clip(rig)
        else:
            frames, st = gait_clip(rig, name)
        st["reach_short_max"] = round(st["reach_short_max"], 4)
        st["planted_short_max"] = round(st.get("planted_short_max", 0.0), 5)
        st["pinned_slide_max"] = round(st["pinned_slide_max"], 5)
        st["duration"] = round((len(frames) - 1) / FPS, 3)
        checks[name] = st
        made.append(bake(rig, name, frames))
    for pb in arm.pose.bones:
        pb.rotation_quaternion = Quaternion()
        pb.location = Vector()

    # skin: softest weights whose posed mesh stays within the stretch limit
    levels = [lv for lv in LEVELS if a.level in (None, lv[0])]
    tried = {}
    chosen = None
    for lname, sigma, rounds in levels:
        W, names = compute_weights(V, E, arm, info, sigma, rounds)
        apply_weights(obj, W, names)
        st = stretch(obj, arm, made, E, rest_len, H)
        tried[lname] = st
        worst = worst_visible(st)
        chosen = (lname, st, W, names)
        if worst <= STRETCH_LIMIT:
            break
    # none passed: keep the level that stretched least
    if worst_visible(chosen[1]) > STRETCH_LIMIT and len(tried) > 1:
        best = min(tried, key=lambda n: worst_visible(tried[n]))
        if best != chosen[0]:
            sigma, rounds = next((s, r) for n, s, r in LEVELS if n == best)
            W, names = compute_weights(V, E, arm, info, sigma, rounds)
            apply_weights(obj, W, names)
            chosen = (best, tried[best], W, names)
    infl = int((chosen[2] > 0).sum(1).max())

    report = {"kind": "quadruped", "source": "quadruped", "turned": info["turn"], "faces": len(obj.data.polygons),
              "height": H, "bones": [b.name for b in arm.data.bones], "clips": [m.name for m in made],
              "weights": chosen[0], "weights_tried": tried, "stretch": chosen[1], "max_influences": infl,
              "coverage": round(float(((chosen[2] > 0).sum(1) > 0).mean()), 4), "checks": checks,
              "stretch_limit": STRETCH_LIMIT, "leg_tops": info["leg_tops"], "tail_verts": info["tail_verts"],
              "wrong_bends_rest": info["wrong_bends_rest"], "hip_height": round(rig.hip_height, 4),
              "joints": {n: [round(float(c), 4) for c in J[n][0]] + [round(float(c), 4) for c in J[n][1]]
                         for n, _ in QUAD_BONES}, "repaired": []}

    for o in bpy.context.scene.objects:
        o.select_set(o in (arm, obj))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(
        filepath=a.out, export_format="GLB", use_selection=True,
        export_animations=True, export_animation_mode="ACTIONS", export_skins=True,
        export_force_sampling=True, export_frame_range=False, export_reset_pose_bones=True,
        export_def_bones=False, export_optimize_animation_size=False,
    )
    with open(a.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    if DEBUG:
        with open(DEBUG, "w", encoding="utf-8") as f:
            json.dump(DEBUG_OUT, f)
    print("quad_build: wrote", a.out, report["weights"], json.dumps(report["stretch"]))


if __name__ == "__main__":
    main()
