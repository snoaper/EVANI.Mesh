"""Find and isolate a hanging arm that has bound to the side of a shirt.

Use only a complete, single-piece Evani biped. Require a real gap between arm
and trunk over multiple horizontal slices. The gap, seam and joint locations
are measured in normalized bind space, independently on each side.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra


def fade(x, lo, hi):
    u = np.clip((x - lo) / (hi - lo), 0., 1.)
    return u * u * (3. - 2. * u)


def regions(rig, points, joints, weights):
    if (len(rig.joints) != 22 or len(rig.doc["meshes"]) != 1 or
            len(rig.doc["meshes"][0]["primitives"]) != 1 or not 1500 <= len(points) <= 400000):
        return []
    names = {name: i for i, name in enumerate(rig.names.values())}
    if not {"Spine2", "Hips", "Head"} <= names.keys():
        return []
    height = float(np.ptp(points[:, 1]))
    if height < 1.e-6:
        return []
    origins = np.array([rig.rest_world[n][0, :3, 3] for n in rig.joints])
    center = origins[names["Hips"], 0]
    result = []
    for side, sign in (("Right", -1), ("Left", 1)):
        labels = [side + part for part in ("Shoulder", "Arm", "ForeArm", "Hand")]
        if not set(labels) <= names.keys():
            continue
        ids = [names[label] for label in labels]
        _, arm, fore, hand = origins[ids]
        reach = (fore[1] - hand[1]) / height
        # Hands that cross the body or stretch sideways need a different fit.
        if (not .085 < reach < .215 or not .07 < (arm[1] - fore[1]) / height < .21 or
                sign * (hand[0] - fore[0]) < -.01 * height or abs(hand[2] - fore[2]) > .12 * height):
            continue
        lateral = (points[:, 0] - center) * sign / height
        y = (points[:, 1] - hand[1]) / height
        ex = (fore[0] - center) * sign / height
        if not .11 < ex < .23:
            continue
        gaps = []
        for u in np.linspace(.28, 1.08, 12):
            row = np.sort(lateral[(np.abs(y - u * reach) < .0045) & (lateral > ex * .22)])
            if len(row) < 40:
                continue
            mid = (row[1:] + row[:-1]) * .5
            widths = np.where((mid > .42 * ex) & (mid < .96 * ex), np.diff(row), 0.)
            i = int(widths.argmax())
            if i < 10 or i + 12 > len(row) or widths[i] < .008:
                continue
            gaps.append((u * reach, mid[i]))
        if len(gaps) < 9:
            continue
        samples = np.asarray(gaps)
        slope, intercept = np.polyfit(samples[:, 0], samples[:, 1], 1)
        if abs(slope) > .62 or np.max(np.abs(samples[:, 0]*slope+intercept-samples[:, 1])) > .009:
            continue
        gap = slope * reach + intercept
        if not .061 < gap < .142:
            continue
        # Find arm influence on the trunk far below the actual armpit.
        split = np.clip(slope * y + intercept, .97 * gap, 1.42 * gap)
        level = (y > reach * .33) & (y < reach * .97)
        trunk = level & (lateral > gap * .22) & (lateral < split - .0025)
        limb = level & (lateral > split + .0025)
        influence = (weights * np.isin(joints, ids[1:])).sum(1)
        invalid = trunk & (influence > .075)
        if invalid.sum() < 15 or limb.sum() < 50 or np.median(influence[limb]) < .65:
            continue
        result.append(dict(side=side, ids=ids, spine=names["Spine2"], sign=sign, hand=hand, arm=arm,
                           fore=fore, center=center, height=height, reach=reach, gap=gap,
                           slope=slope, intercept=intercept, affected=invalid))
    return result


def stabilize(points, triangles, joints, weights, sides):
    """Diffuse across actual triangle neighbors. Weld UV splits for the solve only."""
    vertices, inv = np.unique(points, axis=0, return_inverse=True)
    inv = inv.ravel()
    face = inv[triangles]
    a, b = face.ravel(), face[:, [1, 2, 0]].ravel()
    edge = np.linalg.norm(vertices[a] - vertices[b], axis=1)
    graph = coo_matrix((edge, (a, b)), shape=(len(vertices), len(vertices))).tocsr()
    graph = graph.maximum(graph.T)
    adjacency = (graph > 0).astype(float)
    degree = np.maximum(1., np.asarray(adjacency.sum(axis=1)).ravel())
    matrix = np.zeros((len(points), 22), np.float32)
    np.add.at(matrix, (np.arange(len(points))[:, None], joints), weights)
    touched = np.zeros(len(points), bool)
    for group in sides:
        shoulder, upper, fore, hand = group["ids"]
        height, reach, gap = group["height"], group["reach"], group["gap"]
        # Express lengths in units of measured forearm height and armpit gap.
        x = group["sign"] * (vertices[:, 0] - group["center"]) / (height * gap)
        v = (vertices[:, 1] - group["hand"][1]) / height
        y = v / reach
        z = (vertices[:, 2] - group["arm"][2]) / height
        arm = (x > 1.18) & (y < 1.88) & (y > .62)
        body = (x < .61) | ((x < .92) & (y < 1.07) & (y > .25))
        body |= (y > 2.37) | ((y > 1.18) & (abs(z) > .067) & (x < 1.05))
        if not arm.any() or not body.any():
            continue
        def distance(seeds):
            lengths = dijkstra(graph, directed=False, indices=np.flatnonzero(seeds), min_only=True, limit=.4*height)
            return np.minimum(.41, lengths / height)
        side_dist, chest_dist = distance(arm), distance(body)
        size = fade(x, .76, 1.27)
        surface = fade(chest_dist - side_dist, -.055, .055)
        surface[(side_dist > .4) & (chest_dist > .4)] = size[(side_dist > .4) & (chest_dist > .4)]
        influence = (size + surface) * .5
        split = np.clip((group["slope"] * v + group["intercept"]) / gap, .97, 1.42)
        shoulder_mix = fade(y, .82, 1.36)
        influence = influence * shoulder_mix + (x > split) * (1.-shoulder_mix)
        cap = fade(y, 1.52, 2.)
        influence = ((1.-cap)*influence + cap*fade(x, .61, 1.76)) * (1.-fade(y, 2.16, 2.69))
        band = (y > .125) & (y < 2.7)
        for _ in range(60):
            influence[band] = (.4*influence + .6*(adjacency @ influence)/degree)[band]
        # Feather into existing weights near the hand and neck. Keep original
        # shoulder motion on the deltoid. The chest stays on its own spine.
        strength = fade(y, .17, .45) * (1.-fade(y, 2.30, 2.69)) * fade(x, 0., .29)
        use = strength[inv] > 1.e-6
        u = inv[use]
        new = matrix[use].copy()
        new[:, [upper, fore, hand]] = 0.
        amount = new.sum(1)
        new /= np.maximum(amount[:, None], 1.e-7)
        torso = fade(x[u], .35, .9) * fade(y[u], .77, 1.30)
        torso[amount < 1.e-6] = 1.
        new *= (1.-torso[:, None])
        new[:, shoulder] += torso
        chest = new[:, shoulder] * (1.-fade(y[u], 1.22, 1.86) * fade(x[u], .33, 1.))
        new[:, shoulder] -= chest
        new[:, group["spine"]] += chest
        part = influence[u]
        new *= 1.-part[:, None]
        upper_fraction = fade(y[u] - .10*(x[u]-1.43), .73, 1.18)
        new[:, upper] = part * upper_fraction
        new[:, fore] = part * (1.-upper_fraction)
        strength = strength[u, None]
        matrix[use] = (1.-strength)*matrix[use] + strength*new
        touched |= use
    idx = np.argsort(-matrix[touched], axis=1, kind="stable")[:, :4]
    amt = np.take_along_axis(matrix[touched], idx, axis=1)
    amt = np.maximum(amt, 0.)
    amt /= np.maximum(amt.sum(1, keepdims=True), 1.e-8)
    joints[touched], weights[touched] = idx, amt
    return sum(int(group["affected"].sum()) for group in sides)


def center_pivots(points, groups):
    """Interior depth estimates for freshly generated armatures only."""
    changes = []
    for group in groups:
        height = group["height"]
        lateral = (points[:, 0] - group["center"]) * group["sign"] / height
        for joint, name, fraction in [("ForeArm", "fore", .70), ("Hand", "hand", .84)]:
            j = group[name]
            y = (j[1] - group["hand"][1]) / height
            split = np.clip(group["slope"]*y+group["intercept"], .97*group["gap"], 1.42*group["gap"])
            mask = (np.abs(points[:, 1]-j[1]) < .0045*height) & (lateral > split)
            if mask.sum() < 30:
                continue
            ends = np.quantile(points[mask], [.02, .98], axis=0)
            center = ends.mean(0)
            offset = center - j
            offset[1] = 0.
            if np.linalg.norm(offset) > .04*height or abs(offset[2]) < .004*height:
                continue
            changes.append(dict(node=group["side"] + joint,
                                position=(j+fraction*offset).tolist()))
    return changes
