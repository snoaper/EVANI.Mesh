"""The tab's viewer keeps textures under the Evani tab's frame rules (no fetch at all): a still and a rigged
model each show their base-colour texture. Runs tests/tab_textures.mjs in a hidden, muted Chrome."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")


@pytest.mark.skipif(not shutil.which("node") or not CHROME.exists() or not (REPO / "node_modules" / "three").exists(),
                    reason="needs Node.js, Chrome and npm install")
def test_still_and_rigged_models_keep_their_textures_in_the_tab():
    r = subprocess.run(["node", str(REPO / "tests" / "tab_textures.mjs")], capture_output=True, text=True, timeout=180,
                       cwd=REPO, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout and r.stdout.count("ok ") == 3
