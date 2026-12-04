"""Can this PC run E.Mesh? One check, used by setup (before anything is installed), by the server at start
and, through the same numbers in hardware_spec.json, by the tab page.

Standard library only: setup runs it with whatever Python the PC has, before the .venv exists.

  read(models_dir, repo)  what this PC reports (Windows build, NVIDIA cards, RAM, free disk)
  check(reading)          the verdict: ok, and every shortfall in plain words
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import gpu

SPEC_FILE = Path(__file__).with_name("hardware_spec.json")
SPEC: dict = json.loads(SPEC_FILE.read_text(encoding="utf-8"))
REPO = Path(__file__).resolve().parents[2]


@dataclass
class Reading:
    """What the PC reports. Tests build these by hand to fake any PC."""
    system: str                          # "Windows", "Linux", ...
    windows_build: int | None            # 22000 and up is Windows 11
    cards: list[gpu.GpuInfo]             # NVIDIA cards only (nvidia-smi); empty when none or no driver
    ram_total_mb: int | None
    disk_free_gb: dict[str, float]       # drive (or mount) -> free GB
    needs_gb: dict[str, float] = field(default_factory=dict)  # drive -> GB this install still needs there


@dataclass
class Verdict:
    ok: bool
    problems: list[str]                  # each one thing the PC is missing, in plain words
    tier: dict | None                    # the spec tier the biggest card falls in (None when it falls short)
    card: str | None
    summary: str

    def as_dict(self) -> dict:
        return asdict(self)

    def message(self) -> str:
        if self.ok:
            return self.summary
        lines = ["This PC can't run E.Mesh. It needs:"] + [f"  - {p}" for p in self.problems]
        lines.append("Nothing was installed or downloaded.")
        return "\n".join(lines)


# ---------------------------------------------------------------- reading the PC

def _ram_total_mb() -> int | None:
    if sys.platform == "win32":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys // (1024 * 1024))
        return None
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1024 * 1024))
    except (ValueError, OSError, AttributeError):
        return None


def _existing(path: Path) -> Path:
    """The nearest folder that exists (the weights folder may not be made yet)."""
    p = Path(path).resolve()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def _drive(path: Path) -> str:
    p = _existing(path)
    return p.drive or p.anchor or str(p)


def weights_present(models_dir: Path) -> bool:
    return (Path(models_dir) / "hf" / "hub" / "models--microsoft--TRELLIS.2-4B").is_dir()


def environment_present(repo: Path = REPO) -> bool:
    return (repo / ".venv" / "Lib" / "site-packages" / "torch").is_dir() or \
        any((repo / ".venv" / "lib").glob("python3*/site-packages/torch"))


def disk_needs(models_dir: Path, repo: Path = REPO) -> dict[str, float]:
    """GB still needed on each drive: only for the parts not installed yet, plus room for new models."""
    d = SPEC["disk"]
    needs: dict[str, float] = {}

    def add(path: Path, gb: float) -> None:
        drive = _drive(path)
        needs[drive] = needs.get(drive, 0) + gb

    if not weights_present(models_dir):
        add(models_dir, d["weights_gb"])
    if not environment_present(repo):
        add(repo, d["environment_gb"])
    add(repo, d["room_gb"])
    return needs


def read(models_dir: Path | None = None, repo: Path = REPO) -> Reading:
    models_dir = Path(models_dir) if models_dir else repo / "models"
    needs = disk_needs(models_dir, repo)
    free = {}
    for drive in needs:
        root = drive + os.sep if drive.endswith(":") else drive
        try:
            free[drive] = round(shutil.disk_usage(root).free / 1024 ** 3, 1)
        except OSError:
            free[drive] = 0.0
    build = sys.getwindowsversion().build if sys.platform == "win32" else None
    return Reading(system=platform.system(), windows_build=build, cards=gpu.detect(),
                   ram_total_mb=_ram_total_mb(), disk_free_gb=free, needs_gb=needs)


# ---------------------------------------------------------------- the verdict

def _version(text: str) -> tuple[int, ...]:
    out = []
    for part in str(text).split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def tier_for(vram_mb: int) -> dict | None:
    fit = [t for t in SPEC["tiers"] if vram_mb >= t["min_vram_mb"]]
    return max(fit, key=lambda t: t["min_vram_mb"]) if fit else None


def check(r: Reading) -> Verdict:
    problems: list[str] = []
    g, ram, win = SPEC["gpu"], SPEC["ram"], SPEC["windows"]

    if r.system != "Windows" or (r.windows_build or 0) < win["min_build"]:
        now = "Windows 10" if r.system == "Windows" else r.system or "another system"
        problems.append(f"{win['words']} (this PC runs {now})")

    best = max(r.cards, key=lambda c: c.vram_total_mb) if r.cards else None
    tier = None
    if not best:
        problems.append(f"an NVIDIA graphics card with at least {g['min_vram_words']} of memory (none was found)")
    else:
        gb = best.vram_total_mb / 1024
        if best.vram_total_mb < g["min_vram_mb"]:
            problems.append(f"an NVIDIA graphics card with at least {g['min_vram_words']} of memory "
                            f"(the {best.name} has {gb:.0f} GB)")
        else:
            tier = tier_for(best.vram_total_mb)
        if best.driver and _version(best.driver) < _version(g["min_driver"]):
            problems.append(f"{g['min_driver_words']} (this one is {best.driver})")

    if r.ram_total_mb is None or r.ram_total_mb < ram["min_total_mb"]:
        has = f"this PC has {r.ram_total_mb / 1024:.0f} GB" if r.ram_total_mb else "couldn't read how much this PC has"
        problems.append(f"at least {ram['words']} of memory (RAM) ({has})")

    for drive, need in sorted(r.needs_gb.items()):
        free = r.disk_free_gb.get(drive, 0.0)
        if free < need:
            problems.append(f"{need:.0f} GB of free disk space on {drive} ({free:.0f} GB free)")

    ok = not problems
    card = best.name if best else None
    if ok:
        summary = (f"This PC can run E.Mesh: {card} ({best.vram_total_mb / 1024:.0f} GB), "
                   f"{r.ram_total_mb / 1024:.0f} GB RAM. {tier['note']}.")
    else:
        summary = "This PC can't run E.Mesh: it needs " + "; ".join(problems) + "."
    return Verdict(ok=ok, problems=problems, tier=tier if ok else None, card=card, summary=summary)


def check_this_pc(models_dir: Path | None = None) -> Verdict:
    return check(read(models_dir))
