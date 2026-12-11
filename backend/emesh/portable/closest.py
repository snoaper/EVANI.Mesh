"""Closest point on a triangle mesh in plain PyTorch (in place of cumesh's cuBVH.unsigned_distance).

The triangles are put into a uniform grid of cells (each triangle into every cell its bounding box touches). A query
point looks at the cells around its own in growing rings, and stops as soon as the nearest triangle found is closer
than anything outside the rings can be, so the answer is exact (not an approximation), up to float32 rounding.
Ties (a point nearest to an edge or corner shared by several triangles) may name another of those triangles than
cuBVH does; the closest point itself is the same.

Works on any PyTorch device. Queries are cheap when the points lie near the surface (E.Mesh's case: the remesh's
narrow band and the texture bake); a point far from everything costs more rings, and max_distance caps that.
"""
from __future__ import annotations

import math

import torch

PAIRS = 1 << 23   # point-triangle pairs tested at once
RINGS = 3         # rings searched in one grid before the points still open move to a grid with 8x bigger cells


def closest_on_triangles(p, a, b, c):
    """Closest point on triangles (a, b, c) to points p, all [M, 3] -> (squared distance [M], barycentrics [M, 3])
    (Ericson, Real-Time Collision Detection, 5.1.5)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
    bp = p - b
    d3, d4 = (ab * bp).sum(-1), (ac * bp).sum(-1)
    cp = p - c
    d5, d6 = (ab * cp).sum(-1), (ac * cp).sum(-1)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    def safe(n, d):
        return n / torch.where(d == 0, torch.ones_like(d), d)

    one, zero = torch.ones_like(d1), torch.zeros_like(d1)
    denom = va + vb + vc
    v = safe(vb, denom)
    w = safe(vc, denom)
    bary = torch.stack([1 - v - w, v, w], -1)                                    # inside the face
    t = safe(d4 - d3, (d4 - d3) + (d5 - d6))
    bary = torch.where(((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0))[:, None],
                       torch.stack([zero, 1 - t, t], -1), bary)                   # edge BC
    t = safe(d2, d2 - d6)
    bary = torch.where(((vb <= 0) & (d2 >= 0) & (d6 <= 0))[:, None], torch.stack([1 - t, zero, t], -1), bary)  # AC
    bary = torch.where(((d6 >= 0) & (d5 <= d6))[:, None], torch.stack([zero, zero, one], -1), bary)          # C
    t = safe(d1, d1 - d3)
    bary = torch.where(((vc <= 0) & (d1 >= 0) & (d3 <= 0))[:, None], torch.stack([1 - t, t, zero], -1), bary)  # AB
    bary = torch.where(((d3 >= 0) & (d4 <= d3))[:, None], torch.stack([zero, one, zero], -1), bary)          # B
    bary = torch.where(((d1 <= 0) & (d2 <= 0))[:, None], torch.stack([one, zero, zero], -1), bary)           # A
    q = bary[:, 0:1] * a + bary[:, 1:2] * b + bary[:, 2:3] * c
    return ((p - q) ** 2).sum(-1), bary


def _ring(r: int, device) -> torch.Tensor:
    """Cell offsets at Chebyshev distance exactly r."""
    if r == 0:
        return torch.zeros(1, 3, dtype=torch.int64, device=device)
    ax = torch.arange(-r, r + 1, device=device)
    g = torch.stack(torch.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3)
    return g[g.abs().amax(1) == r]


class ClosestPoint:
    def __init__(self, vertices: torch.Tensor, faces: torch.Tensor, cell: float | None = None):
        self._coarser = None
        self.v = vertices.float().contiguous()
        self.f = faces.to(torch.int64).contiguous()
        dev = self.v.device
        tri = self.v[self.f]                                               # [F, 3, 3]
        lo, hi = tri.amin(1), tri.amax(1)
        if cell is None:
            edge = (tri[:, 1] - tri[:, 0]).norm(dim=-1)
            med = float(edge.median()) if edge.numel() else 1.0
            ext = float((self.v.amax(0) - self.v.amin(0)).max()) if self.v.numel() else 1.0
            cell = max(2.0 * med, ext / 1024, 1e-6)
        self.h = float(cell)
        self.origin = (self.v.amin(0) if self.v.numel() else torch.zeros(3, device=dev)) - self.h
        clo = torch.floor((lo - self.origin) / self.h).to(torch.int64)
        chi = torch.floor((hi - self.origin) / self.h).to(torch.int64)
        self.dims = (chi.amax(0) + 2).clamp(min=1).tolist() if chi.numel() else [1, 1, 1]
        span = chi - clo + 1
        count = span.prod(1)
        tid = torch.repeat_interleave(torch.arange(self.f.shape[0], device=dev), count)
        first = torch.cumsum(count, 0) - count
        k = torch.arange(int(count.sum()), device=dev) - first[tid]
        sy, sz = span[tid, 1], span[tid, 2]
        cx = clo[tid, 0] + torch.div(k, sy * sz, rounding_mode="floor")
        cy = clo[tid, 1] + torch.div(k, sz, rounding_mode="floor") % sy
        cz = clo[tid, 2] + k % sz
        key = self._key(torch.stack([cx, cy, cz], -1))
        key, order = torch.sort(key)
        self.tris = tid[order]
        self.cells, counts = torch.unique_consecutive(key, return_counts=True)
        self.start = torch.cumsum(counts, 0) - counts
        self.count = counts
        self.a, self.b, self.c = tri[:, 0].contiguous(), tri[:, 1].contiguous(), tri[:, 2].contiguous()

    def _key(self, cell: torch.Tensor) -> torch.Tensor:
        X, Y, Z = self.dims
        inside = (cell >= 0).all(-1) & (cell[..., 0] < X) & (cell[..., 1] < Y) & (cell[..., 2] < Z)
        key = (cell[..., 0] * Y + cell[..., 1]) * Z + cell[..., 2]
        return torch.where(inside, key, torch.full_like(key, -1))

    def _cell_rows(self, keys: torch.Tensor):
        """For cell keys: (start in self.tris, triangle count); count 0 for empty or outside cells."""
        n = self.cells.numel()
        pos = torch.searchsorted(self.cells, keys).clamp(max=max(n - 1, 0))
        hit = (self.cells[pos] == keys) & (keys >= 0) if n else torch.zeros_like(keys, dtype=torch.bool)
        return torch.where(hit, self.start[pos], 0), torch.where(hit, self.count[pos], 0)

    def query(self, points: torch.Tensor, max_distance: float = math.inf, chunk: int = 1 << 18):
        """-> (distance [N], face [N] (int64, -1 when nothing lies within max_distance), barycentrics [N, 3]).
        A point with nothing within max_distance gets distance max_distance (a lower bound) and face -1."""
        p_all = points.float().reshape(-1, 3)
        N = p_all.shape[0]
        dist = torch.full((N,), float(max_distance), device=p_all.device)
        face = torch.full((N,), -1, dtype=torch.int64, device=p_all.device)
        bary = torch.zeros((N, 3), device=p_all.device)
        for s in range(0, N, chunk):
            d, f, b = self._query_chunk(p_all[s:s + chunk], max_distance)
            dist[s:s + chunk], face[s:s + chunk], bary[s:s + chunk] = d, f, b
        return dist, face, bary

    def _query_chunk(self, p: torch.Tensor, max_distance: float):
        dev = p.device
        n = p.shape[0]
        best = torch.full((n,), math.inf, device=dev)
        best_f = torch.full((n,), -1, dtype=torch.int64, device=dev)
        rel = (p - self.origin) / self.h
        home = torch.floor(rel).to(torch.int64)
        wall = torch.minimum(rel - home, 1 - (rel - home)).amin(-1) * self.h   # to the nearest wall of its own cell
        X, Y, Z = self.dims
        # rings beyond the grid's far side add nothing: stop there at the latest
        outside = torch.maximum(-home, home - torch.tensor([X - 1, Y - 1, Z - 1], device=dev)).clamp(min=0).amax(-1)
        r_last = int(max(X, Y, Z)) + int(outside.max()) if n else 0
        todo = torch.arange(n, device=dev)
        r = 0
        while todo.numel() and r <= r_last:
            if r > RINGS and max(X, Y, Z) > 4:
                # Far from every triangle: an exact search in a grid of bigger cells answers in fewer rings.
                if self._coarser is None:
                    self._coarser = ClosestPoint(self.v, self.f, cell=self.h * 8)
                d_c, f_c, _ = self._coarser._query_chunk(p[todo], max_distance)
                better = (f_c >= 0) & (d_c * d_c <= best[todo])
                best[todo[better]] = d_c[better] * d_c[better]
                best_f[todo[better]] = f_c[better]
                break
            ring = _ring(r, dev)
            keys = self._key(home[todo][:, None, :] + ring[None])              # [t, R]
            st, ct = self._cell_rows(keys.reshape(-1))
            if int(ct.sum()):
                self._test(p, todo, st, ct, ring.shape[0], best, best_f)
            reach = r * self.h + wall[todo]                                     # nothing unseen is nearer
            d = best[todo].sqrt()
            done = (d <= reach) | (reach >= max_distance)
            todo = todo[~done]
            r += 1
        found = best_f >= 0
        _, bary = closest_on_triangles(p[found], self.a[best_f[found]], self.b[best_f[found]], self.c[best_f[found]])
        b_all = torch.zeros((n, 3), device=dev)
        b_all[found] = bary
        dist = torch.where(found, best.sqrt(), torch.full_like(best, float(max_distance)))
        too_far = dist > max_distance
        best_f = torch.where(too_far, torch.full_like(best_f, -1), best_f)
        dist = torch.where(too_far, torch.full_like(dist, float(max_distance)), dist)
        return dist, best_f, b_all

    def _test(self, p, todo, st, ct, R, best, best_f):
        dev = p.device
        point = todo.repeat_interleave(R)                                        # owner of each (point, cell)
        nz = torch.nonzero(ct).squeeze(1)
        st, ct, point = st[nz], ct[nz], point[nz]
        cum = torch.cumsum(ct, 0)
        total = int(cum[-1])
        s = 0
        while s < total:
            lo = int(torch.searchsorted(cum, torch.tensor(s, device=dev), right=True))
            hi = int(torch.searchsorted(cum, torch.tensor(s + PAIRS, device=dev), right=True))
            hi = max(hi, lo + 1)
            c_st, c_ct, c_pt = st[lo:hi], ct[lo:hi], point[lo:hi]
            rep = torch.repeat_interleave(torch.arange(hi - lo, device=dev), c_ct)
            first = torch.cumsum(c_ct, 0) - c_ct
            k = torch.arange(int(c_ct.sum()), device=dev) - first[rep]
            t = self.tris[c_st[rep] + k]
            q = c_pt[rep]
            d2, _ = closest_on_triangles(p[q], self.a[t], self.b[t], self.c[t])
            before = best[q]
            best.scatter_reduce_(0, q, d2, reduce="amin", include_self=True)
            best_f[q[d2 < before]] = -1                     # a nearer triangle came: forget the old one
            win = d2 <= best[q]
            # one winning triangle per point (the highest id among equally near ones)
            best_f.scatter_reduce_(0, q[win], t[win], reduce="amax", include_self=True)
            s = int(cum[hi - 1])


class cuBVH:
    """cumesh.cuBVH's unsigned_distance, on any device."""

    def __init__(self, vertices, triangles):
        if not torch.is_tensor(vertices):
            vertices = torch.as_tensor(vertices)
        if not torch.is_tensor(triangles):
            triangles = torch.as_tensor(triangles)
        self.search = ClosestPoint(vertices, triangles)

    def unsigned_distance(self, positions: torch.Tensor, return_uvw: bool = False):
        prefix = positions.shape[:-1]
        d, f, b = self.search.query(positions.to(self.search.v.device).float().reshape(-1, 3))
        return d.view(*prefix), f.view(*prefix), (b.view(*prefix, 3) if return_uvw else None)
