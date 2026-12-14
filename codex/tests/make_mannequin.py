"""Builds tests/data/mannequin.glb: a simple textured humanoid (glTF Y-up, facing +Z) for rigging tests."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw


def capsule_between(a, b, r):
    a, b = np.array(a, float), np.array(b, float)
    length = np.linalg.norm(b - a)
    cap = trimesh.creation.capsule(height=max(length, 1e-3), radius=r, count=[16, 16])
    # trimesh capsule runs along Z, centred at the origin
    z = np.array([0, 0, 1.0])
    d = (b - a) / length
    axis = np.cross(z, d)
    if np.linalg.norm(axis) < 1e-6:
        R = np.eye(4) if d[2] > 0 else trimesh.transformations.rotation_matrix(np.pi, [1, 0, 0])
    else:
        R = trimesh.transformations.rotation_matrix(np.arccos(np.clip(z @ d, -1, 1)), axis)
    cap.apply_transform(R)
    cap.apply_translation((a + b) / 2)
    return cap


def build() -> trimesh.Trimesh:
    parts = []
    parts.append(trimesh.creation.icosphere(subdivisions=3, radius=0.11).apply_translation([0, 1.66, 0]))
    parts.append(capsule_between([0, 1.45, 0], [0, 1.56, 0], 0.05))
    torso = capsule_between([0, 0.98, 0], [0, 1.38, 0], 0.17)
    torso.apply_scale([1.0, 1.0, 0.65])
    parts.append(torso)
    for s in (1, -1):
        parts.append(capsule_between([0.2 * s, 1.40, 0], [0.33 * s, 1.15, 0.02], 0.05))   # upper arm
        parts.append(capsule_between([0.33 * s, 1.15, 0.02], [0.45 * s, 0.92, 0.05], 0.042))  # forearm
        parts.append(trimesh.creation.icosphere(subdivisions=2, radius=0.055).apply_translation([0.47 * s, 0.86, 0.05]))
        parts.append(capsule_between([0.1 * s, 0.95, 0], [0.11 * s, 0.52, 0.01], 0.075))   # thigh
        parts.append(capsule_between([0.11 * s, 0.52, 0.01], [0.12 * s, 0.1, 0], 0.06))    # shin
        foot = trimesh.creation.box(extents=[0.1, 0.07, 0.24])
        foot.apply_translation([0.12 * s, 0.035, 0.06])
        parts.append(foot)
    mesh = trimesh.util.concatenate(parts)
    # texture: a simple shirt/trousers/skin picture, mapped by height
    tex = Image.new("RGB", (256, 256), (220, 180, 150))
    d = ImageDraw.Draw(tex)
    d.rectangle((0, 70, 255, 150), fill=(60, 110, 190))
    d.rectangle((0, 150, 255, 245), fill=(55, 55, 70))
    d.rectangle((0, 245, 255, 255), fill=(120, 70, 40))
    v = mesh.vertices
    uv = np.stack([0.5 + np.arctan2(v[:, 0], v[:, 2]) / (2 * np.pi), v[:, 1] / 1.8], axis=1)
    mat = trimesh.visual.material.PBRMaterial(baseColorTexture=tex, metallicFactor=0.0, roughnessFactor=0.7)
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    return mesh


if __name__ == "__main__":
    out = Path(__file__).parent / "data" / "mannequin.glb"
    build().export(out)
    print("wrote", out)
