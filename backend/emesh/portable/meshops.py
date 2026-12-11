"""Stand-in for cumesh (CuMesh), as o_voxel.postprocess.to_glb and TRELLIS.2's Mesh use it, on any PyTorch device.

The rules follow CuMesh's own kernels (github.com/JeffreyXiang/CuMesh, MIT), so the results match it where the
operation has one right answer (duplicate faces, non-manifold repair, small parts, orientation, normals, the remesh's
narrow band and dual contouring). Two steps use other algorithms, so their output is equally valid but not
identical: simplify (fast-simplification: Fast Quadric Mesh Simplification, MIT, on the CPU) and UV unwrap (xatlas,
MIT, on the CPU, after a quick split of the surface into charts by face direction). Graph work (connected parts,
orientation) runs on the CPU with SciPy.
"""
from __future__ import annotations

import math
import types

import numpy as np
import torch

from . import closest, hashgrid
from .closest import cuBVH  # noqa: F401  (cumesh.cuBVH)


def _components(n: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Connected-component label of each of n nodes, given undirected links a[i]-b[i]."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    g = coo_matrix((np.ones(len(a), dtype=np.int8), (a, b)), shape=(n, n))
    return connected_components(g, directed=False)[1].astype(np.int64)


class CuMesh:
    def __init__(self):
        self.v = torch.zeros((0, 3))
        self.f = torch.zeros((0, 3), dtype=torch.int32)
        self._vn = None
        self._fn = None

    # ------------------------------------------------------------ storage
    def init(self, vertices: torch.Tensor, faces: torch.Tensor) -> None:
        assert vertices.ndim == 2 and vertices.shape[1] == 3, "Input vertices must be of shape [V, 3]"
        assert faces.ndim == 2 and faces.shape[1] == 3, "Input faces must be of shape [F, 3]"
        self.v = vertices.float().contiguous().clone()
        self.f = faces.to(device=self.v.device, dtype=torch.int32).contiguous().clone()
        self._vn = self._fn = None

    @property
    def num_vertices(self) -> int:
        return int(self.v.shape[0])

    @property
    def num_faces(self) -> int:
        return int(self.f.shape[0])

    def read(self):
        return self.v, self.f

    def clear_cache(self) -> None:
        self._vn = self._fn = None

    def _set(self, v, f):
        self.v, self.f = v.float().contiguous(), f.to(torch.int32).contiguous()
        self._vn = self._fn = None

    def _keep_faces(self, keep: torch.Tensor) -> None:
        self.f = self.f[keep].contiguous()
        self.remove_unreferenced_vertices()

    def remove_faces(self, face_mask: torch.Tensor) -> None:
        """Removes the faces where face_mask is True (CuMesh.remove_faces)."""
        self._keep_faces(~face_mask.to(self.f.device))

    def remove_unreferenced_vertices(self) -> None:
        used = torch.zeros(self.num_vertices, dtype=torch.bool, device=self.v.device)
        used[self.f.long().reshape(-1)] = True
        new_id = torch.cumsum(used.long(), 0) - 1
        self._set(self.v[used], new_id[self.f.long()])

    # ------------------------------------------------------------ adjacency
    def _edge_table(self):
        """Per face corner k (edge from corner k to k+1): the undirected edge's id, and each edge's face count."""
        f = self.f.long()
        a = f
        b = f[:, [1, 2, 0]]
        lo, hi = torch.minimum(a, b), torch.maximum(a, b)
        key = (lo * max(self.num_vertices, 1) + hi).reshape(-1)
        uniq, inverse, counts = torch.unique(key, return_inverse=True, return_counts=True)
        return inverse.view(-1, 3), counts

    def _manifold_pairs(self):
        """Face pairs sharing an edge that has exactly two faces: ([M] face a, [M] face b), CuMesh's
        manifold_face_adj (a < b in corner order)."""
        edge_of, counts = self._edge_table()
        e = edge_of.reshape(-1)
        order = torch.argsort(e, stable=True)
        se = e[order]
        two = counts[se] == 2
        first = torch.ones_like(se, dtype=torch.bool)
        first[1:] = se[1:] != se[:-1]
        sel = torch.nonzero(two & first).squeeze(1)
        c0, c1 = order[sel], order[sel + 1]
        return torch.div(c0, 3, rounding_mode="floor"), torch.div(c1, 3, rounding_mode="floor")

    # ------------------------------------------------------------ clean-up (CuMesh's rules)
    def remove_duplicate_faces(self) -> None:
        """Faces with the same three vertices (in any order): the first is kept."""
        s, _ = torch.sort(self.f.long(), dim=1)
        V = max(self.num_vertices, 1)
        key = (s[:, 0] * V + s[:, 1]) * V + s[:, 2]
        order = torch.argsort(key, stable=True)
        sk = key[order]
        first = torch.ones_like(sk, dtype=torch.bool)
        first[1:] = sk[1:] != sk[:-1]
        keep = torch.zeros_like(first)
        keep[order] = first
        self._keep_faces(keep)

    def remove_degenerate_faces(self, abs_thresh: float = 1e-24, rel_thresh: float = 1e-12) -> None:
        f = self.f.long()
        v0, v1, v2 = self.v[f[:, 0]], self.v[f[:, 1]], self.v[f[:, 2]]
        e0, e1, e2 = v1 - v0, v2 - v1, v0 - v2
        longest = torch.maximum(torch.maximum(e0.norm(dim=1), e1.norm(dim=1)), e2.norm(dim=1))
        area = torch.linalg.cross(e0, e1).norm(dim=1) / 2
        thresh = torch.minimum(rel_thresh * longest * longest, torch.full_like(longest, abs_thresh))
        repeated = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 2] == f[:, 0])
        self._keep_faces(~repeated & ~(area < thresh))

    def repair_non_manifold_edges(self) -> None:
        """Every face corner becomes its own vertex, then corners are joined again across manifold edges (edges with
        exactly two faces): vertices are split wherever faces meet only at a non-manifold edge or a single point."""
        F = self.num_faces
        if F == 0:
            return
        fa, fb = self._manifold_pairs()
        f = self.f.long()
        ra, rb = f[fa], f[fb]                                           # [M, 3] vertex ids
        # the two shared vertices: corner i of face a equals corner j of face b
        eq = ra[:, :, None] == rb[:, None, :]                          # [M, 3, 3]
        ia, ib = [], []
        for i in range(3):
            for j in range(3):
                m = eq[:, i, j]
                ia.append((fa[m] * 3 + i))
                ib.append((fb[m] * 3 + j))
        a = torch.cat(ia).cpu().numpy()
        b = torch.cat(ib).cpu().numpy()
        label = _components(3 * F, a, b)
        uniq, new_id = np.unique(label, return_inverse=True)
        corner_vertex = f.reshape(-1).cpu().numpy()
        first_corner = np.zeros(len(uniq), dtype=np.int64)
        first_corner[new_id[::-1]] = np.arange(3 * F)[::-1]          # any corner of each group (the first one)
        dev = self.v.device
        verts = self.v[torch.as_tensor(corner_vertex[first_corner], device=dev)]
        self._set(verts, torch.as_tensor(new_id.reshape(F, 3), device=dev))

    def _face_components(self):
        fa, fb = self._manifold_pairs()
        return _components(self.num_faces, fa.cpu().numpy(), fb.cpu().numpy())

    def remove_small_connected_components(self, min_area: float) -> None:
        """Parts (faces joined across manifold edges) whose total area is below min_area are removed."""
        if self.num_faces == 0:
            return
        label = torch.as_tensor(self._face_components(), device=self.v.device)
        f = self.f.long()
        area = torch.linalg.cross(self.v[f[:, 1]] - self.v[f[:, 0]], self.v[f[:, 2]] - self.v[f[:, 0]]).norm(dim=1) / 2
        total = torch.zeros(int(label.max()) + 1, device=self.v.device).index_add_(0, label, area)
        self._keep_faces(total[label] >= min_area)

    def unify_face_orientations(self) -> None:
        """Within each part, faces are turned to agree with the part's lowest-numbered face across every manifold
        edge (CuMesh's union-find with a flip bit, done here on the double cover of the face graph)."""
        F = self.num_faces
        if F == 0:
            return
        fa, fb = self._manifold_pairs()
        f = self.f.long()
        ra, rb = f[fa], f[fb]
        eq = ra[:, :, None] == rb[:, None, :]
        # local positions of the two shared vertices in each face, in face a's corner order
        pos_a = torch.full((fa.numel(), 2), -1, dtype=torch.long, device=f.device)
        pos_b = torch.full_like(pos_a, -1)
        n_found = torch.zeros(fa.numel(), dtype=torch.long, device=f.device)
        for i in range(3):
            for j in range(3):
                m = eq[:, i, j] & (n_found < 2)
                idx = torch.nonzero(m).squeeze(1)
                pos_a[idx, n_found[idx]] = i
                pos_b[idx, n_found[idx]] = j
                n_found[idx] += 1
        d_a = (pos_a[:, 1] - pos_a[:, 0] + 3) % 3
        d_b = (pos_b[:, 1] - pos_b[:, 0] + 3) % 3
        flip = (d_a == d_b).cpu().numpy().astype(np.int64)                # same direction: one of them is turned
        a, b = fa.cpu().numpy(), fb.cpu().numpy()
        comp = _components(F, a, b)
        # double cover: node 2*face + side; an edge joins (a, s) with (b, s ^ flip)
        da = np.concatenate([2 * a, 2 * a + 1])
        db = np.concatenate([2 * b + flip, 2 * b + (1 - flip)])
        cover = _components(2 * F, da, db)
        root = np.full(comp.max() + 1, F, dtype=np.int64)
        np.minimum.at(root, comp, np.arange(F))
        r = root[comp]
        turned = cover[2 * np.arange(F)] != cover[2 * r]
        t = torch.as_tensor(turned, device=f.device)
        self.f = torch.where(t[:, None], self.f[:, [0, 2, 1]], self.f).contiguous()
        self._vn = self._fn = None

    def fill_holes(self, max_hole_perimeter: float = 3e-2) -> None:
        raise NotImplementedError("fill_holes is not part of E.Mesh's portable kernels (E.Mesh never calls it)")

    # ------------------------------------------------------------ normals
    def compute_face_normals(self) -> None:
        f = self.f.long()
        n = torch.linalg.cross(self.v[f[:, 1]] - self.v[f[:, 0]], self.v[f[:, 2]] - self.v[f[:, 0]])
        self._fn = torch.nn.functional.normalize(n, dim=1)

    def read_face_normals(self) -> torch.Tensor:
        if self._fn is None:
            self.compute_face_normals()
        return self._fn

    def compute_vertex_normals(self) -> None:
        """Sum of the (area-weighted) face normals around each vertex, normalised (CuMesh's rule)."""
        f = self.f.long()
        n = torch.linalg.cross(self.v[f[:, 1]] - self.v[f[:, 0]], self.v[f[:, 2]] - self.v[f[:, 0]])
        acc = torch.zeros_like(self.v)
        for k in range(3):
            acc.index_add_(0, f[:, k], n)
        length = acc.norm(dim=1, keepdim=True)
        self._vn = torch.where(length > 0, acc / length.clamp_min(1e-30), acc)

    def read_vertex_normals(self) -> torch.Tensor:
        if self._vn is None:
            self.compute_vertex_normals()
        return self._vn

    # ------------------------------------------------------------ simplify (CPU)
    def simplify(self, target_num_faces: int, verbose: bool = False, options: dict = {}) -> None:  # noqa: B006
        """Down to about target_num_faces faces with quadric edge collapses (fast-simplification, MIT)."""
        assert isinstance(target_num_faces, int) and target_num_faces > 0, "target_num_faces must be a positive integer"
        F = self.num_faces
        if F <= target_num_faces:
            return
        import fast_simplification
        pts = self.v.detach().cpu().numpy().astype(np.float64)
        tri = self.f.detach().cpu().numpy().astype(np.int64)
        out_p, out_f = fast_simplification.simplify(pts, tri, target_reduction=1.0 - target_num_faces / F,
                                                    agg=options.get("agg", 7), verbose=verbose)
        dev = self.v.device
        self._set(torch.as_tensor(out_p, dtype=torch.float32, device=dev),
                  torch.as_tensor(out_f.astype(np.int64), device=dev))
        self.remove_unreferenced_vertices()

    # ------------------------------------------------------------ UV unwrap (CPU)
    def compute_charts(self, threshold_cone_half_angle_rad: float = math.radians(90), **_) -> np.ndarray:
        """A chart id per face: faces grouped by which of six directions their normal leans to most, then split into
        connected pieces (joined across manifold edges). xatlas then charts and flattens each piece."""
        n = self.read_face_normals()
        axes = torch.tensor([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]],
                            dtype=n.dtype, device=n.device)
        cls = (n @ axes.t()).argmax(1)
        fa, fb = self._manifold_pairs()
        same = cls[fa] == cls[fb]
        return _components(self.num_faces, fa[same].cpu().numpy(), fb[same].cpu().numpy())

    def uv_unwrap(self, compute_charts_kwargs: dict = {}, xatlas_compute_charts_kwargs: dict = {},  # noqa: B006
                  xatlas_pack_charts_kwargs: dict = {}, return_vmaps: bool = False, verbose: bool = False):  # noqa: B006
        """-> (vertices, faces, uvs[, vmaps]) on the CPU, like CuMesh.uv_unwrap: vmaps maps each new vertex to this
        mesh's vertex (after its degenerate faces were removed, as CuMesh does)."""
        import xatlas
        self.remove_degenerate_faces()
        charts = self.compute_charts(**compute_charts_kwargs)
        verts = self.v.detach().cpu()
        faces = self.f.detach().cpu().numpy().astype(np.int64)
        order = np.argsort(charts, kind="stable")
        bounds = np.searchsorted(charts[order], np.arange(charts.max() + 2)) if len(charts) else np.zeros(1, int)
        atlas = xatlas.Atlas()
        vmaps_in = []
        for c in range(len(bounds) - 1):
            fids = order[bounds[c]:bounds[c + 1]]
            if not len(fids):
                vmaps_in.append(np.zeros(0, dtype=np.int64))
                atlas.add_mesh(np.zeros((3, 3), np.float32), np.array([[0, 1, 2]], np.uint32))
                continue
            used, local = np.unique(faces[fids], return_inverse=True)
            vmaps_in.append(used)
            atlas.add_mesh(verts[torch.as_tensor(used)].numpy().astype(np.float32),
                           local.reshape(-1, 3).astype(np.uint32))
        chart_opts = xatlas.ChartOptions()
        chart_opts.max_iterations = int(xatlas_compute_charts_kwargs.get("max_iterations", 1))
        pack_opts = xatlas.PackOptions()
        pack_opts.bilinear = bool(xatlas_pack_charts_kwargs.get("bilinear", True))
        pack_opts.padding = int(xatlas_pack_charts_kwargs.get("padding", 0))
        pack_opts.resolution = int(xatlas_pack_charts_kwargs.get("resolution", 0))
        pack_opts.rotate_charts = bool(xatlas_pack_charts_kwargs.get("rotate_charts", True))
        pack_opts.rotate_charts_to_axis = bool(xatlas_pack_charts_kwargs.get("rotate_charts_to_axis", True))
        atlas.generate(chart_options=chart_opts, pack_options=pack_opts, verbose=verbose)
        out_v, out_f, out_uv = [], [], []
        count = 0
        for c, used in enumerate(vmaps_in):
            if not len(used):
                continue
            vmapping, idx, uvs = atlas.get_mesh(c)
            out_v.append(used[vmapping.astype(np.int64)])
            out_f.append(idx.astype(np.int64) + count)
            out_uv.append(uvs)
            count += len(vmapping)
        vmaps = torch.as_tensor(np.concatenate(out_v) if out_v else np.zeros(0, np.int64))
        result = [verts[vmaps], torch.as_tensor(np.concatenate(out_f) if out_f else np.zeros((0, 3), np.int64)).int(),
                  torch.as_tensor(np.concatenate(out_uv) if out_uv else np.zeros((0, 2), np.float32)).float()]
        if return_vmaps:
            result.append(vmaps)
        return tuple(result)


# ---------------------------------------------------------------- remeshing (cumesh.remeshing)

_OFFSETS8 = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1]]
_EDGE_NEIGHBOURS = [
    [[0, 0, 0], [0, 0, 1], [0, 1, 1], [0, 1, 0]],
    [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]],
    [[0, 0, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]],
]
# The voxel's 12 edges as pairs of its corners (index into _OFFSETS8), grouped by axis; the last edge of each axis
# group is the one at (u, v) = (1, 1), whose sign change CuMesh reports as "intersected".
_EDGES = {
    0: [(0, 1), (4, 5), (2, 3), (6, 7)],     # along x at (y, z) = (0,0), (0,1), (1,0), (1,1)
    1: [(0, 2), (4, 6), (1, 3), (5, 7)],     # along y at (x, z) = (0,0), (0,1), (1,0), (1,1)
    2: [(0, 4), (2, 6), (1, 5), (3, 7)],     # along z at (x, y) = (0,0), (0,1), (1,0), (1,1)
}


def _grid_keys(c: torch.Tensor, R: int) -> torch.Tensor:
    c = c.to(torch.int64)
    inside = ((c >= 0) & (c < R)).all(-1)
    return torch.where(inside, (c[..., 0] * R + c[..., 1]) * R + c[..., 2], torch.full_like(c[..., 0], -1))


def _near_cells(vertices: torch.Tensor, center: torch.Tensor, scale: float, R: int, reach: float) -> torch.Tensor:
    """Sorted keys of every cell (of an R^3 grid over the domain) whose centre lies within `reach` (per axis) of a
    mesh vertex: a superset of the cells the narrow band keeps at this level."""
    cell = scale / R
    occ = torch.floor(((vertices - center) / scale + 0.5) * R).to(torch.int64)
    occ = torch.unique(_grid_keys(occ, R))
    occ = occ[occ >= 0]
    m = int(math.floor(0.5 + reach / cell))
    xyz = torch.stack([torch.div(occ, R * R, rounding_mode="floor"), torch.div(occ, R, rounding_mode="floor") % R,
                       occ % R], -1)
    ax = torch.arange(-m, m + 1, device=vertices.device)
    off = torch.stack(torch.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3)
    keys = []
    for o in off:
        k = _grid_keys(xyz + o, R)
        keys.append(k[k >= 0])
    return torch.unique(torch.cat(keys))


def remesh_narrow_band_dc(vertices: torch.Tensor, faces: torch.Tensor, center: torch.Tensor, scale: float,
                          resolution: int, band: float = 1, project_back: float = 0, verbose: bool = False, bvh=None):
    """cumesh.remeshing.remesh_narrow_band_dc: the surface at distance band voxels from the mesh, rebuilt by dual
    contouring on a sparse grid. The finest level is CuMesh's exact test; the coarser levels keep a superset of
    CuMesh's cells (every cell near a mesh vertex), which leaves the finest level, and so the result, unchanged."""
    assert vertices.ndim == 2 and vertices.shape[1] == 3 and vertices.dtype == torch.float32
    assert faces.ndim == 2 and faces.shape[1] == 3
    dev = vertices.device
    if bvh is None:
        bvh = cuBVH(vertices, faces)
    search = bvh.search if isinstance(bvh, cuBVH) else None
    if search is None:
        raise TypeError("remesh_narrow_band_dc needs the portable cuBVH")
    center = center.to(dev).float()
    eps = band * scale / resolution
    f64 = faces.long()
    longest = (vertices[f64] - vertices[f64[:, [1, 2, 0]]]).norm(dim=-1).max() if faces.numel() else torch.tensor(0.0)
    longest = float(longest)

    base = resolution
    while base > 32:
        assert base % 2 == 0, "Failed to find a base resolution that is a multiple of 2"
        base //= 2
    ax = torch.arange(base, device=dev)
    coords = torch.stack(torch.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3).to(torch.int64)
    offsets8 = torch.tensor(_OFFSETS8, dtype=torch.int64, device=dev)
    while True:
        cell = scale / base
        if base >= resolution:
            pts = ((coords.float() + 0.5) / base - 0.5) * scale + center
            limit = 0.87 * cell + eps
            d, _, _ = search.query(pts, max_distance=limit * 1.01 + 1e-7)
            coords = coords[(d - eps).abs() < 0.87 * cell]
            break
        near = _near_cells(vertices, center, scale, base, 0.87 * cell + eps + longest)
        k = _grid_keys(coords, base)
        pos = torch.searchsorted(near, k).clamp(max=max(near.numel() - 1, 0))
        coords = coords[(near[pos] == k)] if near.numel() else coords[:0]
        base *= 2
        coords = (coords[:, None, :] * 2 + offsets8[None]).reshape(-1, 3)

    n_vox = coords.shape[0]
    # every corner of an active voxel, once
    corners = (coords[:, None, :] + offsets8[None]).reshape(-1, 3)
    R1 = resolution + 1
    ck = _grid_keys(corners, R1)
    vert_keys, corner_vert = torch.unique(ck, return_inverse=True)
    grid_verts = torch.stack([torch.div(vert_keys, R1 * R1, rounding_mode="floor"),
                              torch.div(vert_keys, R1, rounding_mode="floor") % R1, vert_keys % R1], -1)
    pts = (grid_verts.float() / resolution - 0.5) * scale + center
    dv, _, _ = search.query(pts, max_distance=eps + 2.5 * scale / resolution)
    sdf = (dv - eps)[corner_vert].view(n_vox, 8)               # the 8 corner values of each voxel

    # simple dual contouring (CuMesh's simple_dual_contour kernel)
    total = torch.zeros((n_vox, 3), device=dev)
    count = torch.zeros(n_vox, device=dev)
    inter = torch.zeros((n_vox, 3), dtype=torch.int32, device=dev)
    base_xyz = coords.float()
    for axis, pairs in _EDGES.items():
        for e, (i, j) in enumerate(pairs):
            a, b = sdf[:, i], sdf[:, j]
            cross = ((a < 0) & (b >= 0)) | ((a >= 0) & (b < 0))
            t = -a / torch.where(cross, b - a, torch.ones_like(a))
            p = base_xyz + offsets8[i].float()
            p[:, axis] = p[:, axis] + t
            total += torch.where(cross[:, None], p, torch.zeros_like(p))
            count += cross.float()
            if e == 3:
                inter[:, axis] = torch.where((a < 0) & (b >= 0), 1, torch.where((a >= 0) & (b < 0), -1, 0)).int()
    dual = torch.where((count > 0)[:, None], total / count.clamp(min=1)[:, None], base_xyz + 0.5)

    # quads around each crossed edge (as cumesh.remeshing does)
    table = hashgrid.SortedKeys(_grid_keys(coords, resolution))
    edge_nb = torch.tensor(_EDGE_NEIGHBOURS, dtype=torch.int64, device=dev)[None]          # [1, 3, 4, 3]
    nb = coords.reshape(n_vox, 1, 1, 3) + edge_nb                                          # [N, 3, 4, 3]
    crossed = inter != 0
    conn = nb[crossed]                                                                    # [M, 4, 3]
    direction = inter[crossed]
    M = conn.shape[0]
    idx = table.lookup(_grid_keys(conn.reshape(-1, 3), resolution)).view(M, 4)
    valid = (idx >= 0).all(1)
    quads = idx[valid]
    direction = direction[valid]
    used = torch.unique(quads.reshape(-1))
    remap = torch.zeros(n_vox, dtype=torch.int64, device=dev)
    remap[used] = torch.arange(used.numel(), device=dev)
    quads = remap[quads]
    mv = (dual[used] / resolution - 0.5) * scale + center

    s1n = torch.tensor([0, 1, 2, 0, 2, 3], device=dev)
    s1p = torch.tensor([0, 2, 1, 0, 3, 2], device=dev)
    s2n = torch.tensor([0, 1, 3, 3, 1, 2], device=dev)
    s2p = torch.tensor([0, 3, 1, 3, 2, 1], device=dev)
    pos_dir = (direction == 1)[:, None]

    def alignment(tris):
        n0 = torch.linalg.cross(mv[tris[:, 1]] - mv[tris[:, 0]], mv[tris[:, 2]] - mv[tris[:, 0]])
        n1 = torch.linalg.cross(mv[tris[:, 2]] - mv[tris[:, 1]], mv[tris[:, 3]] - mv[tris[:, 1]])
        return (n0 * n1).sum(1).abs()

    t0 = torch.where(pos_dir, quads[:, s1p], quads[:, s1n])
    t1 = torch.where(pos_dir, quads[:, s2p], quads[:, s2n])
    tris = torch.where((alignment(t0) > alignment(t1))[:, None], t0, t1).reshape(-1, 3)
    if project_back > 0:
        _, fid, uvw = bvh.unsigned_distance(mv, return_uvw=True)
        proj = (vertices[faces.long()[fid]] * uvw[..., None]).sum(1)
        mv = mv - project_back * (mv - proj)
    return mv, tris.int()


remeshing = types.ModuleType("cumesh.remeshing")
remeshing.remesh_narrow_band_dc = remesh_narrow_band_dc
remeshing.cuBVH = cuBVH
