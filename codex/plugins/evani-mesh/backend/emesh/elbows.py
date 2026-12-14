"""Inspect local elbow compression independently of the global edge stretch test."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .motion import Rig, FPS, display_name
from .shoulder import fade


def normalized(v):
    return v / max(float(np.linalg.norm(v)), 1.e-10)


def blend(offset, direction, inward, length):
    """Short falloff on the outside, longer on the inside where skin folds together."""
    along = offset @ direction
    depth = offset @ inward
    width = length * (.285 + .415 * fade(depth / length, -.215, .165))
    return fade(along / width, -1., 1.)


def normals(points, faces):
    xyz = points[faces]
    n = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    areas = np.maximum(1.e-16, np.linalg.norm(n, axis=1))
    return n / areas[:, None], areas


class Section:
    """A small part of a continuous skin where two adjacent bones dominate."""

    def __init__(self, side, arm, elbow, origin, axis, length, ids, points, faces, joints, weights):
        self.side, self.arm, self.elbow = side, arm, elbow
        self.axis, self.length = axis, length
        self.offset = points[ids].astype(float) - origin
        self.ids, self.faces = ids, faces
        self.joints, self.weights = joints[ids], weights[ids]
        self.points = np.column_stack((points[ids], np.ones(len(ids))))
        self.n, self.area = normals(points[ids], faces)

    def test(self, matrix, joints, weights, *, vertices=False):
        deformed = np.einsum("ij,ijkl,il->ik", weights, matrix[joints][:, :, :3], self.points)
        n, area = normals(deformed, self.faces)
        upper = Rotation.from_matrix(matrix[self.arm, :3, :3])
        lower = Rotation.from_matrix(matrix[self.elbow, :3, :3])
        fraction = (weights * (joints == self.elbow)).sum(1)[self.faces].mean(1)
        reference = upper * Rotation.from_rotvec((upper.inv()*lower).as_rotvec()*fraction[:, None])
        # A strongly bent face can rotate in world space without folding. Compare
        # its direction with that of a rigidly rotated patch on the same bones.
        cosine = np.einsum("ij,ij->i", n, reference.apply(self.n))
        collapsed = area < .25*self.area
        folded = cosine < 0.
        if vertices:
            return self.ids[np.unique(self.faces[collapsed | folded])][:1200].tolist()
        return int(folded.sum()), int(collapsed.sum()), int((collapsed | folded).sum())

    def propose(self, hinge):
        direction = normalized(self.axis - hinge * (self.axis @ hinge))
        direction = normalized(.88*direction + .12*self.axis)
        inward = normalized(np.cross(hinge, direction))
        use = (self.joints == self.arm) | (self.joints == self.elbow)
        amount = (self.weights*use).sum(1)
        rate = fade(amount, .56, .85)
        t = blend(self.offset, direction, inward, self.length)
        # Fade out before either neighboring joint. Retain all other influences.
        rate *= 1. - fade(abs(self.offset @ self.axis)/self.length, .51, .735)
        present = (self.weights*(self.joints == self.elbow)).sum(1)
        fore = np.clip(present*(1.-rate) + amount*rate*t, 0., amount)
        w = np.column_stack((np.where(use, 0., self.weights), amount-fore, fore))
        j = np.column_stack((self.joints, np.full(len(use), self.arm), np.full(len(use), self.elbow)))
        order = np.argsort(-w, axis=1, kind="stable")[:, :4]
        j, w = np.take_along_axis(j, order, 1), np.take_along_axis(w, order, 1)
        w[w <= 1.e-7] = 0.
        j[w == 0.] = 0
        w /= np.maximum(1.e-12, w.sum(1, keepdims=True))
        return j, w

    def inspect(self, matrices, frames):
        a = Rotation.from_matrix(matrices[:, self.arm, :3, :3])
        e = Rotation.from_matrix(matrices[:, self.elbow, :3, :3])
        turns = (a.inv()*e).as_rotvec()
        bends = np.linalg.norm(turns, axis=1)
        peak = int(bends.argmax())
        if bends[peak] < np.deg2rad(50):
            return None
        # Include the greatest bend and samples across the action.
        probes = np.unique(np.r_[peak, np.linspace(0, len(matrices)-1, 7).round().astype(int)])
        current = [self.test(matrices[i], self.joints, self.weights) for i in probes]
        worst = int(np.argmax([s[2] for s in current]))
        folded, compressed, count = current[worst]
        if count < max(5, .003*len(self.faces)):
            return None
        at = probes[worst]
        report = dict(side=self.side, folded=folded, compressed=compressed, affected=count,
                      frame=round(int(at)*frames/(len(matrices)-1)), repairable=False,
                      vertices=self.test(matrices[at], self.joints, self.weights, vertices=True))
        # Avoid guessing when the motion is dominated by twist.
        hinge = normalized(turns[bends >= .72*bends[peak]].mean(0))
        if abs(hinge @ self.axis) > .62 or np.linalg.norm(hinge) < .99:
            return report, None
        j, w = self.propose(hinge)
        after = [self.test(matrices[i], j, w) for i in probes]
        if (max(s[2] for s in after) <= .4*count and
                max(s[0] for s in after) <= max(s[0] for s in current)):
            report.update(repairable=True, estimated_after=max(s[2] for s in after))
            return report, (j, w)
        return report, None


def sections(rig, p, f, joints, weights):
    """Limit to named, directly connected arms, in a single bind-space mesh."""
    if len(rig.doc["meshes"]) != 1 or len(rig.doc["meshes"][0]["primitives"]) != 1:
        return []
    names = {re.sub("[^a-z0-9]", "", n.lower()).removeprefix("mixamorig"): i
             for i, n in enumerate(rig.names.values())}
    result = []
    rest = np.stack([rig.rest_world[j][0] for j in rig.joints])
    for side in ("Right", "Left"):
        labels = [side.lower()+key for key in ("arm", "forearm", "hand")]
        if not all(name in names for name in labels):
            continue
        arm, elbow, hand = [names[n] for n in labels]
        if any(rig.parents.get(rig.joints[b]) != rig.joints[a] for a, b in ((arm, elbow), (elbow, hand))):
            continue
        if not np.allclose(rest[[arm, elbow]] @ rig.bind[[arm, elbow]], np.eye(4), atol=1.e-4):
            continue
        a, b, c = rest[[arm, elbow, hand], :3, 3]
        length = min(np.linalg.norm(b-a), np.linalg.norm(c-b))
        if length < 1.e-5 or np.linalg.norm(c-a) < 1.3*length:
            continue
        axis = normalized(c-a)
        offset = p-b
        along = offset @ axis
        radius = np.linalg.norm(offset - along[:, None]*axis, axis=1)
        amount = (weights*((joints == arm) | (joints == elbow))).sum(1)
        mask = (radius < .56*length) & (abs(along) < .75*length) & (amount > .56)
        near = mask & (abs(along) < .40*length) & (amount > .9)
        faces = f[near[f].all(1)]
        if len(faces) < 40 or len(faces) > 50000:
            continue
        _, area = normals(p, faces)
        faces = faces[area > 1.e-7 * float(np.ptp(p[:, 1]))**2]
        if len(faces) < 40:
            continue
        ids = np.flatnonzero(mask)
        result.append(Section(side, arm, elbow, b, axis, length, ids, p, np.searchsorted(ids, faces), joints, weights))
    return result


def _update(rig, target, matrices, frames):
    from .analysis import primitive_data, attributes, patch_accessor, CT
    from .colour_match import _write_glb
    reports = []
    binary = bytearray(rig.glb.bin)
    for _, _, attrs, p, f in primitive_data(rig.glb):
        if not {"JOINTS_0","WEIGHTS_0"} <= attrs.keys() or "JOINTS_1" in attrs:
            continue
        j, w = attributes(rig, attrs)
        for part in sections(rig, p, f, j, w):
            result = part.inspect(matrices, frames)
            if result is None or result[1] is None:
                continue
            report, (ids, weights) = result
            report.pop("vertices", None)
            kind = rig.doc["accessors"][attrs["WEIGHTS_0"]]["componentType"]
            if kind != 5126:
                weights[weights <= .5 / np.iinfo(CT[kind]).max] = 0.
                weights /= np.maximum(1.e-12, weights.sum(1, keepdims=True))
                ids[weights == 0.] = 0
            j[part.ids], w[part.ids] = ids, weights
            reports.append(report)
        if reports:
            patch_accessor(rig.glb, binary, attrs["JOINTS_0"], j)
            patch_accessor(rig.glb, binary, attrs["WEIGHTS_0"], w)
    if reports:
        _write_glb(target, rig.doc, bytes(binary))
    return reports


def _matrices(rig, pose):
    world = rig.world(pose)
    return (np.stack([world[j] for j in rig.joints], axis=1) @ rig.bind).astype(np.float32)


def check_new_arms(rig, target):
    """Test both sides on a disposable Blender fit, even before its first clip."""
    from .biped import Biped
    from .greeting import wave
    actor = Biped(rig)
    tests = []
    for mirrored in (False, True):
        _, pose, _, _ = wave(actor, mirror=mirrored)
        tests.append(_matrices(rig, pose))
    matrices = np.concatenate(tests)
    return _update(rig, target, matrices, len(matrices)-1)


def repair(path: Path, target: Path, clip):
    """Change only the relevant skin weights. Keep the rig and animation accessors intact."""
    rig = Rig(path)
    ci = rig.clip_id(clip)
    if ci is None:
        raise ValueError("Select an animated clip to check its elbow bends.")
    seconds = rig.duration(ci)
    frames = max(1, round(FPS*seconds))
    times = np.linspace(0, seconds, min(frames+1, 100))
    reports = _update(rig, target, _matrices(rig, rig.sample(ci, times)), frames)
    if not reports:
        raise ValueError("No reliable elbow correction for this clip. Check its bend or pivot instead.")
    return dict(elbows=reports, clip=display_name(rig.clips[ci],ci))
