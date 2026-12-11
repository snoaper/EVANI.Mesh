"""E.Mesh's portable kernels: plain PyTorch (plus two small MIT CPU libraries) in place of the CUDA-only parts.

TRELLIS.2 and its post-processing call four native packages that are built for NVIDIA cards only: nvdiffrast (the
rasteriser), flex_gemm (sparse convolution), cumesh (mesh clean-up, remeshing, closest-point search, UV unwrap) and
o_voxel's compiled half. On an AMD card (PyTorch for ROCm) none of them exists, so E.Mesh supplies its own stand-ins:

  raster.py     rasterize / interpolate / texture with nvdiffrast's conventions (UV bakes and projection.py)
  sparse.py     flex_gemm's submanifold sparse convolution and grid_sample_3d
  voxel_c.py    the hashmap part of o_voxel's compiled module (the rest of o_voxel is its own Python source)
  closest.py    closest point on a triangle mesh (in place of cumesh's cuBVH)
  meshops.py    cumesh's CuMesh class and remeshing module, as used by o_voxel.postprocess.to_glb
  streaming.py  weight streaming: models built on the meta device and loaded from safetensors per stage

install() puts the stand-ins in sys.modules under the native names before TRELLIS.2 is imported, so TRELLIS.2's
pinned code (and o_voxel.postprocess.to_glb) run unchanged. They are written for any PyTorch device; nothing here
is NVIDIA- or AMD-specific, which is how they are proven on an NVIDIA card against the native kernels
(tests/test_portable.py, -m gpu).

When the portable kernels are used (wanted()):
  EMESH_KERNELS=portable  always (the switch that runs the AMD-style path on an NVIDIA card, for testing)
  EMESH_KERNELS=native    never
  otherwise               when this install's backend is "rocm" (setup writes it in emesh.local.json), or PyTorch
                          was built for ROCm (torch.version.hip)
"""
from __future__ import annotations

import importlib.abc
import importlib.machinery
import importlib.util
import os
import sys
import types
from pathlib import Path

INSTALLED = False


def wanted(local: dict | None = None) -> bool:
    switch = (os.environ.get("EMESH_KERNELS") or "").strip().lower()
    if switch in ("portable", "native"):
        return switch == "portable"
    if local is None:
        try:
            from .. import config
            local = config.read_local()
        except Exception:  # noqa: BLE001 - no settings file: decide by PyTorch alone
            local = {}
    if str(local.get("backend") or "").lower() == "rocm":
        return True
    try:
        import torch
        return bool(getattr(torch.version, "hip", None))
    except Exception:  # noqa: BLE001
        return False


def _package(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__path__ = []  # a package, so "import name.sub" looks for its children in sys.modules
    mod.__dict__.update(attrs)
    return mod


class _VoxelCFinder(importlib.abc.MetaPathFinder):
    """o_voxel's own Python source imports its compiled half as `from . import _C`: this answers with voxel_c."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "o_voxel._C":
            from . import voxel_c
            return importlib.util.spec_from_loader(fullname, _Existing(voxel_c))
        return None


class _Existing(importlib.abc.Loader):
    def __init__(self, module):
        self.module = module

    def create_module(self, spec):
        return self.module

    def exec_module(self, module):
        return None


def o_voxel_source() -> Path:
    """o_voxel's Python source in the pinned TRELLIS.2 build (MIT): the same files the native wheel holds."""
    from .. import config
    return config.load().trellis_dir / "o-voxel"


def install(o_voxel_dir: Path | None = None) -> None:
    """Make `import nvdiffrast.torch`, `import cumesh`, `import flex_gemm...` and o_voxel's `_C` give the portable
    stand-ins. Must run before anything imports TRELLIS.2 or o_voxel. Safe to call twice."""
    global INSTALLED
    if INSTALLED:
        return
    for name in list(sys.modules):
        if name.split(".")[0] in ("nvdiffrast", "cumesh", "flex_gemm", "o_voxel"):
            raise RuntimeError(f"portable.install() must run before {name} is imported")
    from . import meshops, raster, sparse

    nvdiffrast = _package("nvdiffrast", torch=raster)
    sys.modules["nvdiffrast"] = nvdiffrast
    sys.modules["nvdiffrast.torch"] = raster

    spconv = sparse.spconv_module()
    grid_sample = _package("flex_gemm.ops.grid_sample", grid_sample_3d=sparse.grid_sample_3d)
    ops = _package("flex_gemm.ops", spconv=spconv, grid_sample=grid_sample)
    flex = _package("flex_gemm", ops=ops, kernels=_package("flex_gemm.kernels"), PORTABLE=True)
    sys.modules.update({
        "flex_gemm": flex, "flex_gemm.ops": ops, "flex_gemm.kernels": flex.kernels,
        "flex_gemm.ops.spconv": spconv, "flex_gemm.ops.spconv.submanifold_conv3d": spconv.submanifold_conv3d,
        "flex_gemm.ops.grid_sample": grid_sample,
    })

    cumesh = _package("cumesh", CuMesh=meshops.CuMesh, cuBVH=meshops.cuBVH, remeshing=meshops.remeshing,
                      PORTABLE=True)
    sys.modules["cumesh"] = cumesh
    sys.modules["cumesh.remeshing"] = meshops.remeshing

    src = Path(o_voxel_dir) if o_voxel_dir else o_voxel_source()
    if not (src / "o_voxel" / "__init__.py").is_file():
        raise RuntimeError(f"o_voxel's source is missing from {src}")
    sys.path.insert(0, str(src))  # ahead of site-packages: the native o_voxel (if any) is never imported
    sys.meta_path.insert(0, _VoxelCFinder())
    os.environ.setdefault("ATTN_BACKEND", "sdpa")
    os.environ.setdefault("SPARSE_ATTN_BACKEND", "sdpa")
    os.environ.setdefault("SPARSE_CONV_BACKEND", "flex_gemm")
    INSTALLED = True
