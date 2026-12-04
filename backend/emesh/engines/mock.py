"""A stand-in engine for tests and UI work without the graphics card: it wraps the picture onto a
rounded box and writes a valid textured GLB. Never used for real generations."""
from __future__ import annotations

import time
from pathlib import Path

from . import Cancelled, ProgressFn


class MockEngine:
    name = "mock"

    def __init__(self):
        self.cancelled = False

    def generate(self, image: str, out_dir: str, settings: dict, progress: ProgressFn) -> dict:
        import numpy as np
        import trimesh
        from PIL import Image

        self.cancelled = False
        t0 = time.time()
        steps = int(settings.get("mock_steps", 5))
        for i in range(steps):
            if self.cancelled:
                raise Cancelled()
            progress(i / steps, "Pretending to shape")
            time.sleep(float(settings.get("mock_delay", 0.05)))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        pic = Image.open(image).convert("RGBA")
        pic.thumbnail((512, 512))
        pic.save(Path(out_dir) / "prepared.png")
        mesh = trimesh.creation.box(extents=(0.8, 0.8, 0.8))
        mesh = mesh.subdivide().subdivide()
        # spherical-ish projection for UVs
        v = mesh.vertices
        u = 0.5 + np.arctan2(v[:, 0], v[:, 2]) / (2 * np.pi)
        w = 0.5 + v[:, 1] / 0.8
        material = trimesh.visual.material.PBRMaterial(
            baseColorTexture=pic.convert("RGB"), metallicFactor=0.0, roughnessFactor=0.8)
        mesh.visual = trimesh.visual.TextureVisuals(uv=np.stack([u, w], axis=1), material=material)
        glb = Path(out_dir) / "model.glb"
        mesh.export(glb)
        progress(1.0, "Done")
        return {"event": "done", "glb": str(glb), "seconds": round(time.time() - t0, 2)}

    def cancel(self) -> None:
        self.cancelled = True

    def shutdown(self) -> None:
        pass

    def status(self) -> dict:
        return {"engine": self.name, "loaded": True}
