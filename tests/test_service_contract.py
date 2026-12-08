"""E.Mesh against Evani.App's service contract (src/shared/emeshService.ts and src/main/emeshServiceCore.ts there).

Evani.App runs exactly   %SystemRoot%\\System32\\cmd.exe /d /s /c ""<E.Mesh folder>\\emesh.cmd" ctl <verb>"
from E.Mesh's folder, hidden, with a small environment (Windows' own variables, EMESH_* and CUDA_PATH*; no proxy
settings, no HF_TOKEN), and reads the LAST non-empty line of what it prints as JSON (the exit code is not looked at).
Status and Stop are read through a pipe; Start and Install are detached with the answer redirected to a file
(`1>"file" 2>nul`), and that call ends when cmd.exe does, so emesh.cmd must exit while the server it started lives on.
EMESH_PROJECT_ROOTS is a ';'-separated list of folders whose subfolders are projects.

These tests make the same calls on their own port (8955-8959) with the stand-in engine and an outputs folder of
their own. The owner's server on 8931 is never looked at; every process started here is stopped by PID.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from emesh import launcher

REPO = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Evani.App's service is Windows only")

# Evani.App's ENV_KEEP (src/shared/emeshService.ts), with the EMESH_* and CUDA_PATH* patterns.
KEEP = {k.lower() for k in (
    "SystemRoot SystemDrive windir ComSpec PATH PATHEXT TEMP TMP USERPROFILE USERNAME USERDOMAIN HOMEDRIVE HOMEPATH "
    "APPDATA LOCALAPPDATA ProgramData ProgramFiles ProgramFiles(x86) ProgramW6432 CommonProgramFiles "
    "CommonProgramFiles(x86) CommonProgramW6432 PUBLIC ALLUSERSPROFILE COMPUTERNAME OS NUMBER_OF_PROCESSORS "
    "PROCESSOR_ARCHITECTURE PROCESSOR_IDENTIFIER PROCESSOR_LEVEL PROCESSOR_REVISION").split()}
STATES = {"not-installed", "installing", "install-failed", "cant-run", "stopped", "starting", "running", "error"}


def service_env(extra: dict) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k.lower() in KEEP or re.fullmatch(r"EMESH_[A-Z0-9_]+", k, re.I) or re.fullmatch(r"CUDA_PATH(_V\d+_\d+)?", k, re.I)}
    env.update(extra)
    return env


def command(verb: str, tail: str = "") -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return f'{root}\\System32\\cmd.exe /d /s /c ""{REPO}\\emesh.cmd" ctl {verb}{tail}"'


def clean(out: str) -> dict:
    """Evani.App's cleanServiceAnswer: the last non-empty line, JSON object, only known fields with checked types."""
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    assert lines, "the launcher printed nothing"
    last = lines[-1]
    assert last.startswith("{") and len(last) <= 16 * 1024, last[:200]
    raw = json.loads(last)
    assert isinstance(raw, dict)
    assert raw.get("state") in STATES, raw
    assert raw.get("ok") in (True, False)
    for key in ("port", "pid"):
        assert raw.get(key) is None or (isinstance(raw[key], int) and not isinstance(raw[key], bool)), (key, raw)
    assert isinstance(raw.get("message", ""), str)
    assert raw.get("last") is None or isinstance(raw["last"], str)
    if raw.get("install") is not None:
        inst = raw["install"]
        assert isinstance(inst["step"], int) and isinstance(inst["steps"], int) and inst["step"] <= inst["steps"]
        assert isinstance(inst["pct"], (int, float)) and 0 <= inst["pct"] <= 100
        assert isinstance(inst["text"], str) and isinstance(inst["log_tail"], str)
    if "killed" in raw:
        assert all(isinstance(p, int) for p in raw["killed"])
    return raw


def piped(verb: str, env: dict, timeout: float = 60) -> tuple[dict, float]:
    """Status and Stop as Evani.App runs them: a pipe, read until the pipe closes (so no child may hold it open)."""
    t = time.time()
    r = subprocess.run(command(verb), env=env, cwd=str(REPO), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=timeout, creationflags=NO_WINDOW, text=True, encoding="utf-8")
    return clean(r.stdout), time.time() - t


def detached(verb: str, env: dict, out_file: Path, timeout: float = 90) -> tuple[dict, float]:
    """Start and Install: answer redirected to a file; the call ends when cmd.exe does."""
    t = time.time()
    proc = subprocess.Popen(command(verb, f' 1>"{out_file}" 2>nul'), env=env, cwd=str(REPO), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        launcher.kill_tree(proc.pid)
        raise AssertionError(f"ctl {verb} did not end by itself within {timeout} s")
    return clean(out_file.read_text(encoding="utf-8")), time.time() - t


def free_port() -> int:
    for port in range(8955, 8960):
        if not launcher.port_open(port):
            return port
    pytest.skip("no free test port")


@pytest.fixture
def evani(tmp_path):
    """The environment Evani.App gives the command, with E.Mesh pointed at a test port, outputs and two project roots."""
    roots = [tmp_path / "root-a", tmp_path / "root-b"]
    for i, root in enumerate(roots):
        tab = root / f"Project{i}" / ".evani" / "tabs" / "emesh"
        tab.mkdir(parents=True)
    port = free_port()
    env = service_env({"EMESH_PORT": str(port), "EMESH_ENGINE": "mock", "EMESH_OUTPUTS_DIR": str(tmp_path / "out"),
                       "EMESH_PROJECT_ROOTS": ";".join(str(r) for r in roots), "EMESH_COLOUR_MATCH": "0",
                       "EMESH_PROJECT_DIR": str(tmp_path / "home")})
    (tmp_path / "home").mkdir()
    yield env, port, roots, tmp_path
    try:
        piped("stop", env)
    except Exception:  # noqa: BLE001 - a cleanup must never hide the test's own failure
        pass


def test_the_four_verbs_through_cmd_the_way_evani_app_runs_them(evani):
    env, port, roots, tmp = evani
    answer, secs = piped("status", env)
    assert answer["state"] == "stopped" and answer["port"] == port and answer["ok"] is True
    assert secs < 10, secs

    started, secs = detached("start", env, tmp / "start.out")
    assert started["ok"] is True and started["state"] in ("starting", "running"), started
    assert secs < 30, secs  # cmd.exe ended although the server it started lives on
    pid = started["pid"]
    deadline = time.time() + 90
    while time.time() < deadline and launcher.health(port) is None:
        time.sleep(0.3)
    answer, _ = piped("status", env)
    assert answer["state"] == "running" and answer["pid"] == launcher_pid(port)

    again, _ = detached("start", env, tmp / "start2.out")  # never a second server
    assert again["already"] is True and again["state"] == "running"

    # EMESH_PROJECT_ROOTS reached the server: it made its mailbox status in a project of each root.
    deadline = time.time() + 30
    while time.time() < deadline and not all((r / f"Project{i}" / ".evani" / "tabs" / "emesh" / "status.json").exists()
                                              for i, r in enumerate(roots)):
        time.sleep(0.3)
    for i, root in enumerate(roots):
        assert (root / f"Project{i}" / ".evani" / "tabs" / "emesh" / "status.json").exists(), root

    stopped, secs = piped("stop", env)  # the pipe closes: nothing the stop left behind holds it
    assert stopped["state"] == "stopped" and stopped["last"] == "stopped" and stopped["port_free"] is True
    assert secs < 20, secs
    assert not launcher.port_open(port)
    assert pid is None or not launcher.alive(pid) or pid != launcher_pid(port)


def launcher_pid(port: int):
    h = launcher.health(port)
    return h.get("pid") if h else None


def test_install_through_cmd_is_seen_and_stop_ends_it(evani):
    """Install while an install is running says so (no second one), status shows its progress, and `ctl stop` ends the
    install and its whole tree. A stand-in install record points at a process of the test's own."""
    env, port, roots, tmp = evani
    out = tmp / "out" / "service"
    out.mkdir(parents=True)
    child = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)"],
                             creationflags=NO_WINDOW)
    try:
        time.sleep(1.0)
        tree = launcher.descendants(child.pid)
        assert tree, "the stand-in install has a child"
        (out / "install.json").write_text(json.dumps({
            "state": "installing", "pid": child.pid, "created": launcher.created(child.pid), "step": 4,
            "text": "Installing the Python packages", "at": time.time()}), encoding="utf-8")
        status, _ = piped("status", env)
        assert status["state"] == "installing" and status["install"]["step"] == 4
        assert status["install"]["steps"] == len(launcher.INSTALL_STEPS) and 0 < status["install"]["pct"] < 100
        assert status["install"]["text"] == "Installing the Python packages"
        again, _ = detached("install", env, tmp / "install.out")
        assert again["state"] == "installing" and again["already"] is True
        stopped, _ = piped("stop", env)
        assert child.pid in stopped["killed"] and all(p in stopped["killed"] for p in tree)
        assert not launcher.alive(child.pid) and not any(launcher.alive(p) for p in tree)
        assert stopped["state"] != "installing"
        after, _ = piped("status", env)
        assert after["state"] in ("install-failed", "stopped")
    finally:
        if child.poll() is None:
            launcher.kill_tree(child.pid)


def test_project_roots_follow_evani_apps_list(monkeypatch, tmp_path):
    from emesh import config
    a, b = tmp_path / "A", tmp_path / "B"
    monkeypatch.setenv("EMESH_PROJECT_ROOTS", f'{a};"{b}"; ;{str(a).upper()};{tmp_path / "C"}')
    assert config.load().project_roots == [a, b, tmp_path / "C"]  # quotes and blanks go, a folder named twice counts once
    monkeypatch.delenv("EMESH_PROJECT_ROOTS")
    monkeypatch.setattr(config, "read_local", lambda: {})
    assert config.load().project_roots == [config.REPO.parent]  # unset: as before, E.Mesh's own parent folder
    monkeypatch.setattr(config, "read_local", lambda: {"project_roots": f"{a};{b}"})
    assert config.load().project_roots == [a, b]  # the settings file still works
    assert config.project_roots([str(a), str(b)]) == [a, b]


def test_the_models_of_every_root_are_found(monkeypatch, tmp_path):
    """Two roots, a project in each with a saved model under .evani/tabs/emesh/models: the bridge indexes both."""
    from emesh import config
    from emesh.jobs import JobStore
    from emesh.tab_bridge import TabBridge
    roots = []
    for name in ("One", "Two"):
        root = tmp_path / f"root-{name}"
        model = root / f"Proj{name}" / ".evani" / "tabs" / "emesh" / "models" / f"m-{name}"
        model.mkdir(parents=True)
        (model / "job.json").write_text(json.dumps({"id": f"m-{name}", "name": name, "state": "done", "files": {"glb": "model.glb"}}), encoding="utf-8")
        (model / "model.glb").write_bytes(b"glTF")
        roots.append(root)
    monkeypatch.setenv("EMESH_PROJECT_ROOTS", ";".join(str(r) for r in roots))
    monkeypatch.setenv("EMESH_OUTPUTS_DIR", str(tmp_path / "out"))
    settings = config.load()
    bridge = TabBridge(JobStore(settings.jobs_dir), None, settings.project_roots, lambda: {})
    bridge.scan_projects()
    assert sorted(p.name for p in bridge.projects.values()) == ["ProjOne", "ProjTwo"]
    assert sorted(bridge.store.models) == ["m-One", "m-Two"]  # the saved models of both show


def test_status_needs_nothing_but_the_small_environment(evani):
    """Without the proxy, HF_TOKEN or anything of Evani.App's own: status still answers from cmd.exe."""
    env, port, roots, tmp = evani
    assert not any(k.upper() in ("HF_TOKEN", "HTTPS_PROXY", "HTTP_PROXY") for k in env)
    answer, _ = piped("status", env)
    assert answer["state"] == "stopped" and "download" in answer
