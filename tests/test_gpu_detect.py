"""Finding the graphics card (backend/emesh/gpu.py) from several sources, with faked answers:
nvidia-smi (on PATH or in NVIDIA's folders), Windows' display-adapter registry keys, then WMI.

The owner's PC (December 2026) for reference: nvidia-smi says 8188 MB, the registry's qwMemorySize 8585740288 bytes,
WMI's AdapterRAM 4293918720 (its 32-bit cap)."""
from __future__ import annotations

import json
import sys

import pytest

from emesh import gpu

SMI = "NVIDIA GeForce RTX 4060 Ti, 8188, 1655, 621.24\n"
REG_4060 = {"DriverDesc": "NVIDIA GeForce RTX 4060 Ti", "DriverVersion": "32.0.16.2124",
            "MatchingDeviceId": "pci\\ven_10de&dev_2803", "HardwareInformation.qwMemorySize": 8585740288,
            "HardwareInformation.MemorySize": 4293918720}
REG_RDP = {"DriverDesc": "Microsoft Remote Display Adapter", "DriverVersion": "10.0.26100.9549",
           "MatchingDeviceId": "RdpIdd_IndirectDisplay"}
REG_AMD = {"DriverDesc": "AMD Radeon RX 7800 XT", "DriverVersion": "31.0.24033.1003",
           "MatchingDeviceId": "PCI\\VEN_1002&DEV_747E", "HardwareInformation.qwMemorySize": (16 * 1024 ** 3).to_bytes(8, "little")}
WMI_4060 = json.dumps({"Name": "NVIDIA GeForce RTX 4060 Ti", "AdapterRAM": 4293918720,
                       "PNPDeviceID": "PCI\\VEN_10DE&DEV_2803&SUBSYS_271719DA", "DriverVersion": "32.0.16.2124"})


def none():
    return []


# ---------------------------------------------------------------- nvidia-smi

def test_nvidia_smi_from_its_answer():
    cards = gpu.detect_nvidia(paths=["nvidia-smi"], run=lambda cmd, t: SMI)
    assert [(c.name, c.vram_total_mb, c.driver, c.vendor, c.source) for c in cards] == \
        [("NVIDIA GeForce RTX 4060 Ti", 8188, "621.24", "NVIDIA", "nvidia-smi")]


def test_nvidia_smi_not_on_path_is_found_in_system32():
    """Not on PATH: the next known place answers (the first path is never even run when it isn't there)."""
    asked = []

    def run(cmd, timeout):
        asked.append(cmd[0])
        return SMI if cmd[0].endswith(r"System32\nvidia-smi.exe") else None
    cards = gpu.detect_nvidia(paths=[r"C:\Windows\System32\nvidia-smi.exe"], run=run)
    assert cards and cards[0].vram_total_mb == 8188
    assert asked == [r"C:\Windows\System32\nvidia-smi.exe"]


def test_a_silent_nvidia_smi_falls_through_to_the_next_path():
    answers = {"a": None, "b": ""}
    cards = gpu.detect_nvidia(paths=["a", "b", "c"], run=lambda cmd, t: answers.get(cmd[0], SMI))
    assert len(cards) == 1


def test_known_paths_include_system32_and_nvsmi(monkeypatch, tmp_path):
    monkeypatch.setattr(gpu.shutil, "which", lambda _n: None)
    monkeypatch.setattr(gpu.sys, "platform", "win32")
    (tmp_path / "System32").mkdir()
    (tmp_path / "System32" / "nvidia-smi.exe").write_text("")
    nvsmi = tmp_path / "PF" / "NVIDIA Corporation" / "NVSMI"
    nvsmi.mkdir(parents=True)
    (nvsmi / "nvidia-smi.exe").write_text("")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "PF"))
    assert gpu.nvidia_smi_paths() == [str(tmp_path / "System32" / "nvidia-smi.exe"), str(nvsmi / "nvidia-smi.exe")]


# ---------------------------------------------------------------- the registry

def test_registry_gives_the_true_memory_past_4_gb():
    cards = gpu.parse_registry([REG_4060, REG_RDP])
    assert len(cards) == 1  # the remote display adapters have no memory figure
    c = cards[0]
    assert (c.name, c.vram_total_mb, c.vendor, c.source, c.vram_capped) == ("NVIDIA GeForce RTX 4060 Ti", 8188, "NVIDIA", "registry", False)
    assert c.driver == "621.24"  # Windows' 32.0.16.2124 is NVIDIA's 621.24


def test_registry_binary_value_and_other_makers():
    c = gpu.parse_registry([REG_AMD])[0]
    assert (c.vendor, c.vram_total_mb, c.driver) == ("AMD", 16384, "31.0.24033.1003")


def test_registry_with_only_the_32_bit_size_is_marked_capped():
    c = gpu.parse_registry([{**REG_4060, "HardwareInformation.qwMemorySize": None}])[0]
    assert c.vram_capped and c.vram_total_mb == 4095


def test_registry_failure_gives_nothing_instead_of_an_error():
    def broken():
        raise OSError("access denied")
    assert gpu.detect_registry(read=broken) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_registry_reads_on_this_pc():
    assert isinstance(gpu.detect_registry(), list)


# ---------------------------------------------------------------- WMI and its 4 GB cap

def test_wmi_adapter_ram_cap_is_flagged_not_believed():
    c = gpu.parse_wmi(WMI_4060)[0]
    assert c.vram_total_mb == 4095 and c.vram_capped is True and c.vendor == "NVIDIA" and c.source == "wmi"


def test_wmi_small_card_is_believed():
    c = gpu.parse_wmi(json.dumps([{"Name": "Intel(R) UHD Graphics", "AdapterRAM": 1073741824, "PNPDeviceID": "PCI\\VEN_8086&DEV_9BC4"}]))[0]
    assert (c.vendor, c.vram_total_mb, c.vram_capped) == ("Intel", 1024, False)


def test_wmi_bad_text_gives_nothing():
    assert gpu.parse_wmi("") == [] and gpu.parse_wmi("not json") == []


# ---------------------------------------------------------------- together

def test_nvidia_smi_missing_registry_still_finds_the_8_gb_card():
    """The case behind "none was found": nvidia-smi not reachable. The registry still finds the card with 8 GB."""
    cards = gpu.detect(nvidia=none, registry=lambda: gpu.parse_registry([REG_4060, REG_RDP]), wmi=lambda: pytest.fail("WMI not needed"))
    assert [(c.name, c.vram_total_mb, c.source) for c in cards] == [("NVIDIA GeForce RTX 4060 Ti", 8188, "registry")]
    best = gpu.best_card(cards)
    assert best and best.vram_total_mb >= gpu.MIN_VRAM_MB


def test_only_wmi_left_the_capped_card_is_still_found():
    cards = gpu.detect(nvidia=none, registry=none, wmi=lambda: gpu.parse_wmi(WMI_4060))
    assert len(cards) == 1 and cards[0].vram_capped


def test_nvidia_smi_wins_over_the_registry_copy_and_other_makers_are_kept():
    cards = gpu.detect(nvidia=lambda: gpu.parse_nvidia_smi(SMI), registry=lambda: gpu.parse_registry([REG_4060, REG_AMD]), wmi=none)
    assert [(c.name, c.source) for c in cards] == [("NVIDIA GeForce RTX 4060 Ti", "nvidia-smi"), ("AMD Radeon RX 7800 XT", "registry")]


def test_no_source_sees_a_card():
    assert gpu.detect(nvidia=none, registry=none, wmi=none) == []


def test_model_choice_needs_nvidia():
    amd = gpu.parse_registry([REG_AMD])
    c = gpu.choose(amd)
    assert c.engine == "none" and "NVIDIA" in c.reason and "AMD Radeon RX 7800 XT" in c.reason
    assert gpu.choose(gpu.parse_registry([REG_4060]) + amd).engine == "trellis2"


def test_vendor_from_pci_id_or_name():
    assert gpu.vendor_of("PCI\\VEN_10DE&DEV_2803") == "NVIDIA"
    assert gpu.vendor_of("pci\\ven_1002&dev_747e") == "AMD"
    assert gpu.vendor_of("", "Intel(R) Arc(TM) A770 Graphics") == "Intel"
    assert gpu.vendor_of("RdpIdd_IndirectDisplay", "Microsoft Remote Display Adapter") == "other"


def test_driver_number_from_windows():
    assert gpu.nvidia_driver_from_windows("32.0.16.2124") == "621.24"
    assert gpu.nvidia_driver_from_windows("31.0.15.7024") == "570.24"
    assert gpu.nvidia_driver_from_windows("garbage") == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_this_pc_without_nvidia_smi_on_path(monkeypatch):
    """This PC, with nvidia-smi hidden from every path: the registry must still find a card (if it has one)."""
    real = gpu.detect()
    monkeypatch.setattr(gpu, "nvidia_smi_paths", lambda: [])
    without = gpu.detect(nvidia=lambda: gpu.detect_nvidia())
    if real:
        best_real, best_without = gpu.best_card(real), gpu.best_card(without)
        assert best_without is not None and best_without.name == best_real.name
        assert abs(best_without.vram_total_mb - best_real.vram_total_mb) < 64
