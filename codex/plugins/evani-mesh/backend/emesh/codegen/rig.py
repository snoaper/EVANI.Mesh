"""Parts from a rigged character: its bones say what the parts are.

E.Mesh's rig (rig/__init__.py) leaves rigged.glb beside the model: the same mesh with a skeleton and
weights. Each surface point belongs most to one bone; bones are grouped into body parts (the two spine
bones with the hips, the hand with its forearm's own part and so on), the skeleton gives the tree and the
joint each part hangs on, and Left/Right names give the mirrored pairs, whatever the pose.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .fit import transform
from .glbread import Glb

# Bone name (without its side) -> body part. A bone not listed is a part of its own.
GROUPS = {"hips": "hips", "spine": "hips", "spine1": "chest", "spine2": "chest", "shoulder": "chest",
          "neck": "head", "head": "head", "arm": "upper arm", "forearm": "forearm", "hand": "hand",
          "upleg": "thigh", "leg": "shin", "foot": "foot", "toebase": "foot"}
MIDDLE = {"hips", "chest", "head"}     # body parts on the centre line, whatever side their bones are named for
SIDE = re.compile(r"^(left|right)[ _.-]?(.*)$|^(.*?)[ _.-]?(left|right|[lr])$", re.I)


def side_of(name: str) -> tuple[str, str]:
    """('left' | 'right' | '', the bone name without its side, lower case)."""
    m = SIDE.match(name)
    if not m:
        return "", name.lower()
    if m.group(1):
        return m.group(1).lower(), m.group(2).lower()
    side = m.group(4).lower()
    if side in ("l", "r") and not re.search(r"[ _.-][lr]$", name, re.I):
        return "", name.lower()   # a name that just ends in l or r ("Tail")
    return {"l": "left", "r": "right"}.get(side, side), m.group(3).lower()


def read_rig(path: Path):
    """The skinned mesh of a GLB: world points, the bone each belongs most to, bone names, parents, heads."""
    glb = Glb(path)
    doc = glb.j
    if not doc.get("skins"):
        return None
    nodes = doc["nodes"]
    world = [None] * len(nodes)
    parent = [-1] * len(nodes)

    def visit(index, matrix):
        world[index] = matrix @ transform(nodes[index])
        for child in nodes[index].get("children", []):
            parent[child] = index
            visit(child, world[index])

    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        visit(root, np.eye(4))
    points, bones = [], []
    skin_used = None
    for index, node in enumerate(nodes):
        if "mesh" not in node or "skin" not in node or world[index] is None:
            continue
        skin = doc["skins"][node["skin"]]
        joints = skin["joints"]
        inverse = (glb.accessor(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
                   if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(joints), 1, 1)))
        pose = np.stack([world[j] @ inverse[i] for i, j in enumerate(joints)])
        for primitive in doc["meshes"][node["mesh"]]["primitives"]:
            attrs = primitive["attributes"]
            if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                continue
            local = glb.accessor(attrs["POSITION"]).astype(np.float64)
            ids = glb.accessor(attrs["JOINTS_0"], normalize=False).astype(int)
            weights = glb.accessor(attrs["WEIGHTS_0"]).astype(np.float64)
            weights /= np.maximum(weights.sum(axis=1, keepdims=True), 1e-9)
            homogeneous = np.column_stack((local, np.ones(len(local))))
            moved = np.einsum("nk,nkij,nj->ni", weights, pose[ids], homogeneous)[:, :3]
            points.append(moved)
            bones.append(np.asarray(joints)[ids[np.arange(len(ids)), weights.argmax(axis=1)]])
            skin_used = joints
    if not points:
        return None
    joint_set = set(skin_used)
    names = {j: nodes[j].get("name", f"bone{j}") for j in skin_used}
    parents = {}
    for j in skin_used:
        up = parent[j]
        while up >= 0 and up not in joint_set:
            up = parent[up]
        parents[j] = up
    heads = {j: world[j][:3, 3] for j in skin_used}
    return np.concatenate(points), np.concatenate(bones), names, parents, heads


def rig_parts(rig: Path, scene, frame, solid, origin, resolution, axis, centre):
    """Labels for the solid cells and the part table, from the rig. None when the rig cannot be used."""
    from .parts import build_table

    path = Path(rig)
    if path.is_dir():
        path = path / "rigged.glb"
    if not path.is_file():
        return None
    try:
        found = read_rig(path)
    except (OSError, ValueError, KeyError, IndexError, AssertionError, NotImplementedError):
        return None
    if found is None:
        return None
    points, bones, names, parents, heads = found

    def fitted(p):
        p = (np.asarray(p, float) - scene.center) / scene.scale
        return p if frame is None else p @ frame

    points = fitted(points)
    # The rigged mesh must be the model itself, in place: compare their boxes.
    model = scene.triangles.reshape(-1, 3)
    model = model if frame is None else model @ frame
    if (np.abs(points.min(0) - model.min(0)).max() > .05 or np.abs(points.max(0) - model.max(0)).max() > .05):
        return None

    # Bones -> body parts (by name), keeping each side apart.
    group_of, key_of = {}, {}
    for j, name in names.items():
        side, plain = side_of(name)
        group = GROUPS.get(plain, plain)
        key_of[j] = ("" if group in MIDDLE else side, group)
    every = set(key_of.values())
    cells = np.argwhere(solid)
    nearest = cKDTree(points).query(cells / resolution + origin)[1]
    cell_keys = [key_of[b] for b in bones[nearest]]
    counts = {}
    for key in cell_keys:
        counts[key] = counts.get(key, 0) + 1
    # A body part needs enough of the model to be worth its own numbers.
    floor = max(8, .002 * len(cells))

    opposite = {"left": "right", "right": "left"}

    def kept(key):
        # A pair stays a pair: if one side is too small to be a part, neither is.
        other = (opposite.get(key[0], ""), key[1])
        paired = bool(key[0]) and other in every
        return counts.get(key, 0) >= floor and (not paired or counts.get(other, 0) >= floor)

    def top_bone(key):
        members = [j for j in names if key_of[j] == key]
        tops = [j for j in members if parents[j] < 0 or key_of[parents[j]] != key]
        return (tops or members)[0]

    def parent_key(key):
        j = parents[top_bone(key)]
        while j >= 0 and (key_of[j] == key or not kept(key_of[j])):
            j = parents[j]
        return key_of[j] if j >= 0 else None

    keys = sorted((k for k in counts if kept(k)), key=lambda k: -counts[k])
    if len(keys) < 3:
        return None
    # Cells of a dropped part go to the part it hangs on.
    def home(key):
        seen = 0
        while key is not None and not kept(key) and seen < 50:
            key, seen = parent_key(key), seen + 1
        return key if key is not None else keys[0]

    number = {key: i for i, key in enumerate(keys)}
    labels = np.full(solid.shape, -1)
    labels[tuple(cells.T)] = [number[home(key)] for key in cell_keys]
    parent_of, attach_of, label_names = {}, {}, {}
    for key, i in number.items():
        up = parent_key(key)
        parent_of[i] = number[up] if up in number else -1
        attach_of[i] = fitted(heads[top_bone(key)])
        label_names[i] = " ".join(part for part in key if part)
    roots = [i for i, p in parent_of.items() if p < 0]
    for extra in roots[1:]:
        parent_of[extra] = roots[0]
    central = [key[0] == "" for key in keys]
    table = build_table(labels, [True] * len(keys), origin, resolution, None, centre, parent_of, attach_of, label_names)
    for key, i in number.items():
        other = (opposite.get(key[0], ""), key[1])
        table[i]["central"] = central[i]
        if key[0] and other in number:
            table[i]["twin"] = number[other]
    for i, part in enumerate(table):
        twin = table[part["twin"]]
        if part["twin"] != i and part["twin"] > i:
            # A pair shares its ranges, so both sides get the same change.
            for name in ("girth", "slide", "length"):
                part[name] = twin[name] = min(part[name], twin[name])
    return labels, table, [label_names[i] for i in range(len(keys))]
