"""Graphics card check and model choice. Standard library only (setup uses it before packages exist).

Finding the cards, from the best source down (each one only fills in what the ones before it missed):
  1. nvidia-smi, on PATH or where NVIDIA's driver puts it (System32, Program Files\\NVIDIA Corporation\\NVSMI):
     NVIDIA cards with their exact memory, memory in use and driver version;
  2. Windows' display-adapter registry keys (HardwareInformation.qwMemorySize, a 64-bit byte count): every
     maker's cards, and NVIDIA's too when nvidia-smi isn't there or doesn't answer;
  3. WMI Win32_VideoController, only when the registry gave nothing: its AdapterRAM is a 32-bit number that stops
     at 4 GB, so a card it reports at the cap is marked vram_capped (its real memory is "4 GB or more, unknown").
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

# The tiers live in hardware_spec.json (the one place for what E.Mesh needs; hardware.py checks the rest).
# TRELLIS.2-4B in its low-memory mode keeps one stage on the card at a time: cards from 8 GB run it;
# from 16 GB the higher-detail cascade is the default; from 24 GB the whole model stays on the card.
_SPEC = json.loads(Path(__file__).with_name("hardware_spec.json").read_text(encoding="utf-8"))
TIERS = sorted(_SPEC["tiers"], key=lambda t: t["min_vram_mb"])
MIN_VRAM_MB = TIERS[0]["min_vram_mb"]
HIGH_VRAM_MB = TIERS[1]["min_vram_mb"]

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
# PCI vendor ids -> maker
VENDORS = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel", "5143": "Qualcomm", "1414": "Microsoft"}
WMI_CAP_MB = 4095  # AdapterRAM is a uint32: 4 GB and more all read as about 4095 MB
# The AMD path (hardware_spec.json gpu.amd): only the cards on AMD's own Windows list for PyTorch on ROCm make models.
AMD = _SPEC["gpu"].get("amd") or {}
AMD_CARDS = {c.lower() for c in AMD.get("cards", [])}


def amd_key(name: str) -> str:
    """A card's name as hardware_spec.json gpu.amd's match rule compares it: lower case, without "amd", "(tm)",
    "(r)", "™", "®" and extra spaces ("AMD Radeon(TM) RX 9070 XT" -> "radeon rx 9070 xt")."""
    low = (name or "").lower()
    for mark in ("(tm)", "(r)", "™", "®"):
        low = low.replace(mark, " ")
    return " ".join(w for w in low.split() if w != "amd")


def amd_listed(card: "GpuInfo") -> bool:
    """An AMD card on AMD's Windows list (gpu.amd.cards): the AMD path can make models on it."""
    return card.vendor.upper() == "AMD" and amd_key(card.name) in AMD_CARDS


@dataclass
class GpuInfo:
    name: str
    vram_total_mb: int
    vram_used_mb: int
    driver: str
    vendor: str = "NVIDIA"         # "NVIDIA", "AMD", "Intel", ... (added December 2026; older readers ignore it)
    source: str = "nvidia-smi"     # "nvidia-smi", "registry" or "wmi"
    vram_capped: bool = False      # WMI's 4 GB cap: the card has at least vram_total_mb, maybe much more

    @property
    def vram_free_mb(self) -> int:
        return max(0, self.vram_total_mb - self.vram_used_mb)

    @property
    def is_nvidia(self) -> bool:
        return self.vendor.upper() == "NVIDIA"


@dataclass
class EngineChoice:
    engine: str            # "trellis2" or "none"
    quality_default: str   # "fast" | "standard" | "high"
    low_vram: bool
    reason: str
    backend: str = "cuda"  # "cuda" (NVIDIA, as before) or "rocm" (a card on AMD's list: the AMD path)

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- 1. nvidia-smi

def nvidia_smi_paths() -> list[str]:
    """nvidia-smi on PATH first, then where NVIDIA's driver installs it on Windows (existing files only)."""
    out: list[str] = []
    found = shutil.which("nvidia-smi")
    if found:
        out.append(found)
    if sys.platform == "win32":
        root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
        programs = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
        for p in (os.path.join(root, "System32", "nvidia-smi.exe"),
                  os.path.join(programs, "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe")):
            if os.path.isfile(p) and all(os.path.normcase(p) != os.path.normcase(q) for q in out):
                out.append(p)
    return out


def _run(cmd: list[str], timeout: float) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def detect_nvidia(paths: list[str] | None = None, run: Callable[[list[str], float], str | None] = _run) -> list[GpuInfo]:
    """NVIDIA cards from the first nvidia-smi that answers (empty when none is there or none answers)."""
    for exe in nvidia_smi_paths() if paths is None else paths:
        out = run([exe, "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"], 20)
        cards = parse_nvidia_smi(out or "")
        if cards:
            return cards
    return []


def parse_nvidia_smi(text: str) -> list[GpuInfo]:
    cards = []
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            cards.append(GpuInfo(parts[0], int(float(parts[1])), int(float(parts[2])), parts[3]))
        except ValueError:
            continue
    return cards


# ---------------------------------------------------------------- 2. the registry

def vendor_of(device_id: str, name: str = "") -> str:
    """The maker from a PCI id ("PCI\\VEN_10DE&DEV_2803...") or, failing that, the card's name."""
    low = (device_id or "").lower()
    i = low.find("ven_")
    if i >= 0 and low[i + 4:i + 8] in VENDORS:
        return VENDORS[low[i + 4:i + 8]]
    n = (name or "").lower()
    for word, maker in (("nvidia", "NVIDIA"), ("geforce", "NVIDIA"), ("quadro", "NVIDIA"), ("radeon", "AMD"),
                        ("amd", "AMD"), ("intel", "Intel"), ("arc", "Intel"), ("qualcomm", "Qualcomm"), ("adreno", "Qualcomm")):
        if word in n.split() or n.startswith(word):
            return maker
    return "other"


def nvidia_driver_from_windows(version: str) -> str:
    """NVIDIA's own driver number from Windows' one: "32.0.16.2124" -> "621.24" (the last five digits)."""
    digits = "".join(version.split(".")[-2:]) if version.count(".") >= 3 else ""
    if len(digits) < 5 or not digits.isdigit():
        return ""
    tail = digits[-5:]
    return f"{int(tail[:3])}.{tail[3:]}"


def _mem_bytes(value) -> int | None:
    """qwMemorySize/MemorySize come as an int (QWORD/DWORD) or as raw little-endian bytes (REG_BINARY)."""
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, (bytes, bytearray)) and value:
        n = int.from_bytes(bytes(value[:8]), "little")
        return n if n > 0 else None
    return None


def parse_registry(entries: list[dict]) -> list[GpuInfo]:
    """Display-adapter keys (each a dict of the values read) -> cards. Adapters with no memory figure (remote
    display, basic display) are left out; the 32-bit MemorySize is used only when the 64-bit figure is missing."""
    cards = []
    for e in entries:
        name = str(e.get("DriverDesc") or "").strip()
        qw = _mem_bytes(e.get("HardwareInformation.qwMemorySize"))
        dw = _mem_bytes(e.get("HardwareInformation.MemorySize"))
        if not name or not (qw or dw):
            continue
        mb = int((qw or dw) // (1024 * 1024))
        capped = not qw and mb >= WMI_CAP_MB
        vendor = vendor_of(str(e.get("MatchingDeviceId") or ""), name)
        ver = str(e.get("DriverVersion") or "")
        driver = nvidia_driver_from_windows(ver) if vendor == "NVIDIA" else ver
        cards.append(GpuInfo(name, mb, 0, driver, vendor=vendor, source="registry", vram_capped=capped))
    return cards


def _read_registry() -> list[dict]:
    if sys.platform != "win32":
        return []
    import winreg
    entries: list[dict] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS)
    except OSError:
        return []
    with root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if not (len(sub) == 4 and sub.isdigit()):
                continue
            entry: dict = {}
            try:
                with winreg.OpenKey(root, sub) as k:
                    for v in ("DriverDesc", "DriverVersion", "MatchingDeviceId",
                              "HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                        try:
                            entry[v] = winreg.QueryValueEx(k, v)[0]
                        except OSError:
                            pass
            except OSError:
                continue
            entries.append(entry)
    return entries


def detect_registry(read: Callable[[], list[dict]] = _read_registry) -> list[GpuInfo]:
    try:
        return parse_registry(read())
    except Exception:  # noqa: BLE001 - one source failing must never hide the others
        return []


# ---------------------------------------------------------------- 3. WMI (last)

WMI_SCRIPT = ("Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,PNPDeviceID,DriverVersion | "
              "ConvertTo-Json -Compress")


def parse_wmi(text: str) -> list[GpuInfo]:
    try:
        data = json.loads(text or "null")
    except ValueError:
        return []
    rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    cards = []
    for r in rows:
        name = str(r.get("Name") or "").strip()
        try:
            ram = int(r.get("AdapterRAM") or 0)
        except (TypeError, ValueError):
            ram = 0
        if not name or ram <= 0:
            continue
        mb = ram // (1024 * 1024)
        vendor = vendor_of(str(r.get("PNPDeviceID") or ""), name)
        ver = str(r.get("DriverVersion") or "")
        cards.append(GpuInfo(name, mb, 0, nvidia_driver_from_windows(ver) if vendor == "NVIDIA" else ver,
                             vendor=vendor, source="wmi", vram_capped=mb >= WMI_CAP_MB))
    return cards


def detect_wmi(run: Callable[[list[str], float], str | None] = _run) -> list[GpuInfo]:
    if sys.platform != "win32":
        return []
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    ps = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return parse_wmi(run([ps, "-NoProfile", "-NonInteractive", "-Command", WMI_SCRIPT], 25) or "")


# ---------------------------------------------------------------- all together

def merge(nvidia: list[GpuInfo], others: list[GpuInfo]) -> list[GpuInfo]:
    """nvidia-smi's cards, then every other card the slower sources found. Windows' own NVIDIA entries are kept
    only when nvidia-smi gave nothing (they then stand in for it, with the driver number Windows records)."""
    rest = [c for c in others if not (nvidia and c.is_nvidia)]
    cards = nvidia + rest
    return sorted(cards, key=lambda c: (not c.is_nvidia, -c.vram_total_mb))


def detect(nvidia: Callable[[], list[GpuInfo]] = detect_nvidia,
           registry: Callable[[], list[GpuInfo]] = detect_registry,
           wmi: Callable[[], list[GpuInfo]] = detect_wmi) -> list[GpuInfo]:
    """Every graphics card this PC has, any maker, NVIDIA first (empty only when no source sees one)."""
    found = nvidia()
    others = registry()
    if not others and not found:
        others = wmi()
    return merge(found, others)


def amd_fits(card: GpuInfo, min_vram_mb: int = MIN_VRAM_MB) -> bool:
    """A listed AMD card with enough memory. Every listed card has 8 GB or more, so WMI's capped figure (4 GB or
    more) is enough for a listed one."""
    return amd_listed(card) and (card.vram_capped or card.vram_total_mb >= min_vram_mb)


def best_card(cards: list[GpuInfo], min_vram_mb: int = MIN_VRAM_MB) -> GpuInfo | None:
    """The card E.Mesh would use: the biggest NVIDIA card with enough memory, else the biggest AMD card on AMD's list
    (gpu.amd), else the biggest card of any maker (an exact memory figure beats WMI's capped one)."""
    nvidia_fit = [c for c in cards if c.is_nvidia and not c.vram_capped and c.vram_total_mb >= min_vram_mb]
    if nvidia_fit:
        return max(nvidia_fit, key=lambda c: c.vram_total_mb)
    amd_fit = [c for c in cards if amd_fits(c, min_vram_mb)]
    if amd_fit:
        return max(amd_fit, key=lambda c: (not c.vram_capped, c.vram_total_mb))
    if not cards:
        return None
    return max(cards, key=lambda c: (not c.vram_capped, c.vram_total_mb))


def _tier(vram_mb: int) -> dict | None:
    tier = None
    for t in TIERS:
        if vram_mb >= t["min_vram_mb"]:
            tier = t
    return tier


def choose(cards: list[GpuInfo]) -> EngineChoice:
    """The best image-to-3D model setting that fits the biggest NVIDIA card (tiers from hardware_spec.json), as
    before. Only without an NVIDIA card big enough, a card on AMD's list (gpu.amd) is chosen: backend "rocm", the
    AMD path (PyTorch for ROCm and E.Mesh's portable kernels)."""
    need = _SPEC["gpu"]["min_vram_words"]
    nvidia = [c for c in cards if c.is_nvidia]
    amd = [c for c in cards if amd_fits(c)]
    if amd and not any(_tier(c.vram_total_mb) for c in nvidia):
        best = max(amd, key=lambda c: (not c.vram_capped, c.vram_total_mb))
        # WMI's capped figure only says 4 GB or more: the smallest tier then (every listed card has at least 8 GB).
        tier = TIERS[0] if best.vram_capped else _tier(best.vram_total_mb)
        size = "8 GB or more" if best.vram_capped else f"{best.vram_total_mb / 1024:.1f} GB"
        return EngineChoice("trellis2", tier["quality_default"], tier["low_vram"],
                            f"{best.name} ({size}): {tier['note']}, on the AMD path (PyTorch for ROCm).", backend="rocm")
    if not nvidia:
        other = max(cards, key=lambda c: c.vram_total_mb) if cards else None
        has = f" This PC has the {other.name}." if other else ""
        return EngineChoice("none", "standard", True,
                            f"Making new 3D models needs an NVIDIA graphics card with at least {need} of memory.{has}")
    best = max(nvidia, key=lambda c: c.vram_total_mb)
    gb = best.vram_total_mb / 1024
    tier = None
    for t in TIERS:
        if best.vram_total_mb >= t["min_vram_mb"]:
            tier = t
    if tier is None:
        return EngineChoice("none", "standard", True,
                            f"{best.name} has {gb:.1f} GB; TRELLIS.2 needs at least {need} of graphics memory.")
    return EngineChoice("trellis2", tier["quality_default"], tier["low_vram"], f"{best.name} ({gb:.1f} GB): {tier['note']}.")


def summary() -> dict:
    cards = detect()
    choice = choose(cards)
    return {"cards": [asdict(c) | {"vram_free_mb": c.vram_free_mb} for c in cards], "choice": choice.as_dict()}
