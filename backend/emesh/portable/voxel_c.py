"""Stand-in for o_voxel's compiled module (o_voxel._C): the hashmap functions TRELLIS.2 uses while generating.

flexible_dual_grid_to_mesh (turning the shape decoder's output into triangles) stores the active voxels in a hash
map and looks up each quad's four neighbours. The rest of o_voxel's compiled half (turning meshes into voxels for
training, the voxel preview rasteriser, z-order/Hilbert codes for .vxz files) is not used to make a model; those
functions raise a plain error here.
"""
from __future__ import annotations

import torch

from . import hashgrid


def hashmap_insert_3d_idx_as_val_cuda(hashmap_keys: torch.Tensor, hashmap_vals: torch.Tensor, coords: torch.Tensor,
                                      W: int, H: int, D: int) -> None:
    """Every row of coords [N, 4] (batch, x, y, z) is stored with its row number as the value."""
    hashgrid.remember(hashmap_keys, hashgrid.SortedKeys(hashgrid.flat_keys(coords, W, H, D)))


def hashmap_lookup_3d_cuda(hashmap_keys: torch.Tensor, hashmap_vals: torch.Tensor, coords: torch.Tensor,
                           W: int, H: int, D: int) -> torch.Tensor:
    """The stored row of each coordinate [M, 4] as uint32; 0xFFFFFFFF where it was never stored."""
    rows = hashgrid.recall(hashmap_keys).lookup(hashgrid.flat_keys(coords, W, H, D))
    return hashgrid.as_uint32(rows)


def _not_here(name: str):
    def fail(*_, **__):
        raise NotImplementedError(f"o_voxel._C.{name} is not part of E.Mesh's portable kernels (it is only used for "
                                  "training data or previews, never to make a model)")
    return fail


for _name in ("mesh_to_flexible_dual_grid_cpu", "textured_mesh_to_volumetric_attr_cpu", "rasterize_voxels_cuda",
              "z_order_encode_cpu", "z_order_encode_cuda", "z_order_decode_cpu", "z_order_decode_cuda",
              "hilbert_encode_cpu", "hilbert_encode_cuda", "hilbert_decode_cpu", "hilbert_decode_cuda"):
    globals()[_name] = _not_here(_name)
