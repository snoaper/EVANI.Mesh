"""The AMD path's background remover: BiRefNet by ZhengPeng7 (MIT) in place of RMBG-2.0 (CC BY-NC 4.0).

TRELLIS.2's pipeline.json names `BiRefNet` with RMBG-2.0's weights, and its loader (trellis2/pipelines/rembg/BiRefNet.py)
reads them from MODELS/RMBG-2.0. use_birefnet() swaps that class for one that loads BiRefNet's own weights from the
pinned Hugging Face snapshot in the weights folder (pins.AMD_HF_REVISIONS), offline. Its code files (birefnet.py,
BiRefNet_config.py: they run with trust_remote_code) are hashed by weights.check_at_load(backend="rocm") before every
load, like RMBG-2.0's. The preprocessing and the call stay TRELLIS.2's own (the two models share the architecture).
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ID = "ZhengPeng7/BiRefNet"


def snapshot(models_dir: Path | str | None = None) -> Path:
    from .. import pins, weights
    root = Path(models_dir) if models_dir else Path(os.getcwd())
    return root / weights.snapshot_rel(REPO_ID, pins.AMD_HF_REVISIONS[REPO_ID])


def use_birefnet(models_dir: Path | str | None = None) -> None:
    """Make TRELLIS.2's pipeline load BiRefNet (MIT). Call before Trellis2ImageTo3DPipeline.from_pretrained."""
    import trellis2.pipelines.rembg as rembg
    original = rembg.BiRefNet
    if getattr(original, "EMESH_MIT", False):
        return
    path = snapshot(models_dir)

    class BiRefNetMIT(original):
        EMESH_MIT = True

        def __init__(self, model_name: str = ""):  # pipeline.json's name (RMBG-2.0) is not used
            from torchvision import transforms
            from transformers import AutoModelForImageSegmentation
            if not (path / "config.json").is_file():
                raise RuntimeError(f"BiRefNet is missing from {path}. Run E.Mesh's setup again.")
            print(f"[INFO] Loading BiRefNet (MIT) from {path}")
            self.model = AutoModelForImageSegmentation.from_pretrained(str(path), trust_remote_code=True,
                                                                       local_files_only=True)
            self.model.eval()
            self.transform_image = transforms.Compose([
                transforms.Resize((1024, 1024)),
                transforms.ToTensor(),
                transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
            ])

    rembg.BiRefNet = BiRefNetMIT
