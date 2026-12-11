"""E.Mesh launcher: install, start, stop and status for the local server, with no terminal.

    emesh ctl status | start | stop | install        (emesh.cmd runs this with whichever Python the PC has)

Each call prints one line of JSON (the last line of its output) and returns quickly: start and install hand
their work to a hidden, detached process and are then followed with status. Evani.App's E.Mesh tab calls these
four verbs and nothing else (see docs/server-control.md); the launcher itself can only ever start the E.Mesh
server (python -m emesh.server) or E.Mesh's own setup, never a command it is given.

States: not-installed, installing, install-failed, cant-run, stopped, starting, running, error.
Stop ends the whole process tree at once (taskkill /T /F, then any survivor by PID): the server, its TRELLIS.2
worker on the graphics card, Blender and any converter, so the port and the card's memory are free again.

Standard library only: it runs before setup has made the Python environment.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

if __package__ in (None, ""):  # run as a file (emesh.cmd ctl): make "emesh" importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "emesh"

from emesh import config, pins  # noqa: E402

REPO = config.REPO
VENV_PY = REPO / ".venv" / "Scripts" / "python.exe"
START_TIMEOUT = 300          # seconds a starting server may take before it counts as stuck
STOP_WAIT = 6.0              # seconds stop waits for the processes to go and the port to come free
ENGINES = ("trellis2", "mock")
WIN = os.name == "nt"
NO_WINDOW = 0x08000000
NEW_GROUP = 0x00000200
BREAKAWAY = 0x01000000
INSTALL_STEPS = [            # (share of the bar, words): what setup does, in order
    (2, "Checking this PC"),
    (6, "Getting Python"),
    (4, "Getting the TRELLIS.2 code"),
    (30, "Installing the Python packages"),
    (45, "Downloading the model weights"),
    (10, "Getting Blender for rigging"),
    (3, "Checking everything works"),
]
DOWNLOAD_WORDS = "about 30 GB to download (18 GB model weights, 12 GB Python packages and tools); needs 35 GB free"


# ---------------------------------------------------------------------------- files
def state_dir(settings: config.Settings | None = None) -> Path:
    return (settings or config.load()).outputs_dir / "service"


def server_file(settings: config.Settings) -> Path:
    """What a running server wrote about itself, one per port (a test server never hides the real one)."""
    return state_dir(settings) / f"server-{settings.port}.json"


def launcher_file(settings: config.Settings) -> Path:
    """What the launcher last did for this port: starting, or stopped (and how: stopped or crashed)."""
    return state_dir(settings) / f"launcher-{settings.port}.json"


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # a reader has it open for a moment (Windows)
            time.sleep(0.05)
    os.replace(tmp, path)


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def installed(settings: config.Settings | None = None) -> bool:
    return VENV_PY.exists() and bool(config.read_local().get("setup_done"))


# ---------------------------------------------------------------------------- processes (Windows: ctypes)
if WIN:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _PE32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _QUERY = 0x1000      # PROCESS_QUERY_LIMITED_INFORMATION
    _TERMINATE = 0x0001
    _STILL_ACTIVE = 259


def processes() -> list[tuple[int, int, str]]:
    """Every process on the PC as (pid, parent pid, exe name)."""
    if not WIN:
        out = []
        for d in Path("/proc").glob("[0-9]*"):
            try:
                stat = (d / "stat").read_text().rsplit(")", 1)[1].split()
                out.append((int(d.name), int(stat[1]), (d / "comm").read_text().strip()))
            except (OSError, IndexError, ValueError):
                continue
        return out
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    out = []
    try:
        entry = _PE32()
        entry.dwSize = ctypes.sizeof(_PE32)
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return out


def created(pid: int) -> float | None:
    """When a process started (a number that tells a reused PID apart), or None when it isn't there."""
    if not pid:
        return None
    if not WIN:
        try:
            return float(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        except (OSError, IndexError, ValueError):
            return None
    h = _k32.OpenProcess(_QUERY, False, int(pid))
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return None
        t = [wintypes.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return float((t[0].dwHighDateTime << 32) | t[0].dwLowDateTime)
    finally:
        _k32.CloseHandle(h)


def alive(pid: int | None, born: float | None = None) -> bool:
    c = created(pid or 0)
    return c is not None and (born is None or abs(c - born) < 1)


def descendants(pid: int, table: list[tuple[int, int, str]] | None = None) -> list[int]:
    """The process's children, their children and so on (deepest last)."""
    table = processes() if table is None else table
    kids: dict[int, list[int]] = {}
    for p, parent, _ in table:
        if p != parent:
            kids.setdefault(parent, []).append(p)
    out, todo, seen = [], [pid], {pid}
    while todo:
        for child in kids.get(todo.pop(0), []):
            if child not in seen:
                seen.add(child)
                out.append(child)
                todo.append(child)
    return out


def _terminate(pid: int) -> None:
    if not WIN:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
        return
    h = _k32.OpenProcess(_TERMINATE | _QUERY, False, int(pid))
    if h:
        try:
            _k32.TerminateProcess(h, 1)
        finally:
            _k32.CloseHandle(h)


def kill_tree(pid: int, include_root: bool = True, wait: float = STOP_WAIT) -> list[int]:
    """Ends a process and everything it started, at once. Returns the PIDs that were running.

    taskkill /T /F ends the tree as Windows knows it; every process seen in the tree beforehand is then
    ended by PID too, so a child whose parent died first (and so left the tree) is not missed."""
    table = processes()
    tree = descendants(pid, table)
    born = {p: created(p) for p in tree + [pid]}
    if WIN and include_root:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=15, check=False)
    for p in reversed(tree):
        if alive(p, born[p]):
            _terminate(p)
    if include_root and alive(pid, born[pid]):
        _terminate(pid)
    targets = tree + ([pid] if include_root else [])
    until = time.time() + wait
    while time.time() < until and any(alive(p, born[p]) for p in targets):
        time.sleep(0.05)
    return [p for p in targets if born[p] is not None]


# ---------------------------------------------------------------------------- the server
def health(port: int, timeout: float = 1.5, probe: bool = True) -> dict | None:
    # Windows takes about 2 s to refuse a closed local port, so look at the port first (0.25 s at most).
    if probe and not port_open(port):
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data if isinstance(data, dict) and "engine" in data else None
    except (OSError, ValueError):
        return None


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        return s.connect_ex(("127.0.0.1", port)) == 0


def server_record(settings: config.Settings) -> dict:
    """What the running server wrote about itself (server.json), if that server is still alive."""
    rec = _read(server_file(settings))
    return rec if rec and alive(rec.get("pid"), rec.get("created")) else {}


def write_server_record(settings: config.Settings, port: int) -> None:
    """Called by the server as it starts: lets stop and status find it, however it was started."""
    _write(server_file(settings),
           {"pid": os.getpid(), "created": created(os.getpid()), "port": port, "at": time.time()})


def clear_server_record(settings: config.Settings) -> None:
    rec = _read(server_file(settings))
    if rec.get("pid") == os.getpid():
        _unlink(server_file(settings))


def mark_stopped(settings: config.Settings, how: str = "stopped", port: int | None = None) -> None:
    _write(launcher_file(settings), {"state": "stopped", "how": how, "at": time.time(),
                                                   "port": port or settings.port})


# ---------------------------------------------------------------------------- verbs
def _settings(port: int | None) -> config.Settings:
    s = config.load()
    if port:
        s.port = int(port)
    return s


def _tail(path: Path, lines: int = 6) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4000))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    return "\n".join(rows[-lines:])[-800:]


def install_state(settings: config.Settings) -> dict:
    rec = _read(state_dir(settings) / "install.json")
    if rec.get("state") == "installing" and not alive(rec.get("pid"), rec.get("created")):
        rec.update(state="install-failed", message="The install stopped before it finished. Try it again.")
        _write(state_dir(settings) / "install.json", rec)
    return rec


def status(port: int | None = None) -> dict:
    s = _settings(port)
    base = {"ok": True, "port": s.port, "pid": None, "last": None, "install": None,
            "download": DOWNLOAD_WORDS}
    inst = install_state(s)
    if inst.get("state") == "installing":
        return {**base, "state": "installing", "pid": inst.get("pid"), "install": _install_view(inst, s),
                "message": inst.get("text") or "Installing E.Mesh"}
    opened = port_open(s.port)
    h = health(s.port, probe=False) if opened else None
    if h:
        return {**base, "state": "running", "pid": h.get("pid"), "busy": bool(h.get("busy")),
                "message": "E.Mesh is running"}
    if not installed(s):
        st = inst.get("state")
        if st in ("install-failed", "cant-run"):
            return {**base, "state": st, "install": _install_view(inst, s), "message": inst.get("message", "")}
        return {**base, "state": "not-installed", "message": "E.Mesh is not installed on this PC yet."}
    lr = _read(launcher_file(s))
    if lr.get("state") == "stopping" and alive(lr.get("pid"), lr.get("created")):
        # A stop is ending it right now (a second or two): to the tab that is already stopped.
        return {**base, "state": "stopped", "last": "stopped", "message": "E.Mesh is stopping."}
    if lr.get("state") == "starting" and lr.get("port") == s.port and alive(lr.get("pid"), lr.get("created")):
        if time.time() - lr.get("at", 0) < START_TIMEOUT:
            return {**base, "state": "starting", "pid": lr["pid"], "message": "E.Mesh is starting"}
        return {**base, "state": "error", "pid": lr["pid"],
                "message": "E.Mesh started but did not answer. Stop it and start it again."}
    if opened:
        rec = server_record(s)
        if rec.get("port") == s.port:  # E.Mesh itself, still loading or not answering
            return {**base, "state": "starting", "pid": rec["pid"], "message": "E.Mesh is starting"}
        return {**base, "state": "error",
                "message": f"Another program is using E.Mesh's port {s.port}, so E.Mesh can't start."}
    # Not running. Did it stop, or crash? A server that died leaves its server.json (a clean exit removes it).
    rec = _read(server_file(s))
    starting_died = lr.get("state") == "starting" and lr.get("port") == s.port
    if (rec and rec.get("port") == s.port) or starting_died:
        log = _tail(s.outputs_dir / "logs" / "server.log", 4)
        mark_stopped(s, "crashed", s.port)
        _unlink(server_file(s))
        lr = _read(launcher_file(s))
        lr["log_tail"] = log
        _write(launcher_file(s), lr)
    # last: how it last ended, "stopped" (someone pressed Stop or closed it) or "crashed"; null when not known.
    last = lr.get("how") if lr.get("state") == "stopped" and lr.get("how") in ("stopped", "crashed") else None
    msg = "E.Mesh stopped unexpectedly." if last == "crashed" else (
        "E.Mesh was stopped." if last else "E.Mesh is not running.")
    out = {**base, "state": "stopped", "last": last, "message": msg}
    if last == "crashed" and lr.get("log_tail"):
        out["log_tail"] = lr["log_tail"]
    return out


def _spawn(cmd: list[str], log: Path, env: dict | None = None) -> subprocess.Popen:
    """A hidden process that outlives this call (it leaves Evani.App's job object when it may)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    out = open(log, "a", encoding="utf-8", errors="replace")
    out.write(f"\n===== {time.ctime()}: {' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd))} =====\n")
    out.flush()
    kw = dict(cwd=str(REPO), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env, close_fds=True)
    try:
        if WIN:
            try:
                return subprocess.Popen(cmd, creationflags=NO_WINDOW | NEW_GROUP | BREAKAWAY, **kw)
            except OSError:  # the job we run in does not allow breaking away
                return subprocess.Popen(cmd, creationflags=NO_WINDOW | NEW_GROUP, **kw)
        return subprocess.Popen(cmd, start_new_session=True, **kw)
    finally:
        out.close()


def start(port: int | None = None, engine: str | None = None, wait: float = 0) -> dict:
    """Starts the E.Mesh server, unless one is already running or starting. Never starts a second one."""
    s = _settings(port)
    now = status(s.port)
    if now["state"] in ("running", "starting"):
        return {**now, "already": True}
    if now["state"] != "stopped":
        return {**now, "ok": False}
    lr = _read(launcher_file(s))
    if lr.get("state") == "stopping" and alive(lr.get("pid"), lr.get("created")):
        return {**now, "ok": False, "message": "E.Mesh is still stopping. Press Start again in a moment."}
    if engine is not None and engine not in ENGINES:
        return {**now, "ok": False, "message": "Unknown engine."}
    cmd = [str(VENV_PY), "-m", "emesh.server", "--port", str(s.port)]
    if engine:
        cmd += ["--engine", engine]
    env = os.environ.copy()
    env.update(PYTHONPATH=str(REPO / "backend"), PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    proc = _spawn(cmd, s.outputs_dir / "logs" / "server.log", env)
    _write(launcher_file(s), {"state": "starting", "pid": proc.pid, "created": created(proc.pid),
                                            "port": s.port, "at": time.time()})
    until = time.time() + wait
    while time.time() < until and proc.poll() is None and not health(s.port, 0.5):
        time.sleep(0.25)
    return status(s.port)


def stop(port: int | None = None) -> dict:
    """Stops the E.Mesh server on this port at once, with everything it started (jobs are cancelled)."""
    s = _settings(port)
    t0 = time.time()
    roots: list[int] = []
    h = health(s.port, 1.0)
    if h and h.get("pid"):
        roots.append(int(h["pid"]))
    rec = server_record(s)
    if rec.get("port") == s.port:
        roots.append(int(rec["pid"]))
    lr = _read(launcher_file(s))
    if lr.get("port") == s.port and lr.get("state") == "starting" and alive(lr.get("pid"), lr.get("created")):
        roots.append(int(lr["pid"]))
    if roots:  # a status check made while this runs must not take the stop for a crash
        _write(launcher_file(s), {"state": "stopping", "pid": os.getpid(), "created": created(os.getpid()),
                                  "port": s.port, "at": time.time()})
    killed: list[int] = []
    for pid in dict.fromkeys(roots):
        if alive(pid):
            killed += kill_tree(pid)
    # Stop also ends an install that is running (its downloads and pip with it); installing again carries on.
    inst = _read(state_dir(s) / "install.json")
    if inst.get("state") == "installing" and alive(inst.get("pid"), inst.get("created")):
        killed += kill_tree(int(inst["pid"]))
        inst.update(state="install-failed", message="The install was stopped. Install again to carry on where it stopped.",
                    at=time.time())
        _write(state_dir(s) / "install.json", inst)
    until = time.time() + STOP_WAIT
    while time.time() < until and port_open(s.port):
        time.sleep(0.05)
    free = not port_open(s.port)
    if roots:
        mark_stopped(s, "stopped", s.port)
    if not alive(rec.get("pid")):
        _unlink(server_file(s))
    out = status(s.port)
    out.update(killed=killed, port_free=free, seconds=round(time.time() - t0, 2))
    if not free:
        out.update(ok=False, message=f"Something is still using port {s.port}.")
    return out


# ---------------------------------------------------------------------------- install
def _install_view(rec: dict, settings: config.Settings) -> dict:
    step = int(rec.get("step", 0))
    total = sum(w for w, _ in INSTALL_STEPS)
    done = sum(w for w, _ in INSTALL_STEPS[:max(0, step - 1)])
    pct = 100 if rec.get("state") == "done" else round(100 * done / total)
    return {"step": step, "steps": len(INSTALL_STEPS), "pct": pct, "text": rec.get("text", ""),
            "log_tail": _tail(state_dir(settings) / "install.log", 3)}


def install(port: int | None = None, worker: list[str] | None = None) -> dict:
    """Starts installing E.Mesh in a hidden process (setup/setup.py does the work); follow it with status."""
    s = _settings(port)
    now = status(s.port)
    if now["state"] == "installing":
        return {**now, "already": True}
    if now["state"] in ("running", "starting"):
        return {**now, "ok": False, "message": "Stop E.Mesh before installing it again."}
    if now["state"] == "stopped" and installed(s):
        # Already installed (an E.Mesh folder Evani.App has just taken up, or a second click): nothing to do, Start is next.
        return {**now, "already": True, "message": "E.Mesh is already installed. Click Start to use it."}
    cmd = worker or [sys.executable, str(Path(__file__).resolve()), "_install"]
    log = state_dir(s) / "install.log"
    _unlink(log)
    proc = _spawn(cmd, log)
    _write(state_dir(s) / "install.json", {"state": "installing", "pid": proc.pid, "created": created(proc.pid),
                                           "step": 1, "text": INSTALL_STEPS[0][1], "at": time.time()})
    return status(s.port)


def _find_python311(version: str = "3.11") -> list[str] | None:
    """A Python 3.11 (3.12 on the AMD path) on PATH: only when E.Mesh's pinned uv can't be had (uv's own Python is
    preferred)."""
    if f"{sys.version_info[0]}.{sys.version_info[1]}" == version:
        return [sys.executable]
    try:
        r = subprocess.run(["py", f"-{version}", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True,
                           timeout=120, creationflags=NO_WINDOW if WIN else 0)
        if r.returncode == 0 and r.stdout.strip():
            return [r.stdout.strip().splitlines()[-1]]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _get_uv(dest: Path | None = None, url: str = pins.UV_URL, zip_sha256: str = pins.UV_ZIP_SHA256,
            exe_sha256: str = pins.UV_EXE_SHA256) -> Path:
    """The pinned uv in vendor/uv. A uv.exe already there is used only when its SHA-256 is the pinned one; otherwise the
    pinned release zip is downloaded into a new, empty folder, its SHA-256 checked before it is opened (a mismatch raises
    pins.HashMismatch and nothing is unpacked), and its uv.exe checked again before it is copied into place."""
    folder = dest or (REPO / "vendor" / "uv")
    uv = folder / "uv.exe"
    if uv.is_file() and pins.sha256_file(uv) == exe_sha256:
        return uv
    import shutil
    import tempfile
    work = Path(tempfile.mkdtemp(prefix="emesh-uv-"))
    try:
        zpath = pins.fetch(url, work / "download" / "uv.zip", zip_sha256, say=lambda s: print(s, flush=True))
        unpacked = work / "unpacked"
        with zipfile.ZipFile(zpath) as z:
            z.extractall(unpacked)
        found = next(iter(sorted(unpacked.rglob("uv.exe"))), None)
        if found is None:
            raise pins.HashMismatch("The uv download held no uv.exe; nothing from it was run.")
        pins.check_file(found, exe_sha256, "The uv.exe in the uv download")
        folder.mkdir(parents=True, exist_ok=True)
        for exe in found.parent.glob("*.exe"):
            shutil.copyfile(exe, folder / exe.name)
        return uv
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _install_worker() -> int:
    """The hidden install process: hardware check, Python 3.11 and the .venv, then setup.py with its steps."""
    s = config.load()
    rec_path = state_dir(s) / "install.json"
    rec = _read(rec_path)

    def step(n: int, extra: str = "") -> None:
        rec.update(step=n, text=INSTALL_STEPS[n - 1][1] + extra, at=time.time())
        _write(rec_path, rec)
        print(f"[install] step {n}/{len(INSTALL_STEPS)}: {rec['text']}", flush=True)

    def finish(state: str, message: str, code: int) -> int:
        rec.update(state=state, message=message, at=time.time())
        _write(rec_path, rec)
        print(f"[install] {state}: {message}", flush=True)
        return code

    try:
        step(1)
        from emesh import hardware
        verdict = hardware.check(hardware.read(s.models_dir))
        print(verdict.message(), flush=True)
        if not verdict.ok:
            return finish("cant-run", verdict.message(), 3)
        step(2, f" {verdict.python}")
        # Python 3.11 (3.12 on the AMD path: AMD's PyTorch is built for it) from E.Mesh's pinned uv (checked before
        # use); a Python on PATH only when uv can't be downloaded.
        pyver = verdict.python
        uv: Path | None = None
        try:
            uv = _get_uv()
        except OSError as e:
            print(f"[install] uv could not be downloaded ({e}); trying a Python {pyver} on this PC.", flush=True)
        if not VENV_PY.exists():
            if uv:
                subprocess.run([str(uv), "venv", "--python", pyver, "--managed-python", str(REPO / ".venv")], check=True,
                               creationflags=NO_WINDOW if WIN else 0)
            else:
                py = _find_python311(pyver)
                if not py:
                    return finish("install-failed", f"E.Mesh could not get Python {pyver}. Check the internet connection "
                                  "and try again.", 1)
                subprocess.run(py + ["-m", "venv", str(REPO / ".venv")], check=True, creationflags=NO_WINDOW if WIN else 0)
        env = os.environ.copy()
        if uv:
            env["EMESH_UV"] = str(uv)
        env.update(PYTHONPATH=str(REPO / "backend"), PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        proc = subprocess.Popen([str(VENV_PY), "-u", str(REPO / "setup" / "setup.py")], cwd=str(REPO), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW if WIN else 0)
        assert proc.stdout
        for line in proc.stdout:
            print(line.rstrip(), flush=True)
            if line.startswith("@@step "):  # setup.py's own step markers: "@@step <n> <words>"
                try:
                    step(int(line.split()[1]))
                except (ValueError, IndexError):
                    pass
        code = proc.wait()
        if code == 3:
            return finish("cant-run", "This PC can't run E.Mesh.", 3)
        if code != 0 or not installed(s):
            return finish("install-failed", "The install did not finish. Try again; it carries on where it stopped.", 1)
        return finish("done", "E.Mesh is installed.", 0)
    except Exception as e:  # noqa: BLE001 - every failure must reach the tab as words
        return finish("install-failed", f"The install did not finish: {str(e)[:200]}", 1)


# ---------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E.Mesh launcher")
    ap.add_argument("verb", choices=["status", "start", "stop", "install", "_install"])
    ap.add_argument("--port", type=int, help="for tests: another port than the configured one")
    ap.add_argument("--engine", choices=ENGINES, help="for tests: the mock engine")
    ap.add_argument("--wait", type=float, default=0, help="start: wait up to this many seconds for the health check")
    args = ap.parse_args(argv)
    if args.verb == "_install":
        return _install_worker()
    try:
        if args.verb == "status":
            out = status(args.port)
        elif args.verb == "start":
            out = start(args.port, args.engine, args.wait)
        elif args.verb == "stop":
            out = stop(args.port)
        else:
            out = install(args.port)
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "state": "error", "message": f"The E.Mesh launcher failed: {str(e)[:200]}"}
    print(json.dumps(out), flush=True)
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
