"""Standard-library launcher and loopback client used by the CLI and the Codex tools."""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, config

ROOT = config.PLUGIN
APP = ROOT / "evani.py"


def prepare_runtime():
    """uv installs binary distributions from the lock into a content-addressed, private venv."""
    stamp = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()[:16]
    base = config.data_home() / "python" / stamp
    python = base / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if python.is_file() and (base / ".complete").is_file():
        return python
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("Install uv using https://docs.astral.sh/uv/getting-started/installation/ and put it on PATH.")
    env = os.environ.copy()
    env["UV_PROJECT_ENVIRONMENT"] = str(base)
    env.pop("VIRTUAL_ENV", None)
    args = [uv, "sync", "--frozen", "--no-build", "--no-dev", "--python", "3.12", "--no-install-project"]
    proc = subprocess.run(args, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", timeout=600, creationflags=config.NO_WINDOW)
    if proc.returncode or not python.exists():
        raise RuntimeError("Could not install Evani Mesh's Python libraries. " + proc.stdout[-1300:])
    (base / ".complete").touch()
    return python


@contextlib.contextmanager
def lock(name, seconds=120):
    home = config.data_home()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = home / (name + ".lock")
    end = time.monotonic() + seconds
    with file.open("a+b") as f:
        if os.name == "nt":
            import msvcrt
            if f.tell() == 0:
                f.write(b"0")
                f.flush()
            f.seek(0)
            acquire = lambda: msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                acquire()
                break
            except OSError:
                if time.monotonic() >= end:
                    raise RuntimeError(f"Another Evani Mesh {name} is still running.")
                time.sleep(.2)
        yield


def multipart(fields, uploads):
    """Send only the chosen local inputs. Paths are never passed to the HTTP server."""
    boundary = "mesh-" + secrets.token_hex(18)
    pieces = []
    for key, value in fields.items():
        pieces.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    for key, filename in uploads:
        path = Path(filename).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"Use an absolute path to an existing file: {filename}")
        ext = path.suffix.lower()
        allowed = {".glb"} if key == "model" else {".jpg", ".jpeg", ".png", ".webp"}
        if ext not in allowed:
            raise ValueError("Expected a GLB." if key == "model" else "Expected a PNG, JPEG or WebP.")
        limit = (128 if key == "model" else 25) * 1024**2
        if path.stat().st_size > limit:
            raise ValueError(f"File too large. Limit is {limit // 1024**2} MiB.")
        field = "views" if key == "views" else "file"
        pieces.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                       f'filename="asset{ext}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode())
        with path.open("rb") as f:
            contents = f.read(limit + 1)
        if len(contents) > limit:
            raise ValueError("Input grew during upload.")
        pieces.extend((contents, b"\r\n"))
    pieces.append(f"--{boundary}--\r\n".encode())
    return b"".join(pieces), "multipart/form-data; boundary=" + boundary


def request(record, path, body=None, uploads=None, *, timeout=30, stop=False):
    if not path.startswith("/api/"):
        raise ValueError("Unknown API route")
    conn = http.client.HTTPConnection("127.0.0.1", int(record["port"]), timeout=timeout)
    headers = {"X-Evani-Mesh": "1"}
    if stop:
        headers["X-Evani-Admin"] = record["secret"]
    if uploads:
        data, headers["Content-Type"] = multipart(body, uploads)
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    else:
        data = None
    try:
        conn.request("GET" if data is None else "POST", path, data, headers)
        res = conn.getresponse()
        payload = res.read(32 * 1024**2)
        if res.status != 200:
            try:
                error = json.loads(payload)
                raise RuntimeError(str(error.get("error", error.get("detail", "Request failed")))[:500])
            except (ValueError, AttributeError):
                raise RuntimeError(f"Evani Mesh returned HTTP {res.status}.")
        return json.loads(payload)
    finally:
        conn.close()


def running():
    record = config.read_json(config.data_home() / "server.json")
    if type(record.get("port")) is not int or not 1 <= record["port"] <= 65535 or not record.get("instance"):
        return None
    try:
        status = request(record, "/api/health", timeout=12)
        if status["app"] == "Evani Mesh" and status["instance"] == record["instance"]:
            return record
    except (OSError, RuntimeError, http.client.HTTPException, ValueError, KeyError, TypeError):
        pass
    return None


def app_url(record, model_id=None):
    if model_id and not re.fullmatch(r"[a-z0-9-]{1,60}", model_id):
        raise ValueError("Invalid model ID.")
    return f'http://127.0.0.1:{record["port"]}/app/' + (f"#model={model_id}" if model_id else "")


def ensure():
    if record := running():
        return record
    with lock("startup"):
        if record := running():
            return record
        python = prepare_runtime()
        log = config.data_home() / "logs/server.log"
        log.parent.mkdir(exist_ok=True, parents=True)
        env = os.environ.copy()
        if len(sys.argv)>1 and sys.argv[1]=="mcp":
            env["EVANI_MESH_CODEX"]="1"
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="4")
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        with log.open("ab") as f:
            proc = subprocess.Popen([str(python), "-I", "-B", "-u", str(APP), "_serve"], cwd=ROOT,
                                    env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=f, close_fds=True,
                                    start_new_session=os.name != "nt", creationflags=flags)
        end = time.monotonic() + 90
        while time.monotonic() < end and proc.poll() is None:
            if record := running():
                return record
            time.sleep(.25)
        if proc.poll() is None:
            raise RuntimeError(f"The workspace is still starting. Check status and {log}.")
        raise RuntimeError(f"Evani Mesh stopped at startup. See {log}.")


def status():
    record = running()
    s = config.load()
    summary = {"app": "Evani Mesh", "version": __version__, "running": bool(record),
               "engines": s.available(), "blender": s.blender.is_file(), "home": str(s.home)}
    if record:
        health = request(record, "/api/health")
        health.pop("instance", None)
        summary.update(**health, url=app_url(record))
    return summary


def stop():
    record = running()
    if not record:
        return {"stopped": True}
    request(record, "/api/shutdown", {}, stop=True)
    for _ in range(50):
        if not running():
            return {"stopped": True}
        time.sleep(.15)
    raise RuntimeError("The workspace has not yet stopped.")


def save_file(mid: str, key: str, target: str) -> dict:
    """Copy a completed local artefact to a new file without overwriting user work."""
    from .jobs import read_job
    if not re.fullmatch(r"[a-z0-9-]{1,60}", mid):
        raise ValueError("Invalid model ID.")
    jobs = config.load().jobs_dir.resolve()
    folder = (jobs / mid).resolve()
    if folder.parent != jobs:
        raise ValueError("Invalid model folder.")
    m = read_job(folder)
    if m.state in ("running", "queued"):
        raise ValueError("Wait until this model has finished.")
    if key not in m.files:
        raise ValueError(f"No {key} yet. Available files: {', '.join(m.files)}")
    src = (folder / m.files[key]).resolve()
    if src.suffix.lower() not in {".glb", ".fbx", ".zip", ".html", ".json", ".png", ".ply"} or not src.is_file():
        raise ValueError("No matching output.")
    dest = Path(target).expanduser()
    if not dest.is_absolute() or dest.suffix.lower() != src.suffix.lower():
        raise ValueError(f"Supply an absolute destination filename ending in {src.suffix}.")
    if os.name == "nt" and (dest.is_reserved() or ":" in str(dest)[2:]):
        raise ValueError("Unsupported Windows destination.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as inp, dest.open("xb") as out:
        shutil.copyfileobj(inp, out)
    with dest.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {"path": str(dest), "bytes": dest.stat().st_size, "sha256": digest}
