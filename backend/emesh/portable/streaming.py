"""Weight streaming: TRELLIS.2's models are built with their weights on PyTorch's "meta" device (shapes only, no
memory), and each weight is read from its .safetensors file straight onto the graphics card when a stage moves the
model there. When the stage moves it back (`model.cpu()`, which TRELLIS.2's low-memory mode does after every stage),
the weights are dropped instead of copied into the PC's memory; the next stage that needs them reads them again.

So the 4B model never sits in system memory (about 8 GB saved on the PC), and the card holds one stage's weights
at a time, as before. It is used on the AMD path (8 GB cards, often next to 16 GB of system memory) and can be
switched on anywhere with EMESH_STREAM=1 (EMESH_STREAM=0 switches it off).

How: enable() replaces trellis2.models.from_pretrained. The replacement builds each model with only its parameters
on "meta" (buffers such as rope tables are computed on the CPU as usual and checkpoint buffers loaded into them, as
load_state_dict would), then gives every submodule an `_apply` that knows where its weights are. `_apply` is what
`.to()`, `.cuda()`, `.cpu()` and `.half()` all go through, so TRELLIS.2's own per-stage and per-block moves (the
shape decoder moves one block at a time) stream without any change to its code:
  meta  -> card     the weight is read from the file, as the dtype the model holds now (fp16 after TRELLIS.2's
                    bf16 -> fp16 conversion: the same rounding load_state_dict + .half() gives)
  card  -> CPU      dropped back to meta (same shape and dtype)
  meta  -> CPU      stays on meta (only the dtype follows)
A parameter the checkpoint doesn't hold would have random values in TRELLIS.2's own loader (strict=False); here the
model refuses to load instead (none of the pinned checkpoints has one; see tests/test_portable.py).
"""
from __future__ import annotations

import contextlib
import json
import os
import threading

import torch
from torch import nn

_ORIGINAL = None
_CLASSES: dict[type, type] = {}
_lock = threading.Lock()


def wanted() -> bool:
    switch = (os.environ.get("EMESH_STREAM") or "").strip().lower()
    if switch in ("1", "0", "on", "off", "true", "false", "yes", "no"):
        return switch in ("1", "on", "true", "yes")
    from . import wanted as portable_wanted
    return portable_wanted()


class Source:
    """One .safetensors file, opened once per device and read tensor by tensor."""

    def __init__(self, path: str):
        from safetensors import safe_open
        self.path = path
        with safe_open(path, framework="pt") as f:
            self.keys = set(f.keys())
        self._open: dict[str, object] = {}
        self.reads = 0  # tensors read so far (the tests count them)

    def load(self, key: str, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
        from safetensors import safe_open
        dev = str(device)
        with _lock:
            f = self._open.get(dev)
            if f is None:
                f = self._open[dev] = safe_open(self.path, framework="pt", device=dev)
        t = f.get_tensor(key)
        self.reads += 1
        return t.to(dtype=dtype) if t.dtype != dtype and t.is_floating_point() else t


@contextlib.contextmanager
def params_on_meta():
    """Every nn.Parameter registered inside goes to "meta" as it is registered (its initialiser then runs on meta, at
    no cost); buffers stay real."""
    original = nn.Module.register_parameter

    def register(self, name, param):
        original(self, name, param)
        if param is not None and param.device.type != "meta":
            self._parameters[name] = nn.Parameter(param.to("meta"), requires_grad=param.requires_grad)

    nn.Module.register_parameter = register
    try:
        yield
    finally:
        nn.Module.register_parameter = original


def _streamed_class(cls: type) -> type:
    if getattr(cls, "_emesh_streamed", False):
        return cls
    sub = _CLASSES.get(cls)
    if sub is None:
        sub = _CLASSES[cls] = type(cls.__name__, (cls,), {"_apply": _apply, "_emesh_streamed": True,
                                                           "__module__": cls.__module__})
    return sub


def _apply(self, fn, recurse=True):
    if recurse:
        for child in self.children():
            child._apply(fn)
    src: Source = self._emesh_source
    prefix: str = self._emesh_prefix
    for name, p in list(self._parameters.items()):
        if p is None:
            continue
        key = prefix + name
        if p.device.type == "meta":
            probe = fn(torch.empty(0, dtype=p.dtype))          # where (and as what) the move sends it
            if probe.device.type in ("cpu", "meta"):
                new = torch.empty(p.shape, dtype=probe.dtype, device="meta")
            else:
                new = src.load(key, probe.device, probe.dtype)
                if tuple(new.shape) != tuple(p.shape):
                    raise RuntimeError(f"{key}: the checkpoint holds {tuple(new.shape)}, the model {tuple(p.shape)}")
        else:
            probe = fn(torch.empty(0, dtype=p.dtype, device=p.device))
            if probe.device.type == "cpu" and key in src.keys:   # off the card: drop it, it can be read again
                new = torch.empty(p.shape, dtype=probe.dtype, device="meta")
            else:
                new = fn(p.data)
        self._parameters[name] = nn.Parameter(new, requires_grad=False)
    for name, b in list(self._buffers.items()):
        if b is not None:
            self._buffers[name] = fn(b)
    return self


def stream(model: nn.Module, path: str) -> nn.Module:
    """Make an already built model (parameters on meta) stream its weights from path."""
    src = Source(path)
    params = dict(model.named_parameters())
    missing = sorted(k for k in params if k not in src.keys)
    if missing:
        raise RuntimeError(f"{os.path.basename(path)} lacks {len(missing)} weights the model has "
                           f"(e.g. {missing[:3]}); it can't be streamed")
    buffers = {k for k, b in model.named_buffers() if b is not None}
    if buffers & src.keys:  # checkpoint buffers overwrite the computed ones, as load_state_dict(strict=False) does
        with torch.no_grad():
            for k in sorted(buffers & src.keys):
                mod_name, _, attr = k.rpartition(".")
                mod = model.get_submodule(mod_name) if mod_name else model
                old = mod._buffers[attr]
                mod._buffers[attr] = src.load(k, old.device, old.dtype)
    empty = [k for k, b in model.named_buffers() if b is not None and b.device.type == "meta"]
    if empty:
        raise RuntimeError(f"{os.path.basename(path)}: the model's tables {empty[:3]} were built without values; "
                           "it can't be streamed")
    for mod_name, mod in model.named_modules():
        mod.__class__ = _streamed_class(type(mod))
        mod._emesh_source = src
        mod._emesh_prefix = f"{mod_name}." if mod_name else ""
    model._emesh_stream_source = src
    return model


def from_pretrained(path: str, **kwargs):
    """trellis2.models.from_pretrained, with the model built on meta and streamed from its .safetensors file."""
    import trellis2.models as tm
    is_local = os.path.exists(f"{path}.json") and os.path.exists(f"{path}.safetensors")
    if is_local:
        config_file, model_file = f"{path}.json", f"{path}.safetensors"
    else:
        from huggingface_hub import hf_hub_download
        parts = path.split("/")
        repo_id, model_name = f"{parts[0]}/{parts[1]}", "/".join(parts[2:])
        config_file = hf_hub_download(repo_id, f"{model_name}.json")
        model_file = hf_hub_download(repo_id, f"{model_name}.safetensors")
    with open(config_file, "r", encoding="utf-8") as f:
        config = json.load(f)
    with params_on_meta():
        model = _construct(getattr(tm, config["name"]), config["args"], kwargs)
    return stream(model, model_file)


def _construct(cls: type, args: dict, kwargs: dict) -> nn.Module:
    """cls(**args), with the model's own `device` property answering "cpu" while its parameters are on meta: TRELLIS.2's
    constructors compute tables on self.device (SparseStructureFlowModel's rope_phases), which must stay real."""
    prop = next((k.__dict__["device"] for k in cls.__mro__ if isinstance(k.__dict__.get("device"), property)), None)
    if prop is None:
        return cls(**args, **kwargs)

    def device(self):
        d = prop.fget(self)
        return torch.device("cpu") if d.type == "meta" else d

    building = type(cls.__name__, (cls,), {"device": property(device), "__module__": cls.__module__})
    model = building(**args, **kwargs)
    model.__class__ = cls
    return model


def enable() -> None:
    """Use streaming for every TRELLIS.2 model loaded from now on (call before the pipeline's from_pretrained)."""
    global _ORIGINAL
    import trellis2.models as tm
    if _ORIGINAL is None:
        _ORIGINAL = tm.from_pretrained
        tm.from_pretrained = from_pretrained


def disable() -> None:
    global _ORIGINAL
    import trellis2.models as tm
    if _ORIGINAL is not None:
        tm.from_pretrained, _ORIGINAL = _ORIGINAL, None


def card_bytes(model: nn.Module) -> int:
    """Bytes of this model's parameters now on a graphics card (the tests check a stage frees them)."""
    return sum(p.numel() * p.element_size() for p in model.parameters() if p.device.type not in ("cpu", "meta"))
