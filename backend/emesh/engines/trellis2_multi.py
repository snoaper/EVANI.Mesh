"""Several pictures of one object for TRELLIS.2, without retraining ("multidiffusion").

TRELLIS.2 ships only a single-picture route (Trellis2ImageTo3DPipeline.run; the Windows build's own API
notes "Trellis 2 is single-image only"). Its three flow models (sparse structure, shape, texture) all sample
with the same Euler flow sampler and take the picture only as cross-attention tokens (DINOv3 features). That is
the same set-up TRELLIS v1 has, whose run_multi_image ("multidiffusion" mode) works without retraining: at every
sampling step the model predicts once per picture, and the predictions are averaged before the guidance step.
Each picture pulls the shared 3D latent towards what it shows; the empty-picture prediction used for guidance is
made once. Here the same is done for TRELLIS.2, around the vendor pipeline's own stage methods.

Cost: each sampling step runs the model once per picture (plus the guidance pass), so 3 pictures take roughly
2-3x the sampling time of one. Memory hardly grows: the passes run one after another and the extra picture
tokens are small. Torch and the vendor code are imported only inside the functions, so this file loads anywhere.
"""
from __future__ import annotations

from contextlib import contextmanager

MAX_VIEWS = 4


def average(preds: list):
    """The mean of several model predictions: plain tensors, or sparse tensors on the same voxels."""
    first = preds[0]
    if len(preds) == 1:
        return first
    if hasattr(first, "feats") and hasattr(first, "replace"):
        total = first.feats
        for p in preds[1:]:
            total = total + p.feats
        return first.replace(total / len(preds))
    total = first
    for p in preds[1:]:
        total = total + p
    return total / len(preds)


def multi_cond(cond: dict) -> dict:
    """get_cond() on V pictures gives cond and neg_cond with V rows; the empty (negative) one is needed once."""
    out = dict(cond)
    if "neg_cond" in out and getattr(out["neg_cond"], "shape", None) is not None:
        out["neg_cond"] = out["neg_cond"][:1]
    return out


@contextmanager
def views_averaged(sampler_cls, views: int):
    """While active, a model call whose picture tokens hold `views` rows becomes `views` calls, averaged.

    It patches the base sampler's _inference_model, which the guidance mixins reach through super(), so the
    guided prediction is: strength * mean(per-picture predictions) + (1 - strength) * empty-picture prediction.
    """
    original = sampler_cls._inference_model

    def _inference_model(self, model, x_t, t, cond=None, **kwargs):
        rows = cond.shape[0] if cond is not None and hasattr(cond, "shape") else 0
        if views > 1 and rows == views:
            return average([original(self, model, x_t, t, cond[i:i + 1], **kwargs) for i in range(views)])
        return original(self, model, x_t, t, cond, **kwargs)

    sampler_cls._inference_model = _inference_model
    try:
        yield
    finally:
        sampler_cls._inference_model = original


def run_multi(p, images: list, seed: int, ss_params: dict, shape_params: dict, tex_params: dict,
              pipeline_type: str, max_num_tokens: int = 49152):
    """Trellis2ImageTo3DPipeline.run for 1-4 prepared pictures of one object; same stages, same outputs:
    (meshes, (shape_slat, tex_slat, resolution))."""
    import torch
    from trellis2.pipelines.samplers.flow_euler import FlowEulerSampler

    images = list(images)[:MAX_VIEWS]
    views = len(images)
    if views < 1:
        raise ValueError("No pictures")
    torch.manual_seed(seed)
    if p.low_vram:
        p.image_cond_model.to(p.device)
    cond_512 = multi_cond(p._cast_cond(p.get_cond(images, 512)))
    cond_1024 = multi_cond(p._cast_cond(p.get_cond(images, 1024))) if pipeline_type != "512" else None
    if p.low_vram:
        p.image_cond_model.cpu()
        torch.cuda.empty_cache()

    with views_averaged(FlowEulerSampler, views):
        ss_res = {"512": 32, "1024": 64, "1024_cascade": 32, "1536_cascade": 32}[pipeline_type]
        coords = p.sample_sparse_structure(cond_512, ss_res, 1, ss_params)
        if pipeline_type == "512":
            shape_slat = p.sample_shape_slat(cond_512, p.models["shape_slat_flow_model_512"], coords, shape_params)
            tex_slat = p.sample_tex_slat(cond_512, p.models["tex_slat_flow_model_512"], shape_slat, tex_params)
            res = 512
        elif pipeline_type == "1024":
            shape_slat = p.sample_shape_slat(cond_1024, p.models["shape_slat_flow_model_1024"], coords, shape_params)
            tex_slat = p.sample_tex_slat(cond_1024, p.models["tex_slat_flow_model_1024"], shape_slat, tex_params)
            res = 1024
        else:
            hr = 1536 if pipeline_type == "1536_cascade" else 1024
            shape_slat, res = p.sample_shape_slat_cascade(
                cond_512, cond_1024,
                p.models["shape_slat_flow_model_512"], p.models["shape_slat_flow_model_1024"],
                512, hr, coords, shape_params, max_num_tokens)
            del cond_512
            shape_slat._spatial_cache = {}
            torch.cuda.empty_cache()
            tex_slat = p.sample_tex_slat(cond_1024, p.models["tex_slat_flow_model_1024"], shape_slat, tex_params)
    torch.cuda.empty_cache()
    shape_slat._spatial_cache = {}
    tex_slat._spatial_cache = {}
    meshes = p.decode_latent(shape_slat, tex_slat, res)
    for name, model in p.models.items():
        if "decoder" in name:
            model.cpu()
    torch.cuda.empty_cache()
    return meshes, (shape_slat, tex_slat, res)
