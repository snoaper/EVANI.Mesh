"""Test harness for the E.Mesh tab: serves the tab's page with a stand-in Evani bridge (fake-evani.js) over a
fake project folder, so the tab's file mailbox can be driven end to end in a hidden browser.

python tests/tab_harness/serve.py <project folder> <port>
(EMESH_HARNESS_BUNDLE=<file> serves another build of emesh.js, e.g. an older one for a before picture.)

Endpoints the stand-in bridge uses (each mirrors one evani.* call, with the same limits on paths):
  GET  /proj/<path>?as=text|base64|dataUrl   evani.files.read
  GET  /proj/<path>?offset=N[&length=N][&version=V]   evani.files.read(path, {offset, length, version}): a part of at most
                                             8 MB as {size, base64, offset, length, version, done}; a version that no longer
                                             matches the file answers {"changed": true} (the bridge rejects with reason "changed")
  GET  /list?path=<folder>                   evani.files.list
  POST /copy   {"from", "to"}                evani.files.copy (only into .evani/tabs/emesh/, never over a file)
  POST /gen    {"prompt"}                    evani.images.generate (copies the test picture into generated-images/)
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PROJECT = Path(sys.argv[1]).resolve()
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8941
STATIC = {"/": HERE / "index.html", "/index.html": HERE / "index.html", "/fake-evani.js": HERE / "fake-evani.js",
          "/emesh.js": Path(os.environ.get("EMESH_HARNESS_BUNDLE") or REPO / "web" / "dist" / "emesh.js"), "/style.css": REPO / "web" / "style.css"}
GENERATED = []
PART_LIMIT = 8 * 1024 * 1024  # Evani.App's cap for one read
# Evani.App's custom tab frame policy (customTabCsp), except connect-src: the stand-in bridge reaches this server
# with fetch(), where the real tab has 'none'. 'self' still refuses fetch(blob:), as the tab does, so a page that
# reads its own blob: addresses with fetch() (three.js' default for GLB textures) breaks here the same way.
TAB_CSP = "; ".join([
    "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
    "font-src 'self' data:", "media-src 'self' data: blob:", "connect-src 'self'", "worker-src 'none'", "object-src 'none'",
])


def inside(rel: str) -> Path:
    p = (PROJECT / rel).resolve()
    p.relative_to(PROJECT)
    if any(part in (".git",) for part in p.parts):
        raise ValueError("refused")
    return p


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("cache-control", "no-store")
        if ctype.startswith("text/html"):
            self.send_header("content-security-policy", TAB_CSP)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in STATIC:
            f = STATIC[u.path]
            return self.send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "text/plain")
        try:
            if u.path.startswith("/proj/"):
                p = inside(unquote(u.path[6:]))
                if not p.is_file():  # Evani rejects the call; answered 200 so the browser logs no failed load
                    return self.send(200, {"error": "not found", "missing": True})
                q = parse_qs(u.query)
                as_ = q.get("as", ["text"])[0]
                if "offset" in q:
                    st = p.stat()
                    version = f"{st.st_mtime_ns}-{st.st_size}"
                    if q.get("version", [version])[0] != version:
                        return self.send(200, {"changed": True, "error": "the file changed", "missing": True})
                    offset = int(q["offset"][0])
                    length = min(int(q.get("length", [PART_LIMIT])[0]), PART_LIMIT)
                    with p.open("rb") as fh:
                        fh.seek(offset)
                        piece = fh.read(length)
                    return self.send(200, {"path": unquote(u.path[6:]), "size": st.st_size, "base64": base64.b64encode(piece).decode(),
                                           "offset": offset, "length": len(piece), "version": version,
                                           "done": offset + len(piece) >= st.st_size})
                data = p.read_bytes()
                out = {"path": unquote(u.path[6:]), "size": len(data), "mime": mimetypes.guess_type(p.name)[0]}
                if as_ == "text":
                    out["text"] = data.decode("utf-8")
                elif as_ == "base64":
                    if len(data) > 8 * 1024 * 1024:
                        return self.send(413, {"error": "over 8 MB"})
                    out["base64"] = base64.b64encode(data).decode()
                else:
                    out["dataUrl"] = f"data:{out['mime'] or 'application/octet-stream'};base64," + base64.b64encode(data).decode()
                return self.send(200, out)
            if u.path == "/list":
                rel = parse_qs(u.query).get("path", [""])[0]
                p = inside(rel)
                if not p.is_dir():
                    return self.send(200, {"error": "no folder", "missing": True})
                entries = [{"name": c.name, "type": "folder" if c.is_dir() else "file", "size": c.stat().st_size if c.is_file() else 0}
                           for c in sorted(p.iterdir())]
                return self.send(200, {"path": rel, "entries": entries})
        except (ValueError, OSError) as e:
            return self.send(400, {"error": str(e)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        try:
            if u.path == "/copy":
                to = body["to"]
                if not to.startswith(".evani/tabs/emesh/") or ".." in to:
                    return self.send(400, {"error": "copies go only into .evani/tabs/emesh/"})
                src, dst = inside(body["from"]), inside(to)
                if dst.exists():
                    return self.send(409, {"error": "exists"})
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                return self.send(200, {"path": to, "size": dst.stat().st_size})
            if u.path.startswith("/service/"):
                # Evani.App's launcher hook (evani.service.*): runs exactly `emesh.cmd ctl <verb>`, one of four verbs,
                # nothing from the page. EMESH_HARNESS_SERVICE_ARGS adds the test's own port and the mock engine.
                verb = u.path.rsplit("/", 1)[1]
                if verb not in ("status", "start", "stop", "install"):
                    return self.send(400, {"error": "unknown verb"})
                extra = os.environ.get("EMESH_HARNESS_SERVICE_ARGS", "").split()
                if verb in ("status", "stop", "install"):
                    extra = [a for i, a in enumerate(extra) if a != "--engine" and (i == 0 or extra[i - 1] != "--engine")]
                # One verbatim command line (as Node's windowsVerbatimArguments): cmd /s strips the outer quotes. As in
                # Evani.App: a small environment (Windows' own variables and EMESH_*), status and stop through a pipe,
                # start and install detached with the answer redirected to a file; the call ends when cmd.exe does, and
                # the answer is the last non-empty line, as JSON (the exit code is not looked at).
                keep = {k.lower() for k in ("SystemRoot SystemDrive windir ComSpec PATH PATHEXT TEMP TMP USERPROFILE USERNAME "
                                            "USERDOMAIN HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA ProgramData ProgramFiles "
                                            "ProgramFiles(x86) ProgramW6432 CommonProgramFiles PUBLIC ALLUSERSPROFILE "
                                            "COMPUTERNAME OS NUMBER_OF_PROCESSORS").split()}
                env = {k: v for k, v in os.environ.items()
                       if k.lower() in keep or k.upper().startswith("EMESH_") or k.upper().startswith("CUDA_PATH")}
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                line = f'cmd.exe /d /s /c ""{REPO / "emesh.cmd"}" ctl {verb} {" ".join(extra)}'
                if verb in ("start", "install"):
                    out = HERE.parent.parent / ".evani" / "tmp" / f"service-{verb}-{time.time_ns()}.out"
                    out.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(f'{line} 1>"{out}" 2>nul"', cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, creationflags=flags)
                    text = out.read_text(encoding="utf-8", errors="replace")
                    out.unlink(missing_ok=True)
                else:
                    text = subprocess.run(f'{line}"', cwd=str(REPO), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                          text=True, timeout=60, creationflags=flags).stdout
                lines = [x.strip() for x in text.splitlines() if x.strip()]
                try:
                    return self.send(200, json.loads(lines[-1]))
                except (IndexError, ValueError):
                    return self.send(200, {"error": {"code": -32016, "message": "E.Mesh's launcher gave no answer Evani.App could read."}})
            if u.path == "/gen":
                out = PROJECT / "generated-images"
                out.mkdir(exist_ok=True)
                name = f"img-{int(time.time() * 1000)}.png"
                shutil.copyfile(REPO / "tests" / "data" / "figure.png", out / name)
                GENERATED.append(body.get("prompt", ""))
                (HERE.parent.parent / ".evani" / "tmp").mkdir(parents=True, exist_ok=True)
                return self.send(200, {"path": f"generated-images/{name}", "size": (out / name).stat().st_size})
        except (ValueError, OSError, KeyError) as e:
            return self.send(400, {"error": str(e)})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    PROJECT.mkdir(parents=True, exist_ok=True)
    print(f"tab harness on http://127.0.0.1:{PORT}/ for {PROJECT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
