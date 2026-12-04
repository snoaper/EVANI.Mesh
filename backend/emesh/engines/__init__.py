"""Image-to-3D engines. Each takes a picture (and optionally more pictures of the same object from other
angles, `views`) and writes a textured model.glb into a folder."""
from __future__ import annotations

from typing import Callable, Protocol

ProgressFn = Callable[[float, str], None]


class Cancelled(Exception):
    """The job was cancelled while it ran."""


class Engine(Protocol):
    name: str

    def generate(self, image: str, out_dir: str, settings: dict, progress: ProgressFn,
                 views: list[str] | None = None) -> dict: ...

    def cancel(self) -> None: ...

    def shutdown(self) -> None: ...

    def status(self) -> dict: ...


def make(name: str, settings) -> Engine:
    if name == "trellis2":
        from .trellis2 import Trellis2Engine
        return Trellis2Engine(settings)
    if name == "mock":
        from .mock import MockEngine
        return MockEngine()
    raise ValueError(f"No engine called {name!r}")
