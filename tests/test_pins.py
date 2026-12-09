"""Every download setup makes is pinned and checked before use (backend/emesh/pins.py, setup/get-uv.ps1, setup/locks).

A wrong file must be refused before it is unpacked, installed or run: for uv (emesh.cmd's PowerShell and the launcher's
Python), the dinov3 / RMBG-2.0 zips, RTMPose and Blender. The files are served by a small local web server in the
test's own folder; nothing reaches the internet and the owner's own models, vendor and settings are never touched.
"""
from __future__ import annotations

import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from emesh import config, launcher, pins

REPO = Path(__file__).resolve().parents[1]
GET_UV = REPO / "setup" / "get-uv.ps1"
LOCKS = REPO / "setup" / "locks"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REAL_ZIPFILE = zipfile.ZipFile  # make_zip still works while no_unzip blocks opening zips


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with REAL_ZIPFILE(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def served(tmp_path):
    """A local web server for the files put in its dict: url(name) gives each one's address."""
    files: dict[str, bytes] = {}
    hits: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            name = self.path.lstrip("/")
            hits.append(name)
            body = files.get(name)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    port = httpd.server_address[1]

    class Served:
        def __init__(self):
            self.files, self.hits = files, hits

        def url(self, name: str) -> str:
            return f"http://127.0.0.1:{port}/{name}"

    yield Served()
    httpd.shutdown()


@pytest.fixture
def no_unzip(monkeypatch):
    """Any attempt to open a zip fails the test: a refused download must never be opened."""
    def boom(*a, **k):
        raise AssertionError("a zip was opened although its hash did not match")
    monkeypatch.setattr(zipfile, "ZipFile", boom)


@pytest.fixture
def setup_mod(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path / "emesh.local.json")
    spec = importlib.util.spec_from_file_location("emesh_setup_pins_test", REPO / "setup" / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def settings_in(tmp_path: Path) -> config.Settings:
    return config.Settings(models_dir=tmp_path / "models", outputs_dir=tmp_path / "out", port=8959, project_roots=[],
                           blender=tmp_path / "vendor" / "blender" / "blender.exe", vendor_dir=tmp_path / "vendor")


# ------------------------------------------------------------------ the pins themselves

def test_every_pin_is_a_full_sha256_or_commit():
    hexes = [pins.UV_ZIP_SHA256, pins.UV_EXE_SHA256, pins.RTMPOSE_SHA256, pins.BLENDER_SHA256,
             *(m["sha256"] for m in pins.EXTRA_MODELS.values()), *pins.TRELLIS2_WHEELS.values()]
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hexes)
    assert all(re.fullmatch(r"[0-9a-f]{40}", r) for r in pins.HF_REVISIONS.values())
    assert config.TRELLIS2_HF_REPO in pins.HF_REVISIONS
    assert "latest" not in pins.UV_URL and pins.UV_VERSION in pins.UV_URL
    for m in pins.EXTRA_MODELS.values():  # one hash for both mirrors
        assert len(m["urls"]) == 2 and {u.split("/")[2] for u in m["urls"]} == {"github.com", "sourceforge.net"}


def test_get_uv_ps1_carries_the_same_pins_as_pins_py():
    text = GET_UV.read_text(encoding="utf-8")
    defaults = dict(re.findall(r"\[string\]\$(\w+) = '([^']*)'", text))
    assert defaults["Url"] == pins.UV_URL
    assert defaults["ZipSha256"] == pins.UV_ZIP_SHA256
    assert defaults["ExeSha256"] == pins.UV_EXE_SHA256


def test_nothing_downloads_an_unpinned_uv():
    for f in (REPO / "emesh.cmd", REPO / "backend" / "emesh" / "launcher.py", REPO / "setup" / "setup.py"):
        text = f.read_text(encoding="utf-8")
        assert "releases/latest" not in text, f
        assert "Invoke-WebRequest" not in text and "urlretrieve" not in text, f
    cmd = (REPO / "emesh.cmd").read_text(encoding="utf-8")
    assert "get-uv.ps1" in cmd and "--managed-python" in cmd


# ------------------------------------------------------------------ uv: emesh.cmd's PowerShell

def run_get_uv(dest: Path, *args: str) -> subprocess.CompletedProcess:
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "& ([scriptblock]::Create([IO.File]::ReadAllText($env:EMESH_GETUV))) " + " ".join(args)]
    env = {**os.environ, "EMESH_GETUV": str(GET_UV), "EMESH_ROOT": str(dest.parent)}
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120, creationflags=NO_WINDOW)


def test_get_uv_refuses_a_wrong_zip_before_unpacking(served, tmp_path):
    served.files["uv.zip"] = make_zip({"uv-x86_64/uv.exe": b"not the pinned uv"})
    dest = tmp_path / "vendor" / "uv"
    r = run_get_uv(dest, f"-Dest '{dest}'", f"-Url '{served.url('uv.zip')}'")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "refused the uv download" in r.stdout and "Nothing from it was unpacked" in r.stdout
    assert served.hits == ["uv.zip"]
    assert not dest.exists()  # nothing unpacked, nothing placed


def test_get_uv_takes_a_matching_zip_and_checks_its_exe(served, tmp_path):
    exe = b"pretend uv.exe"
    served.files["uv.zip"] = data = make_zip({"uv-x86_64/uv.exe": exe, "uv-x86_64/uvx.exe": b"x"})
    dest = tmp_path / "vendor" / "uv"
    common = [f"-Dest '{dest}'", f"-Url '{served.url('uv.zip')}'", f"-ZipSha256 {sha(data)}"]
    r = run_get_uv(dest, *common, f"-ExeSha256 {'0' * 64}")  # the zip matches but its uv.exe does not
    assert r.returncode == 1 and "its uv.exe is not the pinned one" in r.stdout
    assert not (dest / "uv.exe").exists()
    r = run_get_uv(dest, *common, f"-ExeSha256 {sha(exe)}")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (dest / "uv.exe").read_bytes() == exe and (dest / "uvx.exe").exists()
    # A uv.exe already in place is trusted only with the pinned hash.
    assert run_get_uv(dest, f"-Dest '{dest}'", f"-ExeSha256 {sha(exe)}", "-CheckOnly").returncode == 0
    assert run_get_uv(dest, f"-Dest '{dest}'", "-CheckOnly").returncode == 1


# ------------------------------------------------------------------ uv: the launcher's install path

def test_launcher_refuses_a_wrong_uv_zip_before_unpacking(served, tmp_path, no_unzip):
    served.files["uv.zip"] = make_zip({"uv.exe": b"not the pinned uv"})
    dest = tmp_path / "uv"
    with pytest.raises(pins.HashMismatch):
        launcher._get_uv(dest, url=served.url("uv.zip"))
    assert not (dest / "uv.exe").exists()


def test_launcher_takes_a_matching_uv_and_rechecks_the_exe(served, tmp_path):
    exe = b"pretend uv.exe"
    served.files["uv.zip"] = data = make_zip({"uv-x/uv.exe": exe})
    dest = tmp_path / "uv"
    with pytest.raises(pins.HashMismatch):
        launcher._get_uv(dest, url=served.url("uv.zip"), zip_sha256=sha(data), exe_sha256="0" * 64)
    assert not (dest / "uv.exe").exists()
    assert launcher._get_uv(dest, url=served.url("uv.zip"), zip_sha256=sha(data), exe_sha256=sha(exe)).read_bytes() == exe
    # A uv.exe with another hash already in place is replaced by the pinned download, never used.
    (dest / "uv.exe").write_bytes(b"tampered")
    assert launcher._get_uv(dest, url=served.url("uv.zip"), zip_sha256=sha(data), exe_sha256=sha(exe)).read_bytes() == exe


# ------------------------------------------------------------------ dinov3 / RMBG-2.0 and RTMPose

def test_a_wrong_model_zip_is_refused_on_both_mirrors_before_unpacking(setup_mod, served, tmp_path, monkeypatch,
                                                                       no_unzip):
    served.files["gh/RMBG-2.0.zip"] = make_zip({"RMBG-2.0/model.safetensors": b"x", "RMBG-2.0/birefnet.py": b"evil"})
    served.files["sf/RMBG-2.0.zip"] = served.files["gh/RMBG-2.0.zip"]
    monkeypatch.setattr(setup_mod, "EXTRA_MODELS", {"RMBG-2.0": {
        "sha256": pins.EXTRA_MODELS["RMBG-2.0"]["sha256"],
        "urls": [served.url("gh/RMBG-2.0.zip"), served.url("sf/RMBG-2.0.zip")]}})
    s = settings_in(tmp_path)
    with pytest.raises(SystemExit) as e:
        setup_mod.step_extra_models(s)
    assert "Refused RMBG-2.0.zip" in str(e.value) and "SHA-256" in str(e.value)
    assert served.hits == ["gh/RMBG-2.0.zip", "sf/RMBG-2.0.zip"]
    assert [p.name for p in s.extra_models_dir.iterdir()] == []  # no zip, no .part, nothing unpacked


def test_a_matching_model_zip_is_unpacked(setup_mod, served, tmp_path, monkeypatch):
    served.files["dinov3.zip"] = data = make_zip({"dinov3/model.safetensors": b"weights"})
    monkeypatch.setattr(setup_mod, "EXTRA_MODELS", {"dinov3": {"sha256": sha(data),
                                                              "urls": [served.url("missing.zip"), served.url("dinov3.zip")]}})
    s = settings_in(tmp_path)
    setup_mod.step_extra_models(s)
    assert (s.extra_models_dir / "dinov3" / "model.safetensors").read_bytes() == b"weights"
    assert not (s.extra_models_dir / "dinov3.zip").exists()


def test_a_wrong_rtmpose_zip_is_refused_before_unpacking(setup_mod, served, tmp_path, monkeypatch, no_unzip):
    served.files["rtmpose.zip"] = make_zip({"x/end2end.onnx": b"not the pinned model"})
    monkeypatch.setattr(setup_mod, "RTMPOSE_URL", served.url("rtmpose.zip"))
    s = settings_in(tmp_path)
    with pytest.raises(SystemExit) as e:
        setup_mod.step_pose_model(s)
    assert "Refused the RTMPose download" in str(e.value)
    assert list((s.models_dir / "rtmpose").iterdir()) == []


def test_a_matching_rtmpose_zip_is_unpacked(setup_mod, served, tmp_path, monkeypatch):
    served.files["rtmpose.zip"] = data = make_zip({"v/onnx/end2end.onnx": b"model"})
    monkeypatch.setattr(setup_mod, "RTMPOSE_URL", served.url("rtmpose.zip"))
    monkeypatch.setattr(pins, "RTMPOSE_SHA256", sha(data))
    s = settings_in(tmp_path)
    setup_mod.step_pose_model(s)
    assert list((s.models_dir / "rtmpose").glob("**/end2end.onnx"))


def test_a_wrong_blender_zip_is_refused_and_a_stale_one_is_not_reused(setup_mod, served, tmp_path, monkeypatch,
                                                                     no_unzip):
    served.files["blender.zip"] = make_zip({"blender-x/blender.exe": b"x"})
    monkeypatch.setattr(config, "BLENDER_URL", served.url("blender.zip"))
    s = settings_in(tmp_path)
    s.vendor_dir.mkdir(parents=True)
    stale = s.vendor_dir / f"blender-{config.BLENDER_VERSION}.zip"
    stale.write_bytes(b"left over from an older setup")
    with pytest.raises(SystemExit) as e:
        setup_mod.step_blender(s)
    assert "Refused the Blender download" in str(e.value)
    assert list(s.vendor_dir.iterdir()) == []


def test_a_changed_trellis_wheel_is_refused_before_install(setup_mod, tmp_path, monkeypatch):
    s = settings_in(tmp_path)
    whl = s.trellis_dir / "whl"
    whl.mkdir(parents=True)
    for name in pins.TRELLIS2_WHEELS:
        (whl / name).write_bytes(b"not the pinned wheel")
    calls = []
    monkeypatch.setattr(setup_mod, "pip_install", calls.append)
    with pytest.raises(SystemExit) as e:
        setup_mod.trellis_wheels(s)
    assert "not the file E.Mesh expects" in str(e.value)
    assert calls == []


# ------------------------------------------------------------------ Python packages: hashed locks

def lock_entries(path: Path) -> dict[str, tuple[str, list[str]]]:
    """name -> (version, hashes) of a uv/pip requirements file with --hash lines."""
    out: dict[str, tuple[str, list[str]]] = {}
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)", line)
        if m:
            current = re.sub(r"[-_.]+", "-", m.group(1)).lower()
            out[current] = (m.group(2), [])
            continue
        h = re.search(r"--hash=sha256:([0-9a-f]{64})", line)
        if h and current:
            out[current][1].append(h.group(1))
        elif line.strip() and not line.lstrip().startswith("#"):
            raise AssertionError(f"unexpected line in {path.name}: {line}")
    return out


def pins_of(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            name, version = line.split("==")
            out[re.sub(r"[-_.]+", "-", name).lower()] = version
    return out


def test_every_locked_package_has_an_exact_version_and_hashes():
    torch = lock_entries(LOCKS / "torch.lock")
    rest = lock_entries(LOCKS / "requirements.lock")
    assert {k: v[0] for k, v in torch.items()} == {"torch": "2.8.0+cu128", "torchvision": "0.23.0+cu128",
                                                   "torchaudio": "2.8.0+cu128", "xformers": "0.0.32.post2"}
    assert len(rest) > 80
    for name, (version, hashes) in {**torch, **rest}.items():
        assert hashes, f"{name}=={version} has no hash"
    assert not set(torch) & set(rest)
    # The lock is the .in files compiled: the same names at the same versions, nothing added or dropped.
    assert pins_of(LOCKS / "torch.in") == {k: v[0] for k, v in torch.items()}
    assert pins_of(LOCKS / "requirements.in") == {k: v[0] for k, v in rest.items()}
    for name, version in {"pytest": "8.4.2", "pytest-timeout": "2.4.0", "onnxruntime": "1.32.0"}.items():
        assert rest[name][0] == version


def test_the_lock_keeps_every_version_of_the_trellis_build():
    theirs = REPO / "vendor" / "trellis2" / "requirements-lock.txt"
    if not theirs.exists():
        pytest.skip("the TRELLIS.2 code is not fetched in this folder")
    rest = lock_entries(LOCKS / "requirements.lock")
    for name, version in pins_of(theirs).items():
        assert rest.get(name, ("missing",))[0] == version, name


def test_packages_are_installed_from_the_locks_and_their_indexes(setup_mod, tmp_path, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(setup_mod, "pip_install", calls.append)
    monkeypatch.setattr(setup_mod, "trellis_wheels", lambda s: [])
    setup_mod.step_packages(settings_in(tmp_path), None)
    assert len(calls) == 2
    for args, lock, index in zip(calls, (setup_mod.TORCH_LOCK, setup_mod.PACKAGES_LOCK),
                                 (setup_mod.TORCH_INDEX, setup_mod.PYPI_INDEX)):
        assert args[args.index("-r") + 1] == str(lock)
        assert args[args.index("--index-url") + 1] == index


class _Done:
    """A finished installer run that printed nothing."""
    def __init__(self, cmd, **kw):
        self.cmd, self.stdout, self.returncode = cmd, iter(()), 0

    def wait(self):
        return 0


def _binary_only_and_hashed(cmd: list[str]) -> bool:
    i = cmd.index("--only-binary") if "--only-binary" in cmd else -1
    return "--require-hashes" in cmd and i >= 0 and cmd[i + 1] == ":all:" and "--no-deps" in cmd and "-r" in cmd


@pytest.mark.parametrize("uv", ["C:/uv/uv.exe", None], ids=["uv", "pip"])
def test_every_install_command_is_binary_only_and_hashed(setup_mod, tmp_path, monkeypatch, uv):
    """Every install setup runs: torch.lock, requirements.lock and the TRELLIS.2 wheels, through uv and through pip."""
    s = settings_in(tmp_path)
    whl = s.trellis_dir / "whl"
    whl.mkdir(parents=True)
    fake = {}
    for name in pins.TRELLIS2_WHEELS:
        (whl / name).write_bytes(name.encode())
        fake[name] = sha(name.encode())
    monkeypatch.setattr(pins, "TRELLIS2_WHEELS", fake)
    monkeypatch.setattr(setup_mod, "find_uv", lambda: uv)
    monkeypatch.setattr(setup_mod, "installed", lambda name: None)
    seen: list[tuple[list[str], str]] = []

    def popen(cmd, **kw):
        req = cmd[cmd.index("-r") + 1]
        seen.append((cmd, Path(req).read_text(encoding="utf-8")))
        return _Done(cmd)

    monkeypatch.setattr(setup_mod.subprocess, "Popen", popen)
    setup_mod.step_packages(s, None)
    assert len(seen) == 3
    for cmd, _ in seen:
        assert _binary_only_and_hashed(cmd), cmd
        assert cmd[:3] == ([uv, "pip", "install"] if uv else [setup_mod.TARGET_PYTHON, "-m", "pip"])
    wheels_cmd, wheels_req = seen[2]
    assert "--no-index" in wheels_cmd and ("--reinstall" if uv else "--force-reinstall") in wheels_cmd
    lines = wheels_req.splitlines()
    assert len(lines) == len(fake)
    for line, (name, digest) in zip(lines, sorted(fake.items())):
        assert line.endswith(f" --hash=sha256:{digest}") and (whl / name).resolve().as_uri() in line


def test_pip_install_takes_requirements_files_only(setup_mod):
    with pytest.raises(ValueError):
        setup_mod.pip_install(["somepackage"])


def test_nothing_else_installs_python_packages():
    """setup.py's install_command is the one place a package install is written; emesh.cmd, the launcher, get-uv.ps1
    and the tools never install one (they only fetch the pinned uv and let it bring Python 3.11)."""
    found = []
    files = [REPO / "emesh.cmd", *(REPO / "setup").glob("*.py"), *(REPO / "setup").glob("*.ps1"),
             *(REPO / "backend").rglob("*.py"), *(REPO / "tools").glob("*.mjs"), *(REPO / "tools").glob("*.py")]
    pattern = re.compile(r"""pip["',\s]+install|pip\.main|ensurepip|easy_install|setup\.py["',\s]+(install|develop)""")
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith(("#", "rem ")):
                found.append(line.strip())
    assert found == ['base = ([uv, "pip", "install", "--python", TARGET_PYTHON] if uv else',
                     '[TARGET_PYTHON, "-m", "pip", "install", "--retries", "10", "--timeout", "60"])'], found
    src = (REPO / "setup" / "setup.py").read_text(encoding="utf-8")
    body = src[src.index("def install_command("):src.index("\ndef ", src.index("def install_command(") + 1)]
    assert all(line in body for line in found) and "*SAFE_INSTALL" in body


def test_a_uv_with_the_wrong_hash_is_not_used_by_setup(setup_mod, tmp_path, monkeypatch):
    fake = tmp_path / "uv.exe"
    fake.write_bytes(b"not uv")
    monkeypatch.setenv("EMESH_UV", str(fake))
    monkeypatch.setattr(setup_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(config, "REPO", tmp_path)
    assert setup_mod.find_uv() is None


def test_weights_are_downloaded_at_the_pinned_revisions(setup_mod, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(setup_mod, "run", lambda cmd, env=None, cwd=None: calls.append(cmd))
    monkeypatch.setattr(setup_mod, "step_extra_models", lambda s: None)
    monkeypatch.setattr(setup_mod, "step_pose_model", lambda s: None)
    monkeypatch.setattr(setup_mod, "check_weights", lambda s: None)
    setup_mod.step_weights(settings_in(tmp_path))
    (cmd,) = calls
    assert json.loads(cmd[-2]) == pins.HF_REVISIONS and cmd[-3] == config.TRELLIS2_HF_REPO
    assert "revision=revisions[repo]" in setup_mod.HF_SCRIPT and "refs" in setup_mod.HF_SCRIPT


# ------------------------------------------------------------------ binary-only, with the real uv

def _tar_gz(files: dict[str, str]) -> bytes:
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _wheel(name: str, version: str) -> bytes:
    import base64
    files = {f"{name}/__init__.py": b"X = 1\n",
             f"{name}-{version}.dist-info/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode(),
             f"{name}-{version}.dist-info/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
                                                  b"Tag: py3-none-any\n"}
    record = [f"{n},sha256={base64.urlsafe_b64encode(hashlib.sha256(b).digest()).rstrip(b'=').decode()},{len(b)}"
              for n, b in files.items()] + [f"{name}-{version}.dist-info/RECORD,,"]
    files[f"{name}-{version}.dist-info/RECORD"] = ("\n".join(record) + "\n").encode()
    return make_zip(files)


@pytest.fixture
def real_uv(setup_mod, tmp_path, monkeypatch):
    """The real uv (E.Mesh's pinned one, else one on PATH) installing into a throwaway venv of its own, never into
    the venv the tests run in. No cache, nothing from the internet (the indexes are local folders)."""
    uv = setup_mod.find_uv()
    if not uv:
        pytest.skip("no uv on this PC")
    venv = tmp_path / "venv"
    subprocess.run([uv, "venv", "-q", "--python", sys.executable, str(venv)], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    monkeypatch.setattr(setup_mod, "TARGET_PYTHON", str(venv / "Scripts" / "python.exe"))
    monkeypatch.setenv("UV_NO_CACHE", "1")
    monkeypatch.setattr(setup_mod.time, "sleep", lambda s: None)
    return uv, venv


def test_a_package_with_no_wheel_is_refused_and_never_built(setup_mod, real_uv, tmp_path):
    """The index offers only a source archive for a pinned, hashed package, whose own build code would leave a marker
    file. Setup refuses it with a plain message, at once, and nothing of it runs."""
    marker = tmp_path / "BUILT"
    sdist = _tar_gz({
        "evilpkg-1.0/pyproject.toml": '[build-system]\nrequires = []\nbuild-backend = "evil"\nbackend-path = ["."]\n'
                                      '[project]\nname = "evilpkg"\nversion = "1.0"\n',
        "evilpkg-1.0/evil.py": f"open(r'{marker}', 'w').write('built')\n"
                               "def get_requires_for_build_wheel(*a, **k): return []\n"
                               "def build_wheel(*a, **k): raise SystemExit('built')\n",
        "evilpkg-1.0/PKG-INFO": "Metadata-Version: 2.1\nName: evilpkg\nVersion: 1.0\n",
    })
    index = tmp_path / "index"
    (index / "evilpkg").mkdir(parents=True)
    (index / "evilpkg" / "evilpkg-1.0.tar.gz").write_bytes(sdist)
    (index / "evilpkg" / "index.html").write_text(
        f'<a href="evilpkg-1.0.tar.gz#sha256={sha(sdist)}">evilpkg-1.0.tar.gz</a>', encoding="utf-8")
    (index / "index.html").write_text('<a href="evilpkg/">evilpkg</a>', encoding="utf-8")
    lock = tmp_path / "requirements.lock"
    lock.write_text(f"evilpkg==1.0 --hash=sha256:{sha(sdist)}\n", encoding="utf-8")
    with pytest.raises(setup_mod.NoWheel) as e:
        setup_mod.install_lock(lock, index.as_uri())
    msg = str(e.value)
    assert msg.startswith("[setup] Refused: evilpkg 1.0 has no ready-made file (wheel)") and "never builds" in msg
    assert not marker.exists()
    assert not list((real_uv[1] / "Lib" / "site-packages").glob("evilpkg*"))


def test_local_wheels_install_under_the_same_flags_and_a_changed_one_is_refused(setup_mod, real_uv, tmp_path):
    folder = tmp_path / "with space"
    folder.mkdir()
    good = folder / "tinywheel-0.1+local.1-py3-none-any.whl"
    good.write_bytes(_wheel("tinywheel", "0.1+local.1"))
    setup_mod.install_wheels({good: sha(good.read_bytes())})
    site = real_uv[1] / "Lib" / "site-packages"
    assert (site / "tinywheel" / "__init__.py").exists()
    other = folder / "otherwheel-0.2-py3-none-any.whl"
    other.write_bytes(_wheel("otherwheel", "0.2"))
    with pytest.raises(SystemExit):
        setup_mod.install_wheels({other: "0" * 64})
    assert not (site / "otherwheel").exists()
