"""The AMD path (hardware_spec.json gpu.amd, backend "rocm"): who gets it, what setup installs for it, and that the NVIDIA
path stays exactly as it was. All with faked hardware readings and faked installers: nothing is downloaded here."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from emesh import config, gpu, hardware, pins, weights

REPO = Path(__file__).resolve().parents[1]
LOCKS = REPO / "setup" / "locks"
SPEC = hardware.SPEC
AMD = SPEC["gpu"]["amd"]
NEW_INSTALL = {"C:": SPEC["disk"]["weights_gb"] + SPEC["disk"]["environment_gb"] + SPEC["disk"]["room_gb"]}


def amd(name, mb=16368, source="registry", capped=False, driver="32.0.21030.2001"):
    return gpu.GpuInfo(name, mb, 0, driver, vendor="AMD", source=source, vram_capped=capped)


def nvidia(name="NVIDIA GeForce RTX 4060 Ti", mb=8188, driver="621.24"):
    return gpu.GpuInfo(name, mb, 0, driver)


def pc(*cards) -> hardware.Reading:
    return hardware.Reading(system="Windows", windows_build=26300, cards=list(cards), ram_total_mb=65310,
                            disk_free_gb={"C:": 150.0}, needs_gb=dict(NEW_INSTALL))


# ------------------------------------------------------------------ hardware_spec.json

def test_the_spec_names_amds_own_windows_list():
    assert AMD["status"] == "test" and AMD["backend"] == "rocm" and AMD["python"] == "3.12"
    assert AMD["cards"] == ["Radeon RX 9070", "Radeon RX 9070 XT", "Radeon AI PRO R9700", "Radeon RX 9060 XT",
                            "Radeon RX 7900 XTX", "Radeon PRO W7900", "Radeon PRO W7900 Dual Slot", "Radeon RX 7700"]
    assert AMD["gfx"] == ["gfx1200", "gfx1201", "gfx1100", "gfx1101"]
    assert AMD["min_vram_mb"] == SPEC["gpu"]["min_vram_mb"] == 7500  # the 8 GB floor stays
    assert "26.2.2" in AMD["driver_words"] and "Adrenalin" in AMD["driver_words"]
    assert AMD["noncommercial_parts"] == []
    # Older Evani.Apps read make_vendor: it stays NVIDIA; newer ones read make_vendors.
    assert SPEC["gpu"]["make_vendor"] == "NVIDIA" and SPEC["gpu"]["make_vendors"] == ["NVIDIA", "AMD"]
    assert len(SPEC["gpu"]["noncommercial_parts"]) == 4 and any("cubvh" in p for p in SPEC["gpu"]["noncommercial_parts"])
    assert "needs an NVIDIA graphics card" in SPEC["gpu"]["make_note"]


# ------------------------------------------------------------------ the gate, with faked cards

@pytest.mark.parametrize("name", AMD["cards"])
def test_every_listed_card_makes_models_on_the_amd_path(name):
    v = hardware.check(pc(amd("AMD " + name)))
    assert v.ok and v.makes_models and v.backend == "rocm" and v.python == "3.12"
    assert v.vendor == "AMD" and v.tier is not None and v.note == ""
    assert v.checks["driver"]["ok"] is None and v.checks["driver"]["applies"] is False
    assert AMD["driver_words"] in v.checks["driver"]["detail"]
    assert AMD["driver_words"] in v.summary
    c = gpu.choose([amd("AMD " + name)])
    assert c.engine == "trellis2" and c.backend == "rocm"


@pytest.mark.parametrize("name", ["AMD Radeon(TM) RX 9070 XT", "AMD Radeon™ RX 7900 XTX", "Radeon® RX 7700",
                                  "AMD  Radeon  PRO  W7900  Dual Slot", "amd radeon ai pro r9700"])
def test_how_windows_writes_a_listed_name_does_not_matter(name):
    assert gpu.amd_listed(amd(name))
    assert hardware.check(pc(amd(name))).backend == "rocm"


@pytest.mark.parametrize("name", ["AMD Radeon RX 7900 XT", "AMD Radeon RX 9070 GRE", "AMD Radeon RX 7800 XT",
                                  "AMD Radeon RX 7700 XT", "AMD Radeon RX 6900 XT", "AMD Radeon PRO W7800"])
def test_a_card_not_on_amds_list_does_not_make_models(name):
    v = hardware.check(pc(amd(name)))
    assert v.ok and not v.makes_models and v.backend is None and v.python == "3.11"
    assert v.checks["driver"] == {"ok": None, "detail": "only for NVIDIA cards", "applies": False}
    assert v.note == SPEC["gpu"]["make_note"]
    c = gpu.choose([amd(name)])
    assert c.engine == "none" and c.backend == "cuda"


def test_a_listed_name_from_another_maker_is_not_taken():
    fake = gpu.GpuInfo("Radeon RX 9070", 16368, 0, "1", vendor="other", source="registry")
    assert not gpu.amd_listed(fake) and hardware.check(pc(fake)).backend is None


def test_a_listed_card_only_wmi_saw_gets_the_smallest_tier():
    """WMI's 4 GB cap: every listed card has 8 GB or more, so it still makes models, in the 8 GB tier."""
    v = hardware.check(pc(amd("AMD Radeon RX 9070 XT", 4095, "wmi", True)))
    assert v.ok and v.makes_models and v.backend == "rocm"
    assert v.tier["min_vram_mb"] == 7500 and "8 GB or more" in v.summary
    c = gpu.choose([amd("AMD Radeon RX 9070 XT", 4095, "wmi", True)])
    assert c.backend == "rocm" and c.quality_default == SPEC["tiers"][0]["quality_default"]


def test_a_small_listed_card_fails_the_floor():
    v = hardware.check(pc(amd("AMD Radeon RX 9060 XT", 6144)))
    assert not v.ok and not v.makes_models and v.backend is None


def test_the_tier_follows_the_amd_cards_memory():
    assert hardware.check(pc(amd("AMD Radeon RX 7900 XTX", 24560))).tier["min_vram_mb"] == 23000
    assert gpu.choose([amd("AMD Radeon RX 7900 XTX", 24560)]).low_vram is False
    assert hardware.check(pc(amd("AMD Radeon RX 9060 XT", 8176))).tier["min_vram_mb"] == 7500


def test_an_nvidia_card_big_enough_always_wins():
    for cards in ([nvidia(), amd("AMD Radeon RX 7900 XTX", 24560)], [amd("AMD Radeon RX 7900 XTX", 24560), nvidia()]):
        v = hardware.check(pc(*cards))
        assert v.backend == "cuda" and v.card == "NVIDIA GeForce RTX 4060 Ti" and v.python == "3.11"
        c = gpu.choose(cards)
        assert c.backend == "cuda" and "4060 Ti" in c.reason


def test_a_listed_amd_card_beats_an_nvidia_card_too_small():
    cards = [nvidia("NVIDIA GeForce RTX 3050", 6144), amd("AMD Radeon RX 9070", 16304)]
    v = hardware.check(pc(*cards))
    assert v.ok and v.backend == "rocm" and v.card == "AMD Radeon RX 9070"
    assert gpu.choose(cards).backend == "rocm"


def test_the_nvidia_choice_is_unchanged():
    c = gpu.choose([nvidia()])
    assert (c.engine, c.backend, c.low_vram) == ("trellis2", "cuda", True)
    assert c.reason == f"NVIDIA GeForce RTX 4060 Ti (8.0 GB): {SPEC['tiers'][0]['note']}."
    v = hardware.check(pc(nvidia()))
    assert v.backend == "cuda" and v.checks["driver"] == {"ok": True, "detail": "this one is 621.24"}


def test_hwcheck_prints_the_python_version(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("hwcheck_amd_test", REPO / "setup" / "hwcheck.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for cards, want in (([amd("AMD Radeon RX 9070 XT")], "3.12"), ([nvidia()], "3.11"), ([amd("AMD Radeon RX 7800 XT")], "3.11")):
        monkeypatch.setattr(mod.hardware, "read", lambda models_dir, c=cards: pc(*c))
        assert mod.main(["--python"]) == 0
        assert capsys.readouterr().out.strip() == want


def test_emesh_cmd_makes_the_venv_with_the_version_hwcheck_names():
    cmd = (REPO / "emesh.cmd").read_text(encoding="utf-8")
    assert 'hwcheck.py" --python' in cmd
    assert "venv --python %PYVER% --managed-python" in cmd and "py -%PYVER% -m venv" in cmd


# ------------------------------------------------------------------ the locks

def direct_entries(path: Path) -> dict[str, tuple[str, list[str]]]:
    out: dict[str, tuple[str, list[str]]] = {}
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([a-z0-9\-]+) @ (\S+) \\$", line)
        if m:
            current = m.group(1)
            out[current] = (m.group(2), [])
            continue
        h = re.fullmatch(r"\s+--hash=sha256:([0-9a-f]{64})", line)
        if h and current:
            out[current][1].append(h.group(1))
        elif line.strip() and not line.startswith("#"):
            raise AssertionError(f"unexpected line in {path.name}: {line}")
    return out


def test_the_rocm_torch_lock_is_amds_four_wheels_each_hashed():
    e = direct_entries(LOCKS / "torch-rocm.lock")
    assert set(e) == {"torch", "torchvision", "rocm-sdk-core", "rocm-sdk-libraries-custom"}
    for name, (url, hashes) in e.items():
        assert url.startswith(pins.ROCM_BASE) and url.startswith("https://repo.radeon.com/rocm/windows/rocm-rel-7.2.1/")
        assert url.endswith(".whl") and len(hashes) == 1, name
    assert "torch-2.9.1%2Brocm7.2.1-cp312-cp312-win_amd64.whl" in e["torch"][0]
    assert "torchvision-0.24.1%2Brocm7.2.1-cp312-cp312-win_amd64.whl" in e["torchvision"][0]
    ins = [l.split(" @ ") for l in (LOCKS / "torch-rocm.in").read_text(encoding="utf-8").splitlines()
           if l and not l.startswith("#")]
    assert {n: u for n, u in ins} == {n: u for n, (u, _) in e.items()}


def lock_versions(path: Path) -> dict[str, tuple[str, int]]:
    out, current = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)", line)
        if m:
            current = re.sub(r"[-_.]+", "-", m.group(1)).lower()
            out[current] = (m.group(2), 0)
        elif current and "--hash=sha256:" in line:
            out[current] = (out[current][0], out[current][1] + 1)
    return out


def test_the_rocm_package_lock_is_the_nvidia_one_without_nvidia_parts():
    rocm = lock_versions(LOCKS / "requirements-rocm.lock")
    cuda = lock_versions(LOCKS / "requirements.lock")
    assert all(n > 0 for _, n in rocm.values())
    assert "triton-windows" not in rocm and "xformers" not in rocm
    assert set(rocm) == (set(cuda) - {"triton-windows"}) | {"fast-simplification", "xatlas"}
    assert all(rocm[k][0] == cuda[k][0] for k in rocm if k in cuda)  # the same versions as the NVIDIA path
    assert rocm["fast-simplification"][0] == "0.2.0" and rocm["xatlas"][0] == "0.0.11"


def test_the_nvidia_locks_are_byte_for_byte_unchanged():
    """The AMD path adds its own files; the NVIDIA ones are those of the last reviewed commit (3092993)."""
    for name in ("torch.lock", "torch.in", "requirements.lock", "requirements.in"):
        try:
            old = subprocess.run(["git", "-C", str(REPO), "show", f"3092993:setup/locks/{name}"], capture_output=True,
                                 check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("no git history here")
        assert (LOCKS / name).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), name


# ------------------------------------------------------------------ AMD's rocm loader, repacked

def fake_sdist(tmp_path: Path, version="7.2.1", extra: dict | None = None) -> Path:
    files = {
        f"rocm-{version}/PKG-INFO": f"Metadata-Version: 2.4\nName: rocm\nVersion: {version}\n".encode(),
        f"rocm-{version}/src/rocm.egg-info/entry_points.txt": b"[console_scripts]\nrocm-sdk = rocm_sdk.__main__:main\n",
        f"rocm-{version}/src/rocm_sdk/__init__.py": b"x = 1\n",
        f"rocm-{version}/src/rocm_sdk/__main__.py": b"def main(): pass\n",
        f"rocm-{version}/src/rocm_sdk/_devel.py": b"y = 2\n",
        f"rocm-{version}/src/rocm_sdk/_dist_info.py": b"__version__ = '7.2.1'\n",
        f"rocm-{version}/src/rocm_sdk/tests/core_test.py": b"raise SystemExit\n",
        f"rocm-{version}/setup.py": b"raise SystemExit('never run')\n",
        **(extra or {}),
    }
    p = tmp_path / f"rocm-{version}.tar.gz"
    with tarfile.open(p, "w:gz") as tar:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = 1234567
            tar.addfile(ti, io.BytesIO(data))
    return p


@pytest.fixture
def rocm_wheel():
    spec = importlib.util.spec_from_file_location("rocm_wheel_test", REPO / "setup" / "rocm_wheel.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_repack_is_the_same_bytes_every_time(rocm_wheel, tmp_path):
    sdist = fake_sdist(tmp_path)
    a = rocm_wheel.build(sdist, tmp_path / "a").read_bytes()
    b = rocm_wheel.build(sdist, tmp_path / "b").read_bytes()
    assert a == b
    z = zipfile.ZipFile(io.BytesIO(a))
    names = [i.filename for i in z.infolist()]
    assert names[-1] == "rocm-7.2.1.dist-info/RECORD" and names[:-1] == sorted(names[:-1])
    assert all(i.date_time == (1980, 1, 1, 0, 0, 0) and i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
    assert not any("tests" in n or n.endswith("setup.py") for n in names)  # AMD's tests and setup.py are left out
    assert z.read("rocm_sdk/_dist_info.py") == b"__version__ = '7.2.1'\n"  # AMD's own code, unchanged
    record = z.read("rocm-7.2.1.dist-info/RECORD").decode()
    for n in names[:-1]:
        import base64
        digest = base64.urlsafe_b64encode(hashlib.sha256(z.read(n)).digest()).rstrip(b"=").decode()
        assert f"{n},sha256={digest},{len(z.read(n))}" in record


def test_the_repack_refuses_another_version_or_a_link(rocm_wheel, tmp_path):
    with pytest.raises(ValueError):
        rocm_wheel.build(fake_sdist(tmp_path, "7.2.0"), tmp_path / "o")
    bad = tmp_path / "bad"
    bad.mkdir()
    p = bad / "rocm-7.2.1.tar.gz"
    with tarfile.open(p, "w:gz") as tar:
        for name in ("PKG-INFO",):
            data = b"Metadata-Version: 2.4\nName: rocm\nVersion: 7.2.1\n"
            ti = tarfile.TarInfo(f"rocm-7.2.1/{name}")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
        ti = tarfile.TarInfo("rocm-7.2.1/src/rocm_sdk/__init__.py")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "../../../../evil.py"
        tar.addfile(ti)
    with pytest.raises(ValueError):
        rocm_wheel.build(p, tmp_path / "o2")


def test_the_real_rocm_archive_repacks_to_the_pin(rocm_wheel, tmp_path):
    """Only where the archive was fetched before (docs/amd.md, "Moving a pin"): it must give exactly the pinned wheel."""
    sdist = REPO / ".evani" / "tmp" / "emesh-amd" / "dl-rocm" / "rocm-7.2.1.tar.gz"
    if not sdist.is_file():
        pytest.skip("AMD's rocm archive is not on this PC")
    assert pins.sha256_file(sdist) == pins.ROCM_SDIST_SHA256
    assert pins.sha256_file(rocm_wheel.build(sdist, tmp_path)) == pins.ROCM_WHEEL_SHA256


# ------------------------------------------------------------------ setup on the AMD path

@pytest.fixture
def setup_mod(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path / "emesh.local.json")
    spec = importlib.util.spec_from_file_location("emesh_setup_amd_test", REPO / "setup" / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def settings_in(tmp_path: Path) -> config.Settings:
    return config.Settings(models_dir=tmp_path / "models", outputs_dir=tmp_path / "out", port=8959, project_roots=[],
                           blender=tmp_path / "vendor" / "blender" / "blender.exe", vendor_dir=tmp_path / "vendor")


def test_rocm_packages_come_from_amds_lock_then_the_repacked_loader_then_pypi(setup_mod, tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(setup_mod, "pip_install", lambda args: calls.append(("pip", list(args))))
    monkeypatch.setattr(setup_mod, "install_wheels", lambda w, reinstall=True: calls.append(("wheels", dict(w))))
    loader = tmp_path / "rocm-7.2.1-py3-none-any.whl"
    monkeypatch.setattr(setup_mod, "rocm_loader_wheel", lambda s: loader)
    whl = tmp_path / "whl"
    whl.mkdir()
    fake = [whl / n for n in sorted(pins.TRELLIS2_WHEELS)]
    monkeypatch.setattr(setup_mod, "trellis_wheels", lambda s: fake)
    monkeypatch.setattr(setup_mod, "installed", lambda name: None)
    choice = gpu.EngineChoice("trellis2", "standard", True, "x", backend="rocm")
    setup_mod.step_packages(settings_in(tmp_path), choice)
    assert calls[0] == ("pip", ["-r", str(setup_mod.ROCM_TORCH_LOCK), "--no-index"])
    assert calls[1] == ("wheels", {loader: pins.ROCM_WHEEL_SHA256})
    assert calls[2] == ("pip", ["-r", str(setup_mod.ROCM_PACKAGES_LOCK), "--index-url", setup_mod.PYPI_INDEX])
    # Of the TRELLIS.2 build's wheels only utils3d: nvdiffrast, nvdiffrec_render, cumesh, flex_gemm, o_voxel never.
    assert calls[3] == ("wheels", {whl / "utils3d-0.0.2-py3-none-any.whl": pins.TRELLIS2_WHEELS["utils3d-0.0.2-py3-none-any.whl"]})
    assert len(calls) == 4


def test_the_loader_wheel_must_match_its_pin(setup_mod, tmp_path, monkeypatch, rocm_wheel):
    sdist = fake_sdist(tmp_path)
    monkeypatch.setattr(setup_mod, "fetch_checked", lambda urls, dest, sha, what: sdist)
    with pytest.raises(SystemExit) as e:
        setup_mod.rocm_loader_wheel(settings_in(tmp_path))
    assert "SHA-256" in str(e.value) or "not the file" in str(e.value)
    good = rocm_wheel.wheel_bytes(sdist)
    monkeypatch.setattr(setup_mod.pins, "ROCM_WHEEL_SHA256", hashlib.sha256(good).hexdigest())
    assert setup_mod.rocm_loader_wheel(settings_in(tmp_path)).read_bytes() == good


def test_the_amd_path_never_downloads_rmbg(setup_mod, tmp_path, monkeypatch):
    got = []

    def fetch(urls, dest, sha, what):
        got.append(what)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"zip")
        return dest

    def unzip(zip_path, root):
        name = zip_path.stem
        (root / name).mkdir(parents=True, exist_ok=True)
        (root / name / "model.safetensors").write_bytes(b"w")

    monkeypatch.setattr(setup_mod, "fetch_checked", fetch)
    monkeypatch.setattr(setup_mod, "unzip", unzip)
    monkeypatch.setattr(setup_mod.weights, "zip_complete", lambda d, n: False)
    config.write_local({"backend": "rocm"})
    setup_mod.step_extra_models(settings_in(tmp_path / "a"))
    assert got == ["dinov3.zip"]
    got.clear()
    config.write_local({"backend": "cuda"})
    setup_mod.step_extra_models(settings_in(tmp_path / "b"))
    assert got == ["dinov3.zip", "RMBG-2.0.zip"]  # the NVIDIA path as before


def test_setup_clears_finished_before_it_starts_and_sets_it_only_at_the_end(setup_mod, tmp_path, monkeypatch):
    """Review m8: a run stopped part-way leaves setup_done false, whatever an earlier run wrote."""
    config.write_local({"setup_done": True})
    ok = hardware.Verdict(ok=True, problems=[], tier=SPEC["tiers"][0], card="x", summary="ok", backend="cuda")
    monkeypatch.setattr(setup_mod.hardware, "check", lambda r: ok)
    monkeypatch.setattr(setup_mod.hardware, "read", lambda d: None)
    monkeypatch.setattr(setup_mod, "step_gpu", lambda: gpu.EngineChoice("trellis2", "standard", True, "x"))
    monkeypatch.setattr(setup_mod.sys, "argv", ["setup.py"])

    def stopped(settings):
        assert config.read_local()["setup_done"] is False  # already cleared when the first step starts
        raise SystemExit("stopped")
    monkeypatch.setattr(setup_mod, "step_trellis_code", stopped)
    with pytest.raises(SystemExit):
        setup_mod.main()
    assert config.read_local()["setup_done"] is False


def test_check_only_leaves_finished_alone(setup_mod, monkeypatch):
    config.write_local({"setup_done": True})
    ok = hardware.Verdict(ok=True, problems=[], tier=SPEC["tiers"][0], card="x", summary="ok", backend="cuda")
    monkeypatch.setattr(setup_mod.hardware, "check", lambda r: ok)
    monkeypatch.setattr(setup_mod.hardware, "read", lambda d: None)
    monkeypatch.setattr(setup_mod, "step_gpu", lambda: gpu.EngineChoice("trellis2", "standard", True, "x"))
    monkeypatch.setattr(setup_mod.sys, "argv", ["setup.py", "--check"])
    setup_mod.main()
    assert config.read_local()["setup_done"] is True


def test_the_amd_path_needs_python_312(setup_mod, monkeypatch):
    v = hardware.Verdict(ok=True, problems=[], tier=SPEC["tiers"][0], card="x", summary="ok", backend="rocm")
    monkeypatch.setattr(setup_mod.hardware, "check", lambda r: v)
    monkeypatch.setattr(setup_mod.hardware, "read", lambda d: None)
    monkeypatch.setattr(setup_mod.sys, "argv", ["setup.py"])
    with pytest.raises(SystemExit) as e:
        setup_mod.main()
    assert "Python 3.12" in str(e.value)


def test_step_gpu_records_the_backend(setup_mod, monkeypatch):
    monkeypatch.setattr(setup_mod.gpu, "detect", lambda: [amd("AMD Radeon RX 9070 XT")])
    assert setup_mod.step_gpu().backend == "rocm"
    assert config.read_local()["backend"] == "rocm"
    monkeypatch.setattr(setup_mod.gpu, "detect", lambda: [nvidia()])
    setup_mod.step_gpu()
    assert config.read_local()["backend"] == "cuda"


# ------------------------------------------------------------------ the weights list per backend

def test_the_weights_list_per_backend():
    cuda = {e.rel for e in weights.entries(backend="cuda")}
    rocm = {e.rel for e in weights.entries(backend="rocm")}
    snap = weights.snapshot_rel("ZhengPeng7/BiRefNet", pins.AMD_HF_REVISIONS["ZhengPeng7/BiRefNet"])
    assert {f"{snap}/{n}" for n in pins.AMD_HF_FILES["ZhengPeng7/BiRefNet"]} == rocm - cuda
    assert {r for r in cuda - rocm} == {r for r in cuda if r.startswith("MODELS/RMBG-2.0/")}
    assert not any("RMBG" in r for r in rocm)
    # The NVIDIA list is the manifest's "hf" and "zips" exactly as before.
    man = weights.manifest()
    assert len(cuda) == sum(len(s["files"]) for s in man["hf"].values()) + sum(len(s["files"]) for s in man["zips"].values())
    assert man["amd"]["hf"]["ZhengPeng7/BiRefNet"]["revision"] == pins.AMD_HF_REVISIONS["ZhengPeng7/BiRefNet"]
    assert set(man["amd"]["hf"]["ZhengPeng7/BiRefNet"]["files"]) == set(pins.AMD_HF_FILES["ZhengPeng7/BiRefNet"])


def test_the_backend_comes_from_the_install_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path / "emesh.local.json")
    monkeypatch.delenv("EMESH_BACKEND", raising=False)
    assert weights.active_backend() == "cuda"
    config.write_local({"backend": "rocm"})
    assert weights.active_backend() == "rocm"
    monkeypatch.setenv("EMESH_BACKEND", "cuda")
    assert weights.active_backend() == "cuda"


def test_birefnet_code_is_hashed_at_load_on_the_amd_path(tmp_path, monkeypatch):
    """birefnet.py runs with trust_remote_code: on the AMD path a changed copy stops the load, as RMBG-2.0's does."""
    snap = tmp_path / weights.snapshot_rel("ZhengPeng7/BiRefNet", pins.AMD_HF_REVISIONS["ZhengPeng7/BiRefNet"])
    snap.mkdir(parents=True)
    (snap / "birefnet.py").write_text("import os  # changed\n")
    with pytest.raises(weights.WeightsNotTrusted):
        weights.check_at_load(tmp_path, backend="rocm")
    weights.check_at_load(tmp_path, backend="cuda")  # the NVIDIA path doesn't load it
