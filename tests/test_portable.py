"""E.Mesh's portable kernels (backend/emesh/portable): the AMD path's stand-ins for nvdiffrast, flex_gemm, cumesh and
o_voxel's compiled half, and weight streaming.

The plain tests run on the CPU against brute-force answers. The `-m gpu` tests compare with the native CUDA kernels
on an NVIDIA card (nvdiffrast, flex_gemm, cumesh's cuBVH), where they are installed.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
F = torch.nn.functional

from emesh import portable  # noqa: E402
from emesh.portable import closest, hashgrid, raster, sparse, streaming, voxel_c  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
O_VOXEL = REPO / "vendor" / "trellis2" / "o-voxel"


# ------------------------------------------------------------------ choosing the path

def test_the_switch_and_the_install_backend_choose_the_path(monkeypatch):
    monkeypatch.setenv("EMESH_KERNELS", "portable")
    assert portable.wanted({"backend": "cuda"})
    monkeypatch.setenv("EMESH_KERNELS", "native")
    assert not portable.wanted({"backend": "rocm"})
    monkeypatch.delenv("EMESH_KERNELS")
    assert portable.wanted({"backend": "rocm"})
    assert portable.wanted({"backend": "cuda"}) == bool(getattr(torch.version, "hip", None))


def test_install_puts_the_stand_ins_under_the_native_names():
    if not (O_VOXEL / "o_voxel" / "__init__.py").is_file():
        pytest.skip("the TRELLIS.2 code is not fetched in this folder")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from emesh import portable; portable.install(sys.argv[2]); "
            "import nvdiffrast.torch as dr, cumesh, flex_gemm.ops.spconv as sp, o_voxel, o_voxel._C as c, os; "
            "from emesh.portable import raster, voxel_c; "
            "assert dr is raster and cumesh.PORTABLE and flex_gemm.PORTABLE and c is voxel_c; "
            "assert os.environ['ATTN_BACKEND'] == 'sdpa' and os.environ['SPARSE_ATTN_BACKEND'] == 'sdpa'; "
            "assert 'site-packages' not in o_voxel.__file__; print('ok')").replace("flex_gemm.PORTABLE",
                                                                                  "sys.modules['flex_gemm'].PORTABLE")
    env = {**os.environ, "EMESH_KERNELS": "portable"}
    env.pop("ATTN_BACKEND", None)
    env.pop("SPARSE_ATTN_BACKEND", None)
    r = subprocess.run([sys.executable, "-c", code, str(REPO / "backend"), str(O_VOXEL)], capture_output=True,
                       text=True, env=env, timeout=300)
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stderr[-2000:]


def test_install_refuses_after_a_native_import(monkeypatch):
    monkeypatch.setattr(portable, "INSTALLED", False)
    monkeypatch.setitem(sys.modules, "nvdiffrast", object())
    with pytest.raises(RuntimeError):
        portable.install(O_VOXEL)


def test_the_o_voxel_parts_not_used_for_making_models_fail_plainly():
    with pytest.raises(NotImplementedError):
        voxel_c.mesh_to_flexible_dual_grid_cpu()


# ------------------------------------------------------------------ the rasteriser (CPU)

def centres(H, W):
    ys = (torch.arange(H) + 0.5) / H * 2 - 1
    xs = (torch.arange(W) + 0.5) / W * 2 - 1
    return xs[None, :].expand(H, W), ys[:, None].expand(H, W)


def test_rasterize_covers_the_right_pixels_and_interpolates_exactly():
    H, W = 48, 64
    pos = torch.tensor([[[-0.9, -0.8, 0.2, 1.0], [0.7, -0.6, 0.3, 1.0], [-0.2, 0.85, 0.4, 1.0]]])
    tri = torch.tensor([[0, 1, 2]], dtype=torch.int32)
    rast, _ = raster.rasterize(raster.RasterizeCudaContext(), pos, tri, (H, W))
    cx, cy = centres(H, W)
    hit = rast[0, ..., 3] > 0
    # Inside test by edge functions on the pixel centres, in pixel units and double precision. Coverage is decided
    # with the corners snapped to a 1/16-pixel grid (as nvdiffrast does), which moves an edge by at most
    # sqrt(2)/32 px: a centre that close to an edge may go either way, so only those are left out of the comparison.
    p = pos[0, :, :2].double()
    P = torch.stack([(p[:, 0] * 0.5 + 0.5) * W, (p[:, 1] * 0.5 + 0.5) * H], 1)
    gx, gy = (cx.double() * 0.5 + 0.5) * W, (cy.double() * 0.5 + 0.5) * H

    def edge(a, b):
        return ((b[0] - a[0]) * (gy - a[1]) - (b[1] - a[1]) * (gx - a[0])) / torch.linalg.norm(b - a)
    e = torch.stack([edge(P[0], P[1]), edge(P[1], P[2]), edge(P[2], P[0])])
    inside = (e > 0).all(0) | (e < 0).all(0)
    sure = e.abs().amin(0) > 2 ** 0.5 / 32
    assert torch.equal(hit[sure], inside[sure]) and hit.sum() > 300
    assert (~sure).sum() < 0.01 * H * W
    xy, _ = raster.interpolate(pos[..., :2].contiguous(), rast, tri)
    assert torch.allclose(xy[0, ..., 0][hit], cx[hit], atol=1e-5)
    assert torch.allclose(xy[0, ..., 1][hit], cy[hit], atol=1e-5)
    assert (xy[0][~hit] == 0).all()


def test_the_nearest_triangle_wins_and_shared_edges_draw_once():
    H = W = 32
    quad = [[-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]]
    pos = torch.tensor([[[*q, 0.5, 1.0] for q in quad] + [[*q, 0.2, 1.0] for q in quad]])
    near = torch.tensor([[4, 5, 6]], dtype=torch.int32)
    tri = torch.tensor([[0, 1, 2], [0, 2, 3], [4, 5, 6]], dtype=torch.int32)
    rast, _ = raster.rasterize(None, pos, tri, (H, W))
    ids = rast[0, ..., 3].long()
    alone, _ = raster.rasterize(None, pos, near, (H, W))
    assert ((ids == 3) == (alone[0, ..., 3] > 0)).all()  # the near triangle wherever it draws
    # the two far triangles share the diagonal: every pixel they own is drawn by exactly one, none left out
    far, _ = raster.rasterize(None, pos, tri[:2], (H, W))
    assert (far[0, ..., 3] > 0).all()


def test_texture_linear_and_nearest():
    tex = torch.tensor([[[[0.0], [1.0]], [[2.0], [3.0]]]])  # [1, 2, 2, 1]: row 0 = v 0
    uv = torch.tensor([[[[0.25, 0.25], [0.75, 0.25], [0.5, 0.5], [0.25, 0.75]]]])
    lin = raster.texture(tex, uv, filter_mode="linear")[0, 0, :, 0]
    assert torch.allclose(lin, torch.tensor([0.0, 1.0, 1.5, 2.0]), atol=1e-6)
    near = raster.texture(tex, uv, filter_mode="nearest")[0, 0, :, 0]
    assert torch.equal(near[[0, 1, 3]], torch.tensor([0.0, 1.0, 2.0]))


# ------------------------------------------------------------------ hash maps and sparse convolution (CPU)

def random_voxels(n=600, size=12, batches=2, seed=0):
    g = torch.Generator().manual_seed(seed)
    c = torch.randint(0, size, (n * 3, 3), generator=g)
    b = torch.randint(0, batches, (n * 3, 1), generator=g)
    coords = torch.unique(torch.cat([b, c], 1), dim=0)[:n]
    return coords.to(torch.int32), size, batches


def test_the_o_voxel_hashmap_finds_every_stored_row():
    coords, size, _ = random_voxels()
    keys = torch.empty(4 * coords.shape[0], dtype=torch.int64)
    vals = torch.empty_like(keys)
    voxel_c.hashmap_insert_3d_idx_as_val_cuda(keys, vals, coords, size, size, size)
    got = voxel_c.hashmap_lookup_3d_cuda(keys, vals, coords.flip(0), size, size, size)
    assert got.dtype == torch.uint32
    assert torch.equal(got.to(torch.int64), torch.arange(coords.shape[0] - 1, -1, -1))
    miss = torch.tensor([[0, size + 3, 0, 0], [5, 1, 1, 1]], dtype=torch.int32)
    assert (voxel_c.hashmap_lookup_3d_cuda(keys, vals, miss, size, size, size).to(torch.int64) == 0xFFFFFFFF).all()


@pytest.mark.parametrize("dilation", [1, 2])
def test_the_neighbour_map_matches_brute_force(dilation):
    coords, size, batches = random_voxels()
    shape = (batches, 1, size, size, size)
    nmap = sparse.neighbour_map(coords, shape, (3, 3, 3), (dilation,) * 3)
    where = {tuple(c.tolist()): i for i, c in enumerate(coords)}
    offs = sparse.kernel_offsets((3, 3, 3), (dilation,) * 3, "cpu")
    for i in range(0, coords.shape[0], 37):
        for k, o in enumerate(offs.tolist()):
            b, x, y, z = coords[i].tolist()
            assert nmap[i, k].item() == where.get((b, x + o[0], y + o[1], z + o[2]), -1)


def test_submanifold_conv_equals_a_dense_conv_at_the_active_voxels():
    coords, size, batches = random_voxels(400, 10)
    g = torch.Generator().manual_seed(1)
    Ci, Co = 5, 7
    feats = torch.randn(coords.shape[0], Ci, generator=g, dtype=torch.float64)
    weight = torch.randn(Co, 3, 3, 3, Ci, generator=g, dtype=torch.float64)
    bias = torch.randn(Co, generator=g, dtype=torch.float64)
    out, _ = sparse.sparse_submanifold_conv3d(feats, coords, (batches, Ci, size, size, size), weight, bias)
    vol = torch.zeros(batches, Ci, size, size, size, dtype=torch.float64)
    b, x, y, z = coords.long().unbind(1)
    vol[b, :, x, y, z] = feats
    dense = F.conv3d(vol, weight.permute(0, 4, 1, 2, 3), bias, padding=1)
    assert torch.allclose(out, dense[b, :, x, y, z], atol=1e-10)


# ------------------------------------------------------------------ closest point (CPU)

def test_closest_point_matches_brute_force():
    g = torch.Generator().manual_seed(2)
    v = torch.randn(300, 3, generator=g)
    f = torch.randint(0, 300, (200, 3), generator=g)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    pts = torch.randn(500, 3, generator=g) * 0.8
    d, face, _ = closest.ClosestPoint(v, f).query(pts)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    best = torch.full((pts.shape[0],), math.inf)
    for t in range(f.shape[0]):
        d2, bary = closest.closest_on_triangles(pts, a[t].expand_as(pts), b[t].expand_as(pts), c[t].expand_as(pts))
        on = bary[:, :1] * a[t] + bary[:, 1:2] * b[t] + bary[:, 2:] * c[t]  # the point itself, from its barycentrics
        assert torch.allclose((on - pts).norm(dim=-1) ** 2, d2, atol=1e-4)
        best = torch.minimum(best, d2.clamp(min=0).sqrt())
    assert torch.allclose(d, best, atol=1e-5) and (face >= 0).all()


# ------------------------------------------------------------------ weight streaming

class Tiny(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.a = torch.nn.Linear(4, 8)
        self.b = torch.nn.Sequential(torch.nn.Linear(8, 3), torch.nn.LayerNorm(3))
        self.register_buffer("table", torch.arange(6.0))

    @property
    def device(self):
        return next(self.parameters()).device

    def forward(self, x):
        return self.b(self.a(x)) + self.table[:3]


@pytest.fixture
def tiny_file(tmp_path):
    from safetensors.torch import save_file
    torch.manual_seed(3)
    ref = Tiny()
    sd = {k: v.to(torch.bfloat16) for k, v in ref.state_dict().items() if k != "table"}
    path = tmp_path / "tiny.safetensors"
    save_file(sd, str(path))
    return ref, path


def test_a_streamed_model_holds_no_weights_in_memory(tiny_file):
    _, path = tiny_file
    with streaming.params_on_meta():
        m = streaming._construct(Tiny, {}, {})
    streaming.stream(m, str(path))
    assert all(p.device.type == "meta" for p in m.parameters())
    assert m.table.device.type == "cpu" and torch.equal(m.table, torch.arange(6.0))  # buffers stay real
    m.cpu()
    m.half()
    assert all(p.device.type == "meta" and p.dtype == torch.float16 for p in m.parameters())
    assert streaming.card_bytes(m) == 0


def test_a_checkpoint_missing_a_weight_is_refused(tmp_path):
    from safetensors.torch import save_file
    save_file({"a.weight": torch.zeros(8, 4)}, str(tmp_path / "part.safetensors"))
    with streaming.params_on_meta():
        m = Tiny()
    with pytest.raises(RuntimeError, match="lacks"):
        streaming.stream(m, str(tmp_path / "part.safetensors"))


@pytest.mark.gpu
def test_streaming_onto_the_card_equals_a_normal_load(tiny_file):
    if not torch.cuda.is_available():
        pytest.skip("no graphics card")
    ref, path = tiny_file
    ref.load_state_dict({k: v.float() for k, v in __import__("safetensors.torch").torch.load_file(str(path)).items()},
                        strict=False)
    ref = ref.half().cuda()
    with streaming.params_on_meta():
        m = streaming._construct(Tiny, {}, {})
    streaming.stream(m, str(path))
    m.half()
    m.cuda()
    x = torch.randn(5, 4, device="cuda", dtype=torch.float16)
    assert torch.equal(m(x), ref(x))
    assert streaming.card_bytes(m) > 0
    m.b.cpu()  # a block moved off the card on its own (TRELLIS.2's decoder does this)
    assert all(p.device.type == "meta" for p in m.b.parameters()) and m.a.weight.is_cuda
    m.cpu()
    assert streaming.card_bytes(m) == 0
    m.cuda()  # read again
    assert torch.equal(m(x), ref(x))


# ------------------------------------------------------------------ against the native kernels (NVIDIA card)

@pytest.mark.gpu
def test_the_rasteriser_matches_nvdiffrast():
    dr = pytest.importorskip("nvdiffrast.torch")
    if not torch.cuda.is_available():
        pytest.skip("no graphics card")
    g = torch.Generator(device="cuda").manual_seed(4)
    n = 400
    xyz = (torch.rand(n * 3, 3, device="cuda", generator=g) - 0.5) * torch.tensor([1.6, 1.6, 1.0], device="cuda")
    w = 1.5 + xyz[:, 2:3]
    pos = torch.cat([xyz[:, :2] * w * 0.9, xyz[:, 2:3] * 0.5 * w, w], 1)[None].contiguous()
    tri = torch.arange(n * 3, device="cuda", dtype=torch.int32).reshape(n, 3)
    ours, _ = raster.rasterize(None, pos, tri, (256, 320))
    theirs, _ = dr.rasterize(dr.RasterizeCudaContext(), pos, tri, (256, 320))
    assert torch.equal(ours[..., 3] > 0, theirs[..., 3] > 0)
    same = ours[..., 3] == theirs[..., 3]
    assert same.float().mean() > 0.999
    assert (ours[..., :2] - theirs[..., :2])[same].abs().max() < 1e-4


@pytest.mark.gpu
def test_the_neighbour_map_matches_flex_gemm():
    if not torch.cuda.is_available():
        pytest.skip("no graphics card")
    if "flex_gemm" in sys.modules and getattr(sys.modules["flex_gemm"], "PORTABLE", False):
        pytest.skip("the portable stand-in is installed in this process")
    try:
        import flex_gemm.ops.spconv as spconv
        from flex_gemm.ops.spconv.submanifold_conv3d import SubMConv3dFunction as Native
    except Exception:  # noqa: BLE001
        pytest.skip("flex_gemm is not installed")
    spconv.ALGORITHM = spconv.Algorithm.EXPLICIT_GEMM  # as E.Mesh's worker sets it
    coords, size, batches = random_voxels(3000, 32)
    coords = coords.contiguous().cuda()
    shape = torch.Size([batches, 16, size, size, size])
    for dil in ((1, 1, 1), (2, 2, 2)):
        theirs = Native._compute_neighbor_cache(coords, shape, (3, 3, 3), dil)["neighbor_map"].int()
        ours = sparse.neighbour_map(coords, shape, (3, 3, 3), dil)
        assert torch.equal(ours, theirs), dil
