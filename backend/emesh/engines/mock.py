"""A stand-in engine for tests and UI work without the graphics card: it wraps the picture onto a
rounded box and writes a valid textured GLB. Never used for real generations.
EMESH_MOCK_DELAY (seconds per step, default 0.05) slows it down, so page pictures can catch a job while it runs."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import Cancelled, ProgressFn

# The real engine's stage words (trellis2_worker.STAGES), so the page shows what it would show for a real job.
STAGE_WORDS = ["Reading the picture", "Finding the shape", "Shaping the surface", "Painting the textures",
               "Baking textures into the GLB"]


class MockEngine:
    name = "mock"

    def __init__(self):
        self.cancelled = False

    def generate(self, image: str, out_dir: str, settings: dict, progress: ProgressFn,
                 views: list[str] | None = None) -> dict:
        import numpy as np
        import trimesh
        from PIL import Image

        self.cancelled = False
        t0 = time.time()
        steps = int(settings.get("mock_steps", 5))
        delay = float(settings.get("mock_delay", os.environ.get("EMESH_MOCK_DELAY", 0.05)))
        for i in range(steps):
            if self.cancelled:
                raise Cancelled()
            progress(i / steps, STAGE_WORDS[min(i * len(STAGE_WORDS) // steps, len(STAGE_WORDS) - 1)])
            end = time.time() + delay
            while time.time() < end and not self.cancelled:
                time.sleep(min(0.05, delay))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        pic = Image.open(image).convert("RGBA")
        pic.thumbnail((512, 512))
        pic.save(Path(out_dir) / "prepared.png")
        for i, extra in enumerate(views or [], start=2):  # like the real engine: one prepared picture per view
            more = Image.open(extra).convert("RGBA")
            more.thumbnail((512, 512))
            more.save(Path(out_dir) / f"prepared-{i}.png")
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
        return {"event": "done", "glb": str(glb), "seconds": round(time.time() - t0, 2), "views": 1 + len(views or [])}

    def cancel(self) -> None:
        self.cancelled = True

    def shutdown(self) -> None:
        pass

    def status(self) -> dict:
        return {"engine": self.name, "loaded": True}
