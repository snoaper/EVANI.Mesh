"""Can this PC run E.Mesh? One check, used by setup (before anything is installed), by the server at start
and, through the same numbers in hardware_spec.json, by the tab page.

Standard library only: setup runs it with whatever Python the PC has, before the .venv exists.

  read(models_dir, repo)  what this PC reports (Windows build, graphics cards of any maker, RAM, free disk)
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
    cards: list[gpu.GpuInfo]             # every card, any maker (nvidia-smi, then the registry, then WMI); empty: none seen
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
    # One entry per need (keys in SPEC["label_order"]): {"ok": True/False/None (not checked), "detail": plain words
    # about this PC}. The tab's requirements table shows these beside each need's label.
    checks: dict[str, dict] = field(default_factory=dict)
    # Added December 2026 (tab 0.5.6): the need is any graphics card with enough memory; making new 3D models still
    # needs an NVIDIA one (TRELLIS.2 is CUDA-only). makes_models is False on a PC that passes with another maker's card.
    vendor: str | None = None
    makes_models: bool = False
    note: str = ""
    # Added December 2026: how this PC makes models: "cuda" (an NVIDIA card), "rocm" (a card on AMD's list,
    # hardware_spec.json gpu.amd: the AMD path) or None (it doesn't).
    backend: str | None = None

    @property
    def python(self) -> str:
        """The Python version this PC's install uses: 3.12 on the AMD path (AMD's PyTorch wheels), 3.11 otherwise."""
        return str(SPEC["gpu"].get("amd", {}).get("python", "3.12")) if self.backend == "rocm" else "3.11"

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
    checks: dict[str, dict] = {}
    g, ram, win = SPEC["gpu"], SPEC["ram"], SPEC["windows"]

    def note(key: str, ok: bool | None, detail: str) -> None:
        checks[key] = {"ok": ok, "detail": detail}

    is_win11 = r.system == "Windows" and (r.windows_build or 0) >= win["min_build"]
    now = ("Windows 11" if is_win11 else "Windows 10") if r.system == "Windows" else r.system or "another system"
    if not is_win11:
        problems.append(f"{win['words']} (this PC runs {now})")
    note("windows", is_win11, f"this PC runs {now}")

    best = gpu.best_card(r.cards, g["min_vram_mb"])
    tier = None
    need = g.get("words") or f"a graphics card with at least {g['min_vram_words']} of memory"
    if not best:
        problems.append(f"{need} (none was found)")
        note("gpu", False, "none was found")
        note("driver", None, "no NVIDIA card to check")
        checks["driver"]["applies"] = False
    else:
        gb = best.vram_total_mb / 1024
        if best.vram_capped:
            # Only WMI saw it, and WMI stops counting at 4 GB: the card may well have enough. Not a shortfall here;
            # setup's model choice (nvidia-smi) has the last word before anything big is downloaded.
            note("gpu", None, f"the {best.name} has 4 GB or more (Windows couldn't say exactly)")
        elif best.vram_total_mb < g["min_vram_mb"]:
            problems.append(f"{need} (the {best.name} has {gb:.0f} GB)")
            note("gpu", False, f"the {best.name} has {gb:.0f} GB")
        else:
            note("gpu", True, f"the {best.name} has {gb:.0f} GB")
        amd_path = gpu.amd_fits(best, g["min_vram_mb"])
        if amd_path:
            # AMD's own driver isn't read: Windows records its version in another numbering than Adrenalin's.
            note("driver", None, f"not checked: needs {g['amd']['driver_words']}")
            checks["driver"]["applies"] = False
        elif not best.is_nvidia:
            note("driver", None, "only for NVIDIA cards")
            checks["driver"]["applies"] = False
        elif best.driver and _version(best.driver) < _version(g["min_driver"]):
            problems.append(f"{g['min_driver_words']} (this one is {best.driver})")
            note("driver", False, f"this one is {best.driver}")
        else:
            note("driver", True if best.driver else None,
                 f"this one is {best.driver}" if best.driver else "couldn't read the driver version")
        if best.is_nvidia and not best.vram_capped and best.vram_total_mb >= g["min_vram_mb"]:
            tier = tier_for(best.vram_total_mb)
        elif amd_path:  # every listed card has 8 GB or more: WMI's capped figure gets the smallest tier
            tier = tier_for(g["min_vram_mb"] if best.vram_capped else best.vram_total_mb)

    if r.ram_total_mb is None or r.ram_total_mb < ram["min_total_mb"]:
        has = f"this PC has {r.ram_total_mb / 1024:.0f} GB" if r.ram_total_mb else "couldn't read how much this PC has"
        problems.append(f"at least {ram['words']} of memory (RAM) ({has})")
        note("ram", False, has)
    else:
        note("ram", True, f"this PC has {r.ram_total_mb / 1024:.0f} GB")

    short = []
    for drive, need in sorted(r.needs_gb.items()):
        free = r.disk_free_gb.get(drive, 0.0)
        if free < need:
            problems.append(f"{need:.0f} GB of free disk space on {drive} ({free:.0f} GB free)")
            short.append(f"{drive} needs {need:.0f} GB and has {free:.0f} GB free")
    if short:
        note("disk", False, "; ".join(short))
    else:
        note("disk", True, "; ".join(f"{d} has {r.disk_free_gb.get(d, 0.0):.0f} GB free" for d in sorted(r.needs_gb))
             or "enough room")

    ok = not problems
    card = best.name if best else None
    makes = bool(ok and tier)
    maker_note = "" if makes or not best or best.is_nvidia else g.get("make_note", "")
    backend = ("cuda" if best.is_nvidia else "rocm") if makes and best else None
    if ok:
        how = (f"{tier['note']}." if tier else maker_note
               or "Setup reads the graphics card's exact memory before it downloads anything.")
        size = "8 GB or more" if backend == "rocm" and best.vram_capped else f"{best.vram_total_mb / 1024:.0f} GB"
        if backend == "rocm":
            how = f"{how} On the AMD path (PyTorch for ROCm); it needs {g['amd']['driver_words']}."
        summary = f"This PC can run E.Mesh: {card} ({size}), {r.ram_total_mb / 1024:.0f} GB RAM. {how}"
    else:
        summary = "This PC can't run E.Mesh: it needs " + "; ".join(problems) + "."
    return Verdict(ok=ok, problems=problems, tier=tier if ok else None, card=card, summary=summary, checks=checks,
                   vendor=best.vendor if best else None, makes_models=makes, note=maker_note, backend=backend)


def check_this_pc(models_dir: Path | None = None) -> Verdict:
    return check(read(models_dir))
