"""Graphics card check and model choice. Standard library only (setup uses it before packages exist)."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass

# TRELLIS.2-4B in its low-memory mode keeps one stage on the card at a time; with fp16 weights the
# biggest stage needs about 6 GB. Cards from 8 GB run it; from 16 GB the higher-detail cascade is the default.
MIN_VRAM_MB = 7_500
HIGH_VRAM_MB = 15_500


@dataclass
class GpuInfo:
    name: str
    vram_total_mb: int
    vram_used_mb: int
    driver: str

    @property
    def vram_free_mb(self) -> int:
        return max(0, self.vram_total_mb - self.vram_used_mb)


@dataclass
class EngineChoice:
    engine: str            # "trellis2" or "none"
    quality_default: str   # "fast" | "standard" | "high"
    low_vram: bool
    reason: str

    def as_dict(self) -> dict:
        return asdict(self)


def detect() -> list[GpuInfo]:
    """Every NVIDIA card nvidia-smi reports (empty when there is none or no driver)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_nvidia_smi(out)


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


def choose(cards: list[GpuInfo]) -> EngineChoice:
    """The best image-to-3D model that fits the biggest NVIDIA card."""
    if not cards:
        return EngineChoice("none", "standard", True,
                            "No NVIDIA graphics card found: E.Mesh needs one with at least 8 GB of memory.")
    best = max(cards, key=lambda c: c.vram_total_mb)
    gb = best.vram_total_mb / 1024
    if best.vram_total_mb < MIN_VRAM_MB:
        return EngineChoice("none", "standard", True,
                            f"{best.name} has {gb:.1f} GB; TRELLIS.2 needs at least 8 GB of graphics memory.")
    if best.vram_total_mb < HIGH_VRAM_MB:
        return EngineChoice("trellis2", "standard", True,
                            f"{best.name} ({gb:.1f} GB): TRELLIS.2-4B in low-memory mode (one stage on the card at a time).")
    return EngineChoice("trellis2", "high", best.vram_total_mb < 23_000,
                        f"{best.name} ({gb:.1f} GB): TRELLIS.2-4B, high-detail cascade by default.")


def summary() -> dict:
    cards = detect()
    choice = choose(cards)
    return {"cards": [asdict(c) | {"vram_free_mb": c.vram_free_mb} for c in cards], "choice": choice.as_dict()}
