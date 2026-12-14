from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import tarfile
import zipfile

import pytest

from emesh import config, setup_gpu
from emesh.engines.generate import gguf_args, gguf_env


@pytest.mark.parametrize("system,arch,card,expected", [
    ("win32", "AMD64", "NVIDIA GeForce RTX 4060 Ti", "cuda"),
    ("linux", "x86_64", "NVIDIA A40", "cuda"),
    ("win32", "AMD64", "AMD Radeon RX 7900 XTX", "vulkan"),
    ("linux", "x86_64", "Advanced Micro Devices, Inc. [AMD/ATI]", "vulkan"),
    ("darwin", "arm64", "Apple M1", "metal"),
    ("darwin", "arm64", "Apple M5 Pro", "metal"),
])
def test_native_routes(home, system, arch, card, expected):
    target = config.host_target(system, arch)
    backend = setup_gpu.choose_backend(target, [card])
    assert backend == expected
    config.configure(backend=backend, runtime=str(home / "test cli"), weights=str(home / "my weights"))
    args = gguf_args(config.load(), {"quality": "fast", "seed": 0, "texture_size": 1024})
    assert args[args.index("--models") + 1] == str(home / "my weights")
    assert "--require-gpu" in args
    assert ("--fa-fast" in args) == (expected == "metal")
    assert "--webp" in args and "off" in args
    if expected != "metal":
        file = setup_gpu.runtime_name(target, backend)
        assert config.PINS["runtimes"][file]["size"] > 10_000_000


def test_rocm_setup_and_mixed_adapters(home, monkeypatch):
    monkeypatch.setenv("TRELLIS_DUMP_POST", "ignored")
    names = ["Radeon RX 9070", "NVIDIA RTX 4070"]
    assert setup_gpu.choose_backend("windows-x64", names, "rocm") == "rocm"
    assert setup_gpu.choose_backend("linux-x64", names, "vulkan") == "vulkan"
    assert gguf_env("rocm")["GGML_CUDA_DISABLE_GRAPHS"] == "1"
    assert "TRELLIS_DUMP_POST" not in gguf_env("cuda")
    assert setup_gpu.choose_backend("windows-x64", names) == "cuda"
    for target in ("windows-x64", "linux-x64"):
        for gpu in ("cuda", "cuda12", "rocm", "vulkan"):
            name = setup_gpu.runtime_name(target, gpu)
            assert len(config.PINS["runtimes"][name]["sha256"]) == 64


def test_unsupported_host_is_not_treated_as_apple_or_cuda():
    with pytest.raises(ValueError):
        config.host_target("darwin", "x86_64")
    with pytest.raises(ValueError):
        setup_gpu.choose_backend("macos-arm64", [], "cuda")
    with pytest.raises(ValueError):
        setup_gpu.choose_backend("linux-x64", [], "metal")


def test_metal_uses_the_two_pinned_archives_and_embeds_kernels(tmp_path):
    cmake, build = setup_gpu.metal_commands(tmp_path / "source", tmp_path / "build")
    for flag in ("-DGGML_METAL=ON", "-DGGML_METAL_EMBED_LIBRARY=ON", "-DTRELLIS_WEBP=OFF",
                 "-DBUILD_SHARED_LIBS=OFF", "-DCMAKE_OSX_ARCHITECTURES=arm64"):
        assert flag in cmake
    assert "trellis-cli" in build
    assert len(config.PINS["sources"]) == 2
    assert all(len(s["sha256"]) == 64 for s in config.PINS["sources"].values())


@pytest.mark.parametrize("level", ["q4", "q8", "f16"])
def test_full_weight_sets(home, level):
    specs = config.weight_specs(level)
    assert set(specs) == {"birefnet.gguf", "dinov3.gguf", "shape_dec.gguf", "shape_flow_512.gguf",
                          "shape_flow_1024.gguf", "ss_dec.gguf", "ss_flow.gguf", "tex_dec.gguf",
                          "tex_flow_512.gguf", "tex_flow_1024.gguf"}
    assert all(s["size"] > 100_000_000 and len(bytes.fromhex(s["sha256"])) == 32 for s in specs.values())


def test_uninstalled_engine_does_not_claim_readiness(home):
    config.configure(backend="cuda", runtime=str(home / "nonexistent"))
    assert not config.load().available()
    with pytest.raises(ValueError, match="Incomplete"):
        config.use_existing(str(home))


class Reply(io.BytesIO):
    url = "https://example.invalid/fixture"
    status = 200
    headers = {}


def test_install_checks_before_promoting_or_resuming(tmp_path, monkeypatch):
    path = tmp_path / "model.gguf"
    good = b"first second"
    spec = {"size": len(good), "sha256": hashlib.sha256(good).hexdigest()}
    monkeypatch.setattr(setup_gpu.urllib.request, "urlopen", lambda *a, **k: Reply(b"!" * len(good)))
    with pytest.raises(ValueError, match="SHA-256"):
        setup_gpu.fetch(Reply.url, path, spec)
    assert not path.exists()
    path.with_suffix(".gguf.part").write_bytes(good[:6])

    def resume(req, **kw):
        assert req.headers["Range"] == "bytes=6-"
        stream = Reply(good[6:])
        stream.status = 206
        stream.headers = {"Content-Range": "bytes 6-11/12"}
        return stream

    monkeypatch.setattr(setup_gpu.urllib.request, "urlopen", resume)
    assert setup_gpu.fetch(Reply.url, path, spec).read_bytes() == good
    path.write_bytes(b"keep")
    with pytest.raises(ValueError, match="Move it aside"):
        setup_gpu.fetch(Reply.url, path, spec)
    assert path.read_bytes() == b"keep"


def test_archive_import_limits(tmp_path):
    path = tmp_path / "runtime.zip"
    out = tmp_path / "cli"
    out.mkdir()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../test.dll", b"unwanted")
        archive.writestr("trellis-cli.exe", b"cli")
        archive.writestr("trellis-server.exe", b"unwanted")
        archive.writestr("ggml.dll", b"library")
    setup_gpu.install_archive(path, out)
    assert {p.name for p in out.iterdir()} == {"trellis-cli.exe", "ggml.dll"}
    assert not (tmp_path / "test.dll").exists()
