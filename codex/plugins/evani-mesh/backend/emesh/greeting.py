"""Fit a two-second greeting to a named Y-up biped.

The elbow has one held position control. The forearm swings about it, and
the wrist follows two frames later. The same curves drive preview and export.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial.transform import Rotation as R

from .analysis import primitive_data, attributes
from .biped import Biped, rotations
from .interactions import turn
from .layers import apply_offsets, edit_info
from .motion import FPS, Rig

X, Y, Z = np.eye(3)


def unit(x):
    length = np.linalg.norm(x)
    if length < 1.e-8:
        raise ValueError("A wave needs a distinct shoulder, elbow and wrist.")
    return x / length


def frame(x, y):
    a = unit(x)
    c = np.cross(a, y)
    if np.linalg.norm(c) < 1.e-5:
        c = np.cross(a, X if abs(a[0]) < .8 else Y)
    c = unit(c)
    return R.from_matrix(np.column_stack((a, np.cross(c, a), c)))


def blend(a, b, weight):
    return R.from_rotvec((b * a.inv()).as_rotvec() * weight) * a


def hand_axes(rig, hand, forearm, reflect, head, shoulder):
    """Estimate the long and thin axes of the bound palm. Fall back to the arm for mittens."""
    thumb = Z if abs(forearm[2]) < .8 else Y
    normal = unit(np.cross(thumb, forearm))
    wrist = rig.joints.index(hand)
    head_index = rig.joints.index(head)
    center = rig.rest_world[head][0, 0, 3]
    breadth = abs(rig.rest_world[shoulder][0, 0, 3] - center)
    clearance = 0.
    points = []
    active = {n["mesh"] for n in rig.nodes if "mesh" in n and "skin" in n}
    for mi, _, attrs, p, _ in primitive_data(rig.glb):
        if mi not in active:
            continue
        if not {"JOINTS_0", "WEIGHTS_0"} <= attrs.keys():
            continue
        j, w = attributes(rig, attrs)
        # A large head or helmet needs a wider gesture than a human face.
        skull = (w * (j == head_index)).sum(1) > .55
        if skull.sum() > 25 and breadth > 1.e-5:
            radius = np.quantile(abs(p[skull, 0] - center), .98)
            clearance = max(clearance, float(np.clip((radius / breadth - .68) / .86, 0., 1.)))
        ids = np.flatnonzero((w * (j == wrist)).sum(1) > .65)
        if len(ids):
            points.append(p[ids[::max(1, len(ids) // 4096)]])
    if not points or sum(map(len, points)) < 32:
        return forearm, normal, clearance
    cloud = np.concatenate(points) @ reflect
    vals, axes = np.linalg.eigh(np.cov(cloud.T))
    if vals[1] < 1.e-12 or vals[0] > .82 * vals[1] or vals[1] > .83 * vals[2]:
        return forearm, normal, clearance
    palm, fingers = axes[:, 0], axes[:, 2]
    if abs(palm @ normal) < .35 or abs(fingers @ forearm) < .78:
        return forearm, normal, clearance
    if palm @ normal < 0:
        palm = -palm
    if fingers @ forearm < 0:
        fingers = -fingers
    return fingers, palm, clearance


def wave(actor, *, mirror=False, speed=1.):
    rig = actor.rig
    side, other = ("Left", "Right") if mirror else ("Right", "Left")
    # Solve once in right-handed character coordinates. Reflect rotations on
    # both sides of their matrices so a left wave remains a proper rotation.
    reflect = np.diag([-1. if mirror else 1., 1., 1.])
    arm, elbow, hand = [actor.bones[side + part] for part in ("Arm", "ForeArm", "Hand")]
    clavicle = actor.bones.get(side + "Shoulder")

    def position(j):
        return reflect @ rig.rest_world[j][0, :3, 3]

    def orient(j):
        return rotations(rig.rest_world[j][0])

    def relative(j, rotation):
        basis = orient(j)
        motion = R.from_matrix(reflect @ rotation.as_matrix() @ reflect)
        return basis.inv() * motion * basis

    upper = unit(position(elbow) - position(arm))
    lower = unit(position(hand) - position(elbow))
    fingers, palm, clear = hand_axes(rig, hand, lower, reflect, actor.bones["Head"], arm)
    duration = 2. / speed
    count = round(duration * FPS)
    times = np.linspace(0., duration, count + 1)
    keys = []

    def key(j, k, q, owner=None):
        keys.append(dict(node=j, owner=j if owner is None else owner,
                         mode="rotate" if owner is None else "move",
                         frame=int(k), scope="clip", blend=0, rotation=q.as_quat().tolist()))

    # Small clavicle elevation, with the elbow below the shoulder. Lifting
    # the whole arm and hand in the same direction makes the palm point out.
    lift = R.identity()
    if clavicle is not None and rig.parents.get(arm) == clavicle:
        lift = R.from_euler("z", -12., degrees=True)
        key(clavicle, 0, relative(clavicle, lift))
    upper_dir = unit(np.array([-.77 - .15 * clear, -.33 + .07 * clear, .54 - .23 * clear]))
    neutral = unit(np.array([.045 - .69 * clear, .96, .265]))
    socket = frame(upper_dir, neutral) * frame(upper, Z).inv()
    humerus = blend(turn(upper, upper_dir), socket, .34)
    # A directly linked rig can expose the shoulder adjustment as a draggable elbow key.
    owner = elbow if rig.parents.get(elbow) == arm else None
    key(arm, 0, relative(arm, lift.inv() * humerus), owner)
    amounts = (.85, -1., 1., -.91, .92, -.86, .85)
    for k, amount in zip(np.rint(np.linspace(0, count, 7)).astype(int), amounts):
        direction = unit(np.array([.034 - .69 * clear + (.225 - .09 * clear) * amount, .96, .27 - .036 * amount]))
        tips = unit(np.array([.035 - .35 * clear + .38 * amount, .96, .153 + .053 * amount]))
        bend = turn(upper_dir, direction) * humerus * turn(lower, upper)
        aimed = frame(direction, np.array([-.03, 0., 1.])) * frame(lower, palm).inv()
        forearm = blend(bend, aimed, .73)
        wrist = frame(tips, np.array([-.04 + .115 * amount, 0., 1.])) * frame(fingers, palm).inv()
        key(elbow, k, relative(elbow, humerus.inv() * forearm))
        delay = max(1, round(2 / speed)) if 0 < k < count else 0
        key(hand, k + delay, relative(hand, forearm.inv() * wrist))

    # Relax a T-pose's unused arm. A naturally hanging arm needs no offset.
    a, e, h = [actor.bones[other + part] for part in ("Arm", "ForeArm", "Hand")]
    rest = unit(position(e) - position(a))
    if rest[1] > -.83:
        relaxed = turn(rest, unit(np.array([.25, -1., .015])))
        wrist = turn(unit(position(h) - position(e)), unit(np.array([.22, -1., .25])))
        key(a, 0, relative(a, relaxed))
        key(e, 0, relative(e, relaxed.inv() * wrist))
    for label, start, middle in (("Spine2", (.35, .8, -1.4), (-.8, 1.6, -1.9)),
                                 ("Head", (1., -3., -.8), (-1., -1., -2.))):
        j = actor.bones.get(label)
        if j is not None:
            for k, angles in ((0, start), (count // 2, middle), (count, start)):
                key(j, k, relative(j, R.from_euler("xyz", angles, degrees=True)))
    pose = rig.sample(None, times)
    changed = apply_offsets(rig, pose, keys, count)
    # The editor's neutral source has a fixed duration. At other speeds the
    # baked clip is a normal editable source, without stale timing metadata.
    recipe = edit_info(rig, None, keys, [], count) if speed == 1. else None
    return times, pose, changed, recipe


def add_starter(path):
    """Append the fitted Wave after the Blender skeleton has been exported."""
    rig = Rig(path)
    times, pose, changed, recipe = wave(Biped(rig))
    rig.write_pose(path, "Wave", None, times, pose, changed, edits=recipe)
