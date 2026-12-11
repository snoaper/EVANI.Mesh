"""Stand-in for flex_gemm (sparse 3D convolution and sampling) in plain PyTorch.

TRELLIS.2's sparse decoders use flex_gemm's submanifold convolution through
trellis2/modules/sparse/conv/conv_flex_gemm.py, which already does the convolution itself as a chunked im2col +
matrix product ("explicit GEMM"); flex_gemm is only asked for the neighbour map (for each voxel, the row of each of
its 27 neighbours, or -1). Here that map is built by sorting the voxel keys and binary search. grid_sample_3d
(trilinear sampling of a sparse voxel grid, used by the texture bake) works the same way.
"""
from __future__ import annotations

import types

import torch

from . import hashgrid


class Algorithm:
    EXPLICIT_GEMM = "explicit_gemm"
    IMPLICIT_GEMM = "implicit_gemm"
    IMPLICIT_GEMM_SPLITK = "implicit_gemm_splitk"
    MASKED_IMPLICIT_GEMM = "masked_implicit_gemm"
    MASKED_IMPLICIT_GEMM_SPLITK = "masked_implicit_gemm_splitk"


SETTINGS = {"algorithm": Algorithm.EXPLICIT_GEMM, "hashmap_ratio": 2.0}
CHUNK = 1 << 22  # voxels per step while building a neighbour map


def set_algorithm(algorithm: str) -> None:
    if algorithm != Algorithm.EXPLICIT_GEMM:
        raise NotImplementedError("E.Mesh's portable sparse convolution is explicit GEMM only")
    SETTINGS["algorithm"] = algorithm


def set_hashmap_ratio(ratio: float) -> None:
    SETTINGS["hashmap_ratio"] = ratio


class NeighborCache:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def __getitem__(self, key):
        return getattr(self, key)

    def __setitem__(self, key, value):
        setattr(self, key, value)


def kernel_offsets(kernel_size, dilation, device) -> torch.Tensor:
    """[V, 3] offsets in flex_gemm's order (the first kernel axis slowest)."""
    axes = [torch.arange(-(k // 2) * d, k // 2 * d + 1, d, device=device) for k, d in zip(kernel_size, dilation)]
    return torch.stack(torch.meshgrid(*axes, indexing="ij"), dim=-1).reshape(-1, 3)


def neighbour_map(coords: torch.Tensor, shape, kernel_size, dilation) -> torch.Tensor:
    """[N, V] int32: the row of each voxel's neighbour at each kernel offset, -1 where there is none."""
    N, _, W, H, D = shape
    table = hashgrid.SortedKeys(hashgrid.flat_keys(coords, W, H, D))
    offsets = kernel_offsets(kernel_size, dilation, coords.device).to(torch.int64)
    out = torch.empty((coords.shape[0], offsets.shape[0]), dtype=torch.int32, device=coords.device)
    c64 = coords.to(torch.int64)
    for s in range(0, coords.shape[0], CHUNK):
        c = c64[s:s + CHUNK]
        for k in range(offsets.shape[0]):
            q = c.clone()
            q[:, 1:] += offsets[k]
            out[s:s + CHUNK, k] = table.lookup(hashgrid.flat_keys(q, W, H, D)).to(torch.int32)
    return out


class SubMConv3dFunction:
    """The parts of flex_gemm's SubMConv3dFunction that TRELLIS.2 calls (inference only, no gradients)."""

    @staticmethod
    def _compute_neighbor_cache(coords, shape, kernel_size, dilation) -> NeighborCache:
        return NeighborCache(neighbor_map=neighbour_map(coords, shape, kernel_size, dilation))

    @staticmethod
    def apply(feats, coords, shape, neighbor_cache, weight, bias=None, dilation=(1, 1, 1)):
        return sparse_submanifold_conv3d(feats, coords, shape, weight, bias, neighbor_cache, dilation)


def sparse_submanifold_conv3d(feats, coords, shape, weight, bias=None, neighbor_cache=None, dilation=(1, 1, 1)):
    """feats [N, Ci], weight [Co, K0, K1, K2, Ci] -> ([N, Co], the neighbour cache)."""
    Co, K0, K1, K2, Ci = weight.shape
    if neighbor_cache is None:
        neighbor_cache = SubMConv3dFunction._compute_neighbor_cache(coords, shape, (K0, K1, K2), dilation)
    nmap = neighbor_cache["neighbor_map"].to(torch.int64)
    V = K0 * K1 * K2
    w = weight.reshape(Co, V * Ci).t()
    out = torch.empty((feats.shape[0], Co), dtype=feats.dtype, device=feats.device)
    step = max(1024, (64 << 20) // max(1, V * Ci * feats.element_size()))
    for s in range(0, feats.shape[0], step):
        m = nmap[s:s + step].reshape(-1)
        cols = torch.zeros((m.numel(), Ci), dtype=feats.dtype, device=feats.device)
        hit = m >= 0
        cols[hit] = feats[m[hit]]
        cols = cols.view(-1, V * Ci)
        out[s:s + step] = torch.addmm(bias, cols, w) if bias is not None else cols @ w
    return out, neighbor_cache


_CORNERS = torch.tensor([[-0.5, -0.5, -0.5], [-0.5, -0.5, 0.5], [-0.5, 0.5, -0.5], [-0.5, 0.5, 0.5],
                         [0.5, -0.5, -0.5], [0.5, -0.5, 0.5], [0.5, 0.5, -0.5], [0.5, 0.5, 0.5]])


def grid_sample_3d(feats: torch.Tensor, coords: torch.Tensor, shape, grid: torch.Tensor, mode: str = "trilinear",
                   chunk: int = 1 << 21) -> torch.Tensor:
    """Samples a sparse voxel grid (feats [N, C] at coords [N, 4]) at points grid [B, L, 3] in voxel units, where
    voxel (i, j, k) covers [i, i + 1) and its value sits at its centre. Trilinear: the 8 surrounding voxel centres,
    weighted, absent voxels left out and the weights of the present ones renormalised (flex_gemm's rule)."""
    if mode not in ("nearest", "trilinear"):
        raise ValueError("Invalid interpolation mode")
    C, W, H, D = shape[-4:]
    B, L = grid.shape[:2]
    table = hashgrid.SortedKeys(hashgrid.flat_keys(coords, W, H, D))
    out = torch.empty((B, L, feats.shape[1]), dtype=feats.dtype, device=feats.device)
    batch = torch.arange(B, device=grid.device).view(B, 1).expand(B, L)
    corners = _CORNERS.to(grid.device, grid.dtype)
    for s in range(0, L, chunk):
        q = grid[:, s:s + chunk].float()
        b = batch[:, s:s + chunk]
        if mode == "nearest":
            cell = q.to(torch.int64)
            rows = table.lookup(hashgrid.flat_keys(torch.cat([b[..., None], cell], -1), W, H, D))
            got = feats[rows.clamp(min=0)] * (rows >= 0)[..., None]
            out[:, s:s + chunk] = got
            continue
        cell = torch.floor(q[:, :, None, :] + corners).to(torch.int64)             # [B, l, 8, 3]
        rows = table.lookup(hashgrid.flat_keys(
            torch.cat([b[:, :, None, None].expand(*cell.shape[:3], 1), cell], -1), W, H, D))
        wgt = torch.prod(1 - (cell.float() + 0.5 - q[:, :, None, :]).abs(), dim=-1) * (rows >= 0)
        got = (feats[rows.clamp(min=0)].float() * wgt[..., None]).sum(2)
        out[:, s:s + chunk] = (got / wgt.sum(2, keepdim=True).clamp_min(1e-12)).to(feats.dtype)
    return out


def spconv_module() -> types.ModuleType:
    """flex_gemm.ops.spconv (with its submanifold_conv3d submodule) as TRELLIS.2 imports it."""
    sub = types.ModuleType("flex_gemm.ops.spconv.submanifold_conv3d")
    sub.SubMConv3dFunction = SubMConv3dFunction
    sub.sparse_submanifold_conv3d = sparse_submanifold_conv3d
    sub.SubMConv3dNeighborCache = NeighborCache
    mod = types.ModuleType("flex_gemm.ops.spconv")
    mod.__path__ = []
    mod.Algorithm = Algorithm
    mod.ALGORITHM = Algorithm.EXPLICIT_GEMM
    mod.HASHMAP_RATIO = 2.0
    mod.set_algorithm = set_algorithm
    mod.set_hashmap_ratio = set_hashmap_ratio
    mod.SubMConv3dFunction = SubMConv3dFunction
    mod.sparse_submanifold_conv3d = sparse_submanifold_conv3d
    mod.submanifold_conv3d = sub
    return mod
