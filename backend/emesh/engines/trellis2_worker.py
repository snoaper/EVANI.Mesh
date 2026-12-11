"""TRELLIS.2 worker: a separate Python process that owns the graphics card.

It reads one JSON command per line on stdin and answers with JSON lines on stdout, each starting with
"@@" so ordinary prints of the model code can't be mistaken for answers:
  {"cmd": "generate", "image": "...png", "views": ["...png", ...], "out_dir": "...", "seed": 1,
   "quality": "standard", "texture_size": 2048, "decimation": 200000}
  ("views": optional extra pictures of the same object, other angles; up to 3, see trellis2_multi.py.
   "decimation": optional; each quality has its own default face count.)
  -> @@{"event": "progress", "p": 0.42, "stage": "Shaping"}  (many)
  -> @@{"event": "done", "glb": ".../model.glb", "seconds": 61.0}  or  @@{"event": "error", "error": "..."}
  {"cmd": "ping"} -> @@{"event": "pong", "loaded": true}
  {"cmd": "quit"}

It runs with the weights folder as its working folder (TRELLIS.2 looks for MODELS/dinov3 and
MODELS/RMBG-2.0 there) and with the Hugging Face hub switched to offline: nothing is downloaded here.

On the AMD path (emesh.portable.wanted(): an install whose backend is "rocm", PyTorch for ROCm, or EMESH_KERNELS=portable
to run that path on an NVIDIA card for testing) the native NVIDIA-only packages are replaced by E.Mesh's own portable
stand-ins before TRELLIS.2 is imported, the background remover is BiRefNet (MIT) instead of RMBG-2.0, and the weights
are streamed from their files per stage (emesh.portable.streaming). The NVIDIA path is unchanged.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
os.environ.setdefault("TORCHDYNAMO_DISABLE", "1")

_real_stdout = sys.stdout
sys.stdout = sys.stderr  # model code prints a lot: keep stdout for answers only

# ---------------------------------------------------------------- no internet while generating
# Every Python network connection from this process must stay on this computer. Anything else is
# refused and counted, so "no external calls" is enforced, not just hoped for (see BLOCKED in "done").
import socket as _socket  # noqa: E402

BLOCKED: list[str] = []
_LOCAL = ("127.", "::1", "localhost", "0.0.0.0")


def _is_local(addr) -> bool:
    host = addr[0] if isinstance(addr, tuple) else str(addr)
    return isinstance(host, str) and host.startswith(_LOCAL)


def _guard_connect(original):
    def connect(self, addr, *a, **k):
        if self.family in (_socket.AF_INET, _socket.AF_INET6) and not _is_local(addr):
            BLOCKED.append(str(addr))
            print(f"[worker] blocked a network connection to {addr}", flush=True)
            raise OSError("E.Mesh blocks internet access while generating")
        return original(self, addr, *a, **k)
    return connect


def _guard_getaddrinfo(original):
    def getaddrinfo(host, *a, **k):
        if host is not None and not _is_local((str(host),)) and host not in ("", None):
            BLOCKED.append(f"dns:{host}")
            print(f"[worker] blocked a name lookup for {host}", flush=True)
            raise _socket.gaierror("E.Mesh blocks internet access while generating")
        return original(host, *a, **k)
    return getaddrinfo


if os.environ.get("EMESH_ALLOW_NETWORK") != "1":
    _socket.socket.connect = _guard_connect(_socket.socket.connect)
    _socket.socket.connect_ex = _guard_connect(_socket.socket.connect_ex)
    _socket.getaddrinfo = _guard_getaddrinfo(_socket.getaddrinfo)

QUALITY = {
    # pipeline type, sampler steps (sparse structure, shape, texture)
    "fast": ("512", 8, 8, 8),
    "standard": ("1024_cascade", 12, 12, 12),
    # 1536_cascade is the finest grid TRELLIS.2 has; 12 steps are its own defaults (pipeline.json).
    "high": ("1536_cascade", 12, 12, 12),
}
# Faces kept when the mesh is simplified for the GLB. High keeps more, so thin parts (ropes, railings,
# masts) survive the simplification; its 1536 grid makes far more faces than 200 000 to start with.
DECIMATION = {"fast": 150000, "standard": 200000, "high": 500000}

STAGES = [  # name, share of the whole job
    ("Removing the background", 0.03),
    ("Reading the picture", 0.04),
    ("Finding the shape", 0.18),
    ("Shaping the surface", 0.30),
    ("Painting the textures", 0.20),
    ("Building the mesh", 0.10),
    ("Baking textures into the GLB", 0.15),
]


def send(obj: dict) -> None:
    _real_stdout.write("@@" + json.dumps(obj) + "\n")
    _real_stdout.flush()


class Progress:
    def __init__(self):
        self.stage = 0
        self.inner = 0.0

    def at(self, stage: int, inner: float = 0.0) -> None:
        self.stage, self.inner = stage, max(0.0, min(1.0, inner))
        done = sum(s for _, s in STAGES[:stage]) + STAGES[stage][1] * self.inner
        send({"event": "progress", "p": round(min(done, 0.99), 4), "stage": STAGES[stage][0]})


PROGRESS = Progress()


def _patch_progress(pipeline, samplers_module) -> None:
    """Report each sampler step and each pipeline stage."""
    import tqdm as _tqdm_mod  # noqa: F401
    from trellis2.pipelines.samplers import flow_euler

    stage_of_desc = []

    class _Tqdm:
        def __init__(self, iterable=None, desc="", disable=False, **_):
            self.iterable = list(iterable) if iterable is not None else []

        def __iter__(self):
            n = max(1, len(self.iterable))
            for i, item in enumerate(self.iterable):
                PROGRESS.at(PROGRESS.stage, i / n)
                yield item
            PROGRESS.at(PROGRESS.stage, 1.0)

    flow_euler.tqdm = _Tqdm

    def wrap(name, stage):
        original = getattr(pipeline, name, None)
        if original is None:
            return

        def wrapped(*a, **k):
            PROGRESS.at(stage, 0.0)
            return original(*a, **k)
        setattr(pipeline, name, wrapped)

    wrap("preprocess_image", 0)
    wrap("sample_sparse_structure", 2)
    wrap("sample_shape_slat", 3)
    wrap("sample_shape_slat_cascade", 3)
    wrap("sample_tex_slat", 4)
    wrap("decode_latent", 5)
    del stage_of_desc


def _apply_windows_patches() -> None:
    """The same flex_gemm fallbacks the TRELLIS.2 Windows build applies in its own worker."""
    import torch
    try:
        import flex_gemm.ops.spconv as spconv
        from flex_gemm.ops.spconv import Algorithm
        spconv.ALGORITHM = Algorithm.EXPLICIT_GEMM
    except Exception as e:  # noqa: BLE001
        print(f"[worker] flex_gemm spconv patch skipped: {e}")
    try:
        import flex_gemm.kernels as fgk
        if not hasattr(fgk, "triton"):
            class _TritonFallback:
                @staticmethod
                def indice_weighed_sum_fwd(feats, indices, weights):
                    n = feats.shape[0]
                    idx = indices.long().clamp(min=0, max=n - 1)
                    out = torch.zeros((idx.shape[0], feats.shape[-1]), dtype=feats.dtype, device=feats.device)
                    for i in range(idx.shape[1]):
                        out += feats[idx[:, i]] * weights[:, i].unsqueeze(-1)
                    return out

                @staticmethod
                def indice_weighed_sum_bwd_input(grad_output, indices, weights, n):
                    idx = indices.long().clamp(min=0, max=n - 1)
                    weighted = grad_output.unsqueeze(1) * weights.unsqueeze(-1)
                    grad = torch.zeros(n, grad_output.shape[1], device=grad_output.device, dtype=grad_output.dtype)
                    grad.scatter_add_(0, idx.reshape(-1, 1).expand(-1, grad_output.shape[1]), weighted.reshape(-1, grad_output.shape[1]))
                    return grad
            fgk.triton = _TritonFallback()
    except Exception as e:  # noqa: BLE001
        print(f"[worker] flex_gemm triton patch skipped: {e}")


class Engine:
    def __init__(self, hf_repo: str, trellis_dir: str = ""):
        self.hf_repo = hf_repo
        self.trellis_dir = trellis_dir
        self.pipeline = None
        self.portable = False
        self.streaming = False

    def load(self) -> None:
        if self.pipeline is not None:
            return
        # The weights folder (this process's working folder) must still hold the pinned files: RMBG-2.0's (or on the
        # AMD path BiRefNet's) birefnet.py runs with trust_remote_code, so its code and configs are re-checked on every
        # load (weights.check_at_load).
        backend = str(Path(__file__).resolve().parents[2])
        if backend not in sys.path:
            sys.path.append(backend)
        from emesh import portable, weights
        self.portable = portable.wanted()
        weights.check_at_load(os.getcwd(), backend="rocm" if self.portable else "cuda")
        if self.portable:
            portable.install(Path(self.trellis_dir) / "o-voxel")
        else:
            _apply_windows_patches()
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError("PyTorch sees no graphics card it can use." if self.portable else
                               "PyTorch sees no NVIDIA graphics card.")
        from trellis2.pipelines import Trellis2ImageTo3DPipeline
        from trellis2.pipelines import samplers
        if self.portable:
            from emesh.portable import rembg, streaming
            rembg.use_birefnet(os.getcwd())
            self.streaming = streaming.wanted()
            if self.streaming:
                streaming.enable()
        t0 = time.time()
        pipeline = Trellis2ImageTo3DPipeline.from_pretrained(self.hf_repo)
        pipeline.low_vram = True
        pipeline.cuda()
        _patch_progress(pipeline, samplers)
        self.pipeline = pipeline
        print(f"[worker] pipeline loaded in {time.time() - t0:.1f}s")

    def generate(self, cmd: dict) -> dict:
        t0 = time.time()
        PROGRESS.at(0, 0.0)
        self.load()  # first: on the AMD path it puts the portable stand-ins in place before o_voxel is imported
        import torch
        import o_voxel
        from PIL import Image

        p = self.pipeline
        quality = cmd.get("quality", "standard")
        ptype, ss_steps, shape_steps, tex_steps = QUALITY.get(quality, QUALITY["standard"])
        from trellis2_multi import MAX_VIEWS, run_multi
        out_dir = cmd["out_dir"]
        os.makedirs(out_dir, exist_ok=True)
        paths = [cmd["image"], *list(cmd.get("views") or [])][:MAX_VIEWS]
        prepared_all = []
        for i, path in enumerate(paths):
            image = Image.open(path)
            image.load()
            prepared = p.preprocess_image(image)
            prepared.save(os.path.join(out_dir, "prepared.png" if i == 0 else f"prepared-{i + 1}.png"))
            prepared_all.append(prepared)
        PROGRESS.at(1, 0.0)
        with torch.inference_mode():
            if len(prepared_all) > 1:
                outputs, latents = run_multi(
                    p, prepared_all, int(cmd.get("seed", 1)),
                    {"steps": ss_steps}, {"steps": shape_steps}, {"steps": tex_steps}, ptype)
            else:
                outputs, latents = p.run(
                    prepared_all[0],
                    seed=int(cmd.get("seed", 1)),
                    preprocess_image=False,
                    sparse_structure_sampler_params={"steps": ss_steps},
                    shape_slat_sampler_params={"steps": shape_steps},
                    tex_slat_sampler_params={"steps": tex_steps},
                    pipeline_type=ptype,
                    return_latent=True,
                )
        mesh = outputs[0]
        shape_slat, tex_slat, res = latents
        del outputs, latents, shape_slat, tex_slat
        torch.cuda.empty_cache()
        mesh.simplify(16777216)  # nvdiffrast limit
        mesh.attrs = mesh.attrs.float()
        for model in p.models.values():
            model.cpu()
        torch.cuda.empty_cache()
        PROGRESS.at(6, 0.0)
        glb = o_voxel.postprocess.to_glb(
            vertices=mesh.vertices,
            faces=mesh.faces,
            attr_volume=mesh.attrs,
            coords=mesh.coords,
            attr_layout=p.pbr_attr_layout,
            grid_size=res,
            aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
            decimation_target=int(cmd.get("decimation") or DECIMATION.get(quality, 200000)),
            texture_size=int(cmd.get("texture_size", 2048)),
            remesh=True,
            remesh_band=1,
            remesh_project=0,
            use_tqdm=False,
        )
        glb_path = os.path.join(out_dir, "model.glb")
        glb.export(glb_path)
        del mesh, glb
        torch.cuda.empty_cache()
        torch.cuda.synchronize()
        return {"event": "done", "glb": glb_path, "seconds": round(time.time() - t0, 1),
                "views": len(prepared_all), "grid": int(res), "pipeline": ptype,
                "kernels": "portable" if self.portable else "native", "streaming": self.streaming,
                "peak_vram_mb": int(torch.cuda.max_memory_allocated() / 2**20),
                "network_blocked": list(BLOCKED), "offline": os.environ.get("HF_HUB_OFFLINE") == "1"}


def main() -> None:
    trellis_dir = sys.argv[1]
    hf_repo = sys.argv[2] if len(sys.argv) > 2 else "microsoft/TRELLIS.2-4B"
    # The TRELLIS.2 code goes first: this folder (on the path as the script's own, for trellis2_multi.py)
    # also holds E.Mesh's trellis2.py, which must not hide the real trellis2 package.
    sys.path.insert(0, trellis_dir)
    engine = Engine(hf_repo, trellis_dir)
    send({"event": "ready"})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except ValueError:
            send({"event": "error", "error": "bad command"})
            continue
        what = cmd.get("cmd")
        if what == "quit":
            break
        if what == "ping":
            send({"event": "pong", "loaded": engine.pipeline is not None})
            continue
        if what == "load":
            try:
                engine.load()
                send({"event": "loaded"})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                send({"event": "error", "error": f"{type(e).__name__}: {e}"})
            continue
        if what == "generate":
            try:
                send(engine.generate(cmd))
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                try:
                    import torch
                    torch.cuda.empty_cache()
                except Exception:  # noqa: BLE001
                    pass
                send({"event": "error", "error": f"{type(e).__name__}: {e}"})
            continue
        send({"event": "error", "error": f"unknown command {what!r}"})


if __name__ == "__main__":
    main()
