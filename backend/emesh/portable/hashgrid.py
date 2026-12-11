"""Looking up sparse voxel coordinates in plain PyTorch: a sorted key table and binary search (searchsorted).

The native kernels (flex_gemm, cumesh, o_voxel) keep an open-addressing GPU hash map in two caller-made tensors
(keys, values). The portable stand-ins keep the caller's tensors as they are and hold a sorted table beside them
(TABLES, keyed by the keys tensor and dropped with it), so callers that make, fill and query a map work unchanged.
"""
from __future__ import annotations

import weakref

import torch

MISSING = 0xFFFFFFFF          # the native kernels' "not found" value (uint32)
TABLES: dict[int, "SortedKeys"] = {}


def flat_keys(coords: torch.Tensor, W: int, H: int, D: int) -> torch.Tensor:
    """[N, 4] (batch, x, y, z) -> int64 keys; -1 for coordinates outside the W x H x D grid."""
    c = coords.to(torch.int64)
    b, x, y, z = c.unbind(-1)
    inside = (x >= 0) & (x < W) & (y >= 0) & (y < H) & (z >= 0) & (z < D) & (b >= 0)
    key = ((b * W + x) * H + y) * D + z
    return torch.where(inside, key, torch.full_like(key, -1))


class SortedKeys:
    """Sorted int64 keys with the row each came from: lookup(keys) -> rows (-1 where absent)."""

    def __init__(self, keys: torch.Tensor, values: torch.Tensor | None = None):
        keep = keys >= 0
        if not bool(keep.all()):
            idx = torch.nonzero(keep).squeeze(1)
            keys = keys[idx]
            values = idx if values is None else values[idx]
        elif values is None:
            values = torch.arange(keys.numel(), device=keys.device)
        self.keys, order = torch.sort(keys)
        self.values = values[order].to(torch.int64)

    def lookup(self, query: torch.Tensor, chunk: int = 1 << 24) -> torch.Tensor:
        out = torch.full(query.shape, -1, dtype=torch.int64, device=query.device)
        n = self.keys.numel()
        if n == 0 or query.numel() == 0:
            return out
        flat_q, flat_o = query.reshape(-1), out.view(-1)
        for s in range(0, flat_q.numel(), chunk):
            q = flat_q[s:s + chunk]
            pos = torch.searchsorted(self.keys, q).clamp(max=n - 1)
            hit = (self.keys[pos] == q) & (q >= 0)
            flat_o[s:s + chunk] = torch.where(hit, self.values[pos], torch.full_like(q, -1))
        return out


def remember(hashmap_keys: torch.Tensor, table: SortedKeys) -> None:
    key = id(hashmap_keys)
    if key not in TABLES:
        weakref.finalize(hashmap_keys, TABLES.pop, key, None)
    TABLES[key] = table


def recall(hashmap_keys: torch.Tensor) -> SortedKeys:
    try:
        return TABLES[id(hashmap_keys)]
    except KeyError:
        raise RuntimeError("this hash map was never filled (portable kernels)") from None


def as_uint32(rows: torch.Tensor) -> torch.Tensor:
    """Rows (-1 = absent) in the native kernels' form: uint32 with 0xFFFFFFFF for absent."""
    return torch.where(rows < 0, torch.full_like(rows, MISSING), rows).to(torch.uint32)
