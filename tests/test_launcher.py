"""The launcher (backend/emesh/launcher.py): status, start, stop and install, on its own ports and folders.

Servers here run the stand-in engine on ports 8955-8959 with their own outputs folder; the owner's server on 8931 is
never looked at or touched. Every process a test starts is stopped by PID.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from emesh import config, launcher

REPO = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
windows = pytest.mark.skipif(os.name != "nt", reason="Windows process tree")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An outputs folder and project roots of the test's own (the launcher and the servers it starts read them)."""
    project = tmp_path / "projects" / "Workshop"
    project.mkdir(parents=True)
    (project / "notes.txt").write_text("a file for the tab's requests\n", encoding="utf-8")
    monkeypatch.setenv("EMESH_OUTPUTS_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("EMESH_PROJECT_ROOTS", str(tmp_path / "projects"))
    monkeypatch.setenv("EMESH_PROJECT_DIR", str(project))
    monkeypatch.setenv("EMESH_COLOUR_MATCH", "0")
    return project


def _free_port(start: int) -> int:
    for port in range(start, start + 5):
        if not launcher.port_open(port):
            return port
    pytest.skip("no free test port")


def _wait(fn, seconds: float, what: str):
    until = time.time() + seconds
    while time.time() < until:
        value = fn()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
def server(home):
    """A stand-in E.Mesh server started by the launcher, stopped (by PID) at the end whatever happens."""
    port = _free_port(8955)
    out = launcher.start(port, engine="mock", wait=60)
    assert out["state"] == "running", out
    yield port, out
    launcher.stop(port)


def test_status_says_not_installed_on_a_fresh_pc(home, monkeypatch):
    monkeypatch.setattr(launcher, "VENV_PY", home / "no-venv" / "python.exe")
    out = launcher.status(_free_port(8955))
    assert out["state"] == "not-installed"
    assert "30 GB" in out["download"]
    started = launcher.start(_free_port(8955))
    assert started["ok"] is False and started["state"] == "not-installed"


def test_status_is_quick_when_stopped(home):
    t = time.time()
    out = launcher.status(_free_port(8955))
    assert out["state"] == "stopped" and out["last"] is None
    assert time.time() - t < 1.5


@windows
def test_start_runs_once_and_stop_ends_it_at_once(server):
    port, first = server
    pid = first["pid"]
    again = launcher.start(port, engine="mock")
    assert again["already"] is True and again["pid"] == pid  # never a second server
    t = time.time()
    out = launcher.stop(port)
    assert time.time() - t < 10
    assert out["state"] == "stopped" and out["last"] == "stopped"
    assert pid in out["killed"] and out["port_free"] is True
    assert not launcher.alive(pid)
    assert not launcher.port_open(port)
    assert launcher.status(port)["last"] == "stopped"


@windows
def test_a_server_started_by_hand_is_found(home):
    """emesh.cmd's own way of starting (python -m emesh.server) is seen as running, and start won't add another."""
    port = _free_port(8955)
    env = {**os.environ, "PYTHONPATH": str(REPO / "backend"), "PYTHONUTF8": "1"}
    proc = subprocess.Popen([str(launcher.VENV_PY), "-m", "emesh.server", "--engine", "mock", "--port", str(port)],
                            cwd=str(REPO), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=NO_WINDOW)
    try:
        _wait(lambda: launcher.health(port), 60, "the hand-started server")
        out = launcher.start(port, engine="mock")
        assert out["already"] is True and out["state"] == "running"
        stopped = launcher.stop(port)
        assert stopped["port_free"] and stopped["state"] == "stopped"
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            launcher.kill_tree(proc.pid)


@windows
def test_a_crash_is_told_apart_from_a_stop(server):
    port, first = server
    rec = launcher.server_record(launcher._settings(port))
    launcher._terminate(rec["pid"])  # not the launcher's stop: as if the server crashed
    _wait(lambda: not launcher.port_open(port), 10, "the port to close")
    out = launcher.status(port)
    assert out["state"] == "stopped" and out["last"] == "crashed"
    assert out["message"] == "E.Mesh stopped unexpectedly."


@windows
def test_kill_tree_ends_children_and_grandchildren():
    """The GPU worker, Blender and the converter are the server's children (and theirs): none may outlive Stop."""
    code = ("import subprocess, sys, time\n"
            "depth = int(sys.argv[1])\n"
            "if depth: subprocess.Popen([sys.executable, '-c', sys.argv[2], str(depth - 1), sys.argv[2]])\n"
            "time.sleep(120)\n")
    root = subprocess.Popen([sys.executable, "-c", code, "3", code], creationflags=NO_WINDOW)
    try:
        tree = _wait(lambda: (lambda d: d if len(d) >= 3 else None)(launcher.descendants(root.pid)), 30, "three levels")
        killed = launcher.kill_tree(root.pid)
        assert set(tree) <= set(killed) and root.pid in killed
        assert not any(launcher.alive(p) for p in tree + [root.pid])
    finally:
        if root.poll() is None:
            root.kill()


@windows
def test_stop_through_the_tab_mailbox_ends_the_server(server, home):
    """Without Evani.App's launcher hook the tab asks the server itself: a 'stop' request file."""
    port, first = server
    pid = launcher.health(port)["pid"]
    req = home / ".evani" / "tabs" / "emesh" / "requests"
    req.mkdir(parents=True, exist_ok=True)
    _wait(lambda: (home / ".evani/tabs/emesh/status.json").exists(), 20, "the server to see the project")
    shutil.copyfile(home / "notes.txt", req / "rstop1~stop.txt")
    _wait(lambda: not launcher.alive(pid), 20, "the server to end itself")
    status = json.loads((home / ".evani/tabs/emesh/status.json").read_text(encoding="utf-8"))
    assert status["server"]["state"] == "stopped" and status["server"]["stopped_at"] > 0
    assert status["requests"]["rstop1"]["ok"] is True
    _wait(lambda: not launcher.port_open(port), 10, "the port to close")
    assert launcher.status(port)["last"] == "stopped"


def test_shutdown_needs_its_header(home, monkeypatch):
    from fastapi.testclient import TestClient

    from emesh import server as srv
    app = srv.create_app(config.load(), "mock", bridge=False)
    asked = []
    monkeypatch.setattr(app.state.emesh, "stop_server", lambda *a: asked.append(1))
    with TestClient(app) as client:
        assert client.post("/api/shutdown").status_code == 403  # another web page can't stop it
        r = client.post("/api/shutdown", headers={"X-EMesh": "stop"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert client.get("/api/health").json()["pid"] == os.getpid()
    assert asked == [1]


def test_a_port_held_by_another_program_is_an_error(home):
    """Another web server on E.Mesh's port: told apart from E.Mesh, and nothing is started over it."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.end_headers()

        def log_message(self, *a):
            pass

    port = _free_port(8955)
    other = ThreadingHTTPServer(("127.0.0.1", port), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        out = launcher.status(port)
        assert out["state"] == "error" and str(port) in out["message"]
        started = launcher.start(port, engine="mock")
        assert started["ok"] is False and started["state"] == "error"
        assert not launcher._read(launcher.launcher_file(launcher._settings(port)))  # nothing was started
    finally:
        other.shutdown()
        other.server_close()


def test_install_on_an_installed_folder_changes_nothing(home, monkeypatch):
    """Install on an E.Mesh that is already set up (Evani.App has just taken up an E.Mesh folder already on this PC, or a
    second click): no setup run, the answer is stopped with already, so the tab's next card is Start."""
    monkeypatch.setattr(launcher, "installed", lambda s=None: True)
    ran = []
    monkeypatch.setattr(launcher, "_spawn", lambda *a, **k: ran.append(a))
    port = _free_port(8955)
    out = launcher.install(port)
    assert out["state"] == "stopped" and out["already"] is True and out["ok"] is True
    assert "Start" in out["message"]
    assert ran == [] and not (launcher.state_dir() / "install.json").exists()


def test_install_runs_hidden_reports_its_step_and_stop_ends_it(home, monkeypatch):
    monkeypatch.setattr(launcher, "installed", lambda s=None: False)  # this PC may already be set up
    port = _free_port(8955)
    out = launcher.install(port, worker=[sys.executable, "-c", "import time; time.sleep(60)"])
    assert out["state"] == "installing"
    assert out["install"]["step"] == 1 and out["install"]["steps"] == len(launcher.INSTALL_STEPS)
    assert launcher.install(port)["already"] is True
    pid = json.loads((launcher.state_dir() / "install.json").read_text())["pid"]
    stopped = launcher.stop(port)
    assert pid in stopped["killed"] and not launcher.alive(pid)
    after = launcher.status(port)
    assert after["state"] in ("install-failed", "stopped")  # stopped when this PC is already set up
    assert json.loads((launcher.state_dir() / "install.json").read_text())["state"] == "install-failed"


def test_install_progress_follows_the_steps(home):
    s = config.load()
    rec = {"state": "installing", "step": 5, "text": "Downloading the model weights"}
    view = launcher._install_view(rec, s)
    assert view["text"] == "Downloading the model weights"
    assert 0 < view["pct"] < 100
    assert launcher._install_view({**rec, "step": 6}, s)["pct"] > view["pct"]
    assert launcher._install_view({"state": "done", "step": 7}, s)["pct"] == 100


def test_setup_marks_every_install_step():
    text = (REPO / "setup" / "setup.py").read_text(encoding="utf-8")
    for n in range(3, len(launcher.INSTALL_STEPS) + 1):
        assert f"mark({n})" in text


def test_the_command_line_prints_one_json_line(home):
    r = subprocess.run([sys.executable, str(REPO / "backend" / "emesh" / "launcher.py"), "status", "--port",
                        str(_free_port(8955))], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    assert r.returncode == 0
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["state"] in ("stopped", "not-installed")


def test_the_launcher_only_knows_four_verbs():
    for bad in (["run", "calc.exe"], ["start", "--engine", "calc"], ["status", "&", "calc"]):
        r = subprocess.run([sys.executable, str(REPO / "backend" / "emesh" / "launcher.py"), *bad],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        assert r.returncode == 2, bad  # argparse refuses it; nothing runs


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_tab_states_with_faked_answers():
    r = subprocess.run(["node", str(REPO / "tests" / "server_control_state.mjs")], capture_output=True, text=True,
                       timeout=60, cwd=REPO, creationflags=NO_WINDOW)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout and r.stdout.count("ok ") >= 12


@windows
@pytest.mark.gpu
def test_stop_frees_the_graphics_card(home):
    """A child holding 1 GB on the graphics card (as the TRELLIS.2 worker does) under a server-like parent: after
    kill_tree no process of the tree is left in nvidia-smi and the card's memory is back. Run with -m gpu."""
    def smi(*query: str) -> list[str]:
        r = subprocess.run(["nvidia-smi", *query, "--format=csv,noheader,nounits"], capture_output=True, text=True,
                           timeout=30, creationflags=NO_WINDOW)
        return [line.strip() for line in r.stdout.strip().splitlines() if line.strip()]

    def on_card() -> set[int]:  # Windows gives no per-process memory, but it does list the processes
        return {int(line.split(",")[0]) for line in smi("--query-compute-apps=pid,used_memory")}

    def used_mb() -> int:
        return int(smi("--query-gpu=memory.used")[0].split(",")[0])

    worker = ("import torch, time\n"
              "x = torch.empty(256 * 1024 * 1024, dtype=torch.float32, device='cuda')\n"
              "x.fill_(1); torch.cuda.synchronize(); print('ready', flush=True); time.sleep(300)\n")
    parent = ("import subprocess, sys, time\n"
              "subprocess.Popen([sys.executable, '-c', sys.argv[1]]); time.sleep(300)\n")
    root = subprocess.Popen([str(launcher.VENV_PY), "-c", parent, worker], creationflags=NO_WINDOW)
    try:
        tree = _wait(lambda: (lambda d: d if any(p in on_card() for p in d) else None)(launcher.descendants(root.pid)),
                     120, "the worker on the graphics card")
        time.sleep(1)
        peak = used_mb()
        t = time.time()
        killed = launcher.kill_tree(root.pid)
        assert time.time() - t < 8
        assert set(tree) <= set(killed)
        _wait(lambda: not any(p in on_card() for p in tree + [root.pid]), 10, "the card to let go")
        freed = peak - _wait(lambda: (lambda u: u if peak - u >= 900 else None)(used_mb()), 10, "1 GB back on the card")
        print(f"freed {freed} MB of the card in {time.time() - t:.1f} s")
    finally:
        if root.poll() is None:
            launcher.kill_tree(root.pid)
