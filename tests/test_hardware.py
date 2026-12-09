"""The hardware check (backend/emesh/hardware.py + hardware_spec.json) with faked PC readings:
E.Mesh is only offered, set up or started on a PC that can run it."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from emesh import gpu, hardware

REPO = Path(__file__).resolve().parents[1]
SPEC = hardware.SPEC
NEW_INSTALL = {"C:": SPEC["disk"]["weights_gb"] + SPEC["disk"]["environment_gb"] + SPEC["disk"]["room_gb"]}


def card(name, vram, driver, *more):
    """A faked card: (name, MB, driver) is NVIDIA from nvidia-smi; (name, MB, driver, vendor[, source, capped]) any other."""
    vendor = more[0] if more else "NVIDIA"
    source = more[1] if len(more) > 1 else ("nvidia-smi" if vendor == "NVIDIA" else "registry")
    return gpu.GpuInfo(name, vram, 0, driver, vendor=vendor, source=source, vram_capped=bool(more[2]) if len(more) > 2 else False)


def pc(cards=(("NVIDIA GeForce RTX 4060 Ti", 8188, "621.24"),), ram_mb=65310, build=26300, system="Windows",
       free=None, needs=None) -> hardware.Reading:
    """A faked PC: by default the one E.Mesh was measured on, about to install everything on C:."""
    return hardware.Reading(
        system=system, windows_build=build,
        cards=[card(*c) for c in cards],
        ram_total_mb=ram_mb, disk_free_gb=free if free is not None else {"C:": 150.0},
        needs_gb=needs if needs is not None else dict(NEW_INSTALL))


def test_pass_on_the_measured_pc():
    v = hardware.check(pc())
    assert v.ok and v.problems == []
    assert v.tier["quality_default"] == "standard" and v.tier["low_vram"] is True
    assert "can run E.Mesh" in v.message()


def test_fail_without_any_card():
    v = hardware.check(pc(cards=()))
    assert not v.ok
    assert v.problems == ["a graphics card with at least 8 GB of memory (none was found)"]
    assert v.message().startswith("This PC can't run E.Mesh. It needs:")
    assert "Nothing was installed or downloaded." in v.message()


def test_fail_on_low_vram():
    v = hardware.check(pc(cards=(("NVIDIA GeForce RTX 3050", 6144, "621.24"),)))
    assert not v.ok and v.tier is None
    assert v.problems == ["a graphics card with at least 8 GB of memory (the NVIDIA GeForce RTX 3050 has 6 GB)"]


def test_another_makers_8_gb_card_passes_without_the_nvidia_driver_need():
    """Any maker's card with 8 GB passes the need; making new models still needs NVIDIA (makes_models, note)."""
    v = hardware.check(pc(cards=(("AMD Radeon RX 7800 XT", 16368, "31.0.24033.1003", "AMD"),)))
    assert v.ok and v.problems == []
    assert v.card == "AMD Radeon RX 7800 XT" and v.vendor == "AMD"
    assert v.makes_models is False and v.tier is None
    assert v.note == SPEC["gpu"]["make_note"] and "NVIDIA" in v.note
    assert v.checks["gpu"] == {"ok": True, "detail": "the AMD Radeon RX 7800 XT has 16 GB"}
    assert v.checks["driver"] == {"ok": None, "detail": "only for NVIDIA cards", "applies": False}
    assert "NVIDIA" in v.summary


def test_another_makers_small_card_fails_in_plain_words():
    v = hardware.check(pc(cards=(("Intel(R) UHD Graphics", 2048, "31.0.101.4502", "Intel"),)))
    assert v.problems == ["a graphics card with at least 8 GB of memory (the Intel(R) UHD Graphics has 2 GB)"]


def test_nvidia_with_enough_memory_wins_over_a_bigger_other_card():
    v = hardware.check(pc(cards=(("AMD Radeon RX 7900 XTX", 24560, "x", "AMD"), ("NVIDIA GeForce RTX 4060 Ti", 8188, "621.24"))))
    assert v.ok and v.card == "NVIDIA GeForce RTX 4060 Ti" and v.makes_models and v.note == ""
    assert v.checks["driver"] == {"ok": True, "detail": "this one is 621.24"}


def test_the_measured_pc_makes_models():
    v = hardware.check(pc())
    assert v.vendor == "NVIDIA" and v.makes_models is True and v.note == ""


def test_a_card_only_wmi_saw_at_its_4_gb_cap_is_not_a_shortfall():
    """WMI's AdapterRAM stops at 4 GB: a card it reports at the cap may have far more, so it's 'not known', not 'too small'."""
    v = hardware.check(pc(cards=(("NVIDIA GeForce RTX 4060 Ti", 4095, "621.24", "NVIDIA", "wmi", True),)))
    assert v.ok and v.problems == []
    assert v.checks["gpu"]["ok"] is None and "4 GB or more" in v.checks["gpu"]["detail"]
    assert v.makes_models is False  # setup's model choice reads the card exactly before downloading


def test_fail_on_low_disk():
    v = hardware.check(pc(free={"C:": 20.0}))
    assert not v.ok
    assert v.problems == [f"{NEW_INSTALL['C:']} GB of free disk space on C: (20 GB free)"]


def test_fail_on_low_disk_on_the_weights_drive_only():
    needs = {"C:": SPEC["disk"]["environment_gb"] + SPEC["disk"]["room_gb"], "D:": SPEC["disk"]["weights_gb"]}
    v = hardware.check(pc(free={"C:": 100.0, "D:": 10.0}, needs=needs))
    assert v.problems == [f"{SPEC['disk']['weights_gb']} GB of free disk space on D: (10 GB free)"]


def test_fail_on_low_ram():
    v = hardware.check(pc(ram_mb=16 * 1024))
    assert not v.ok and v.problems == ["at least 32 GB of memory (RAM) (this PC has 16 GB)"]


def test_a_32_gb_pc_passes():
    assert hardware.check(pc(ram_mb=32_600)).ok


def test_fail_on_windows_10_and_other_systems():
    assert hardware.check(pc(build=19045)).problems == ["Windows 11 (this PC runs Windows 10)"]
    assert hardware.check(pc(system="Linux", build=None)).problems == ["Windows 11 (this PC runs Linux)"]


def test_fail_on_old_driver():
    v = hardware.check(pc(cards=(("NVIDIA GeForce RTX 3060", 12288, "511.79"),)))
    assert v.problems == [f"{SPEC['gpu']['min_driver_words']} (this one is 511.79)"]


def test_every_shortfall_is_listed():
    v = hardware.check(pc(cards=(), ram_mb=8192, build=19045, free={"C:": 5.0}))
    assert len(v.problems) == 4


def test_checks_give_one_entry_per_need_for_the_tab_table():
    v = hardware.check(pc())
    assert list(v.checks) == SPEC["label_order"] or set(v.checks) == set(SPEC["label_order"])
    assert all(c["ok"] is True for c in v.checks.values())
    assert v.checks["gpu"]["detail"] == "the NVIDIA GeForce RTX 4060 Ti has 8 GB"
    assert v.checks["ram"]["detail"] == "this PC has 64 GB"
    bad = hardware.check(pc(cards=(), ram_mb=8192, build=19045, free={"C:": 5.0})).checks
    assert [k for k, c in bad.items() if c["ok"] is False] == ["windows", "gpu", "ram", "disk"]
    assert bad["driver"] == {"ok": None, "detail": "no NVIDIA card to check", "applies": False}
    assert bad["disk"]["detail"] == f"C: needs {NEW_INSTALL['C:']} GB and has 5 GB free"
    old = hardware.check(pc(cards=(("NVIDIA GeForce RTX 3060", 12288, "511.79"),))).checks
    assert old["driver"] == {"ok": False, "detail": "this one is 511.79"}


@pytest.mark.parametrize("vram,quality,low", [(8188, "standard", True), (12288, "standard", True),
                                              (16384, "high", True), (24576, "high", False)])
def test_tiers_follow_the_spec(vram, quality, low):
    v = hardware.check(pc(cards=(("NVIDIA card", vram, "621.24"),)))
    assert v.ok and v.tier["quality_default"] == quality and v.tier["low_vram"] is low
    c = gpu.choose([gpu.GpuInfo("NVIDIA card", vram, 0, "621.24")])  # the model choice uses the same tiers
    assert c.quality_default == quality and c.low_vram is low


def test_disk_needs_count_only_what_is_missing(tmp_path):
    repo = tmp_path / "repo"
    models = repo / "models"
    repo.mkdir()
    d = SPEC["disk"]
    needs = hardware.disk_needs(models, repo)
    assert sum(needs.values()) == d["weights_gb"] + d["environment_gb"] + d["room_gb"]
    (models / "hf" / "hub" / "models--microsoft--TRELLIS.2-4B").mkdir(parents=True)
    (repo / ".venv" / "Lib" / "site-packages" / "torch").mkdir(parents=True)
    assert sum(hardware.disk_needs(models, repo).values()) == d["room_gb"]


def test_reading_this_pc_works():
    r = hardware.read(REPO / "models")
    assert r.ram_total_mb and r.ram_total_mb > 1024
    assert r.disk_free_gb and all(v >= 0 for v in r.disk_free_gb.values())


def test_setup_stops_before_installing_anything(monkeypatch, tmp_path):
    """On a PC that falls short, setup exits with code 3 before any step runs or any setting is written."""
    sys.path.insert(0, str(REPO / "setup"))
    import setup as emesh_setup  # setup/setup.py
    from emesh import config

    monkeypatch.setattr(hardware, "read", lambda *_a, **_k: pc(cards=(("NVIDIA GeForce GTX 1650", 4096, "621.24"),)))
    local = tmp_path / "emesh.local.json"
    monkeypatch.setattr(config, "LOCAL_CONFIG", local)
    ran = []
    for step in ("step_gpu", "step_trellis_code", "step_packages", "step_weights", "step_blender", "pip_install", "fetch_checked"):
        monkeypatch.setattr(emesh_setup, step, lambda *a, _s=step, **k: ran.append(_s))
    monkeypatch.setattr(sys, "argv", ["setup.py", "--models-dir", str(tmp_path / "w")])
    with pytest.raises(SystemExit) as e:
        emesh_setup.main()
    assert e.value.code == 3
    assert ran == [] and not local.exists() and not (tmp_path / "w").exists()


def test_hwcheck_script_answers_on_this_pc():
    r = subprocess.run([sys.executable, str(REPO / "setup" / "hwcheck.py"), "--json"], capture_output=True, text=True,
                       timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode in (0, 3)
    assert '"verdict"' in r.stdout


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_tab_gate_with_faked_readings():
    """The tab's own check (web/src/hardware.js): pass, no NVIDIA, low VRAM, low RAM, unknown, stale server file."""
    r = subprocess.run(["node", str(REPO / "tests" / "hardware_gate.mjs")], capture_output=True, text=True, timeout=60,
                       cwd=REPO, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout and r.stdout.count("ok ") >= 10
