"""AMD's small "rocm" package as a wheel, made the same way on every PC (the AMD path only).

PyTorch for ROCm on Windows needs `rocm[libraries]==7.2.1`: its rocm_sdk module finds and loads the ROCm libraries
(the rocm-sdk-core and rocm-sdk-libraries-custom wheels, which torch-rocm.lock installs with their hashes). AMD
publishes `rocm` only as a source archive (rocm-7.2.1.tar.gz, 16 KB), whose setup.py a normal install would run. E.Mesh
never builds from source, so instead:

  1. setup downloads the archive with pins.fetch: only a file with pins.ROCM_SDIST_SHA256 arrives;
  2. build() reads its four Python files (src/rocm_sdk/__init__.py, __main__.py, _devel.py, _dist_info.py), its
     PKG-INFO and its entry points straight out of the archive (nothing unpacked, nothing run; its tests are left out);
  3. writes them into rocm-7.2.1-py3-none-any.whl byte for byte the same everywhere: names sorted, every date
     1980-01-01, stored without compression, RECORD last;
  4. setup checks that wheel against pins.ROCM_WHEEL_SHA256 and installs it like any other pinned wheel (hashed,
     binary-only, --no-deps).

So the installed `rocm` is AMD's own code, unchanged; only the packing is E.Mesh's. Standard library only.

  python setup/rocm_wheel.py <rocm-7.2.1.tar.gz> <out folder>     prints the wheel's path and SHA-256
"""
from __future__ import annotations

import base64
import hashlib
import io
import sys
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

NAME, VERSION = "rocm", "7.2.1"
TOP = f"{NAME}-{VERSION}"
MODULES = ("__init__.py", "__main__.py", "_devel.py", "_dist_info.py")
WHEEL_NAME = f"{NAME}-{VERSION}-py3-none-any.whl"
DATE = (1980, 1, 1, 0, 0, 0)
WHEEL_FILE = ("Wheel-Version: 1.0\nGenerator: E.Mesh setup/rocm_wheel.py\nRoot-Is-Purelib: true\n"
              "Tag: py3-none-any\n").encode()


def _read(tar: tarfile.TarFile, name: str) -> bytes:
    try:
        m = tar.getmember(f"{TOP}/{name}")
    except KeyError:
        raise ValueError(f"the rocm archive has no {name}") from None
    if not m.isfile():
        raise ValueError(f"{name} in the rocm archive is not a plain file")
    f = tar.extractfile(m)
    assert f is not None
    return f.read()


def _record_line(path: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{path},sha256={digest},{len(data)}"


def wheel_bytes(sdist: Path | str) -> bytes:
    """The wheel's bytes, from the archive (read only)."""
    with tarfile.open(sdist, "r:gz") as tar:
        files = {f"rocm_sdk/{m}": _read(tar, f"src/rocm_sdk/{m}") for m in MODULES}
        meta = _read(tar, "PKG-INFO")
        entry = _read(tar, "src/rocm.egg-info/entry_points.txt")
    head = BytesParser().parsebytes(meta, headersonly=True)
    if head.get("Name") != NAME or head.get("Version") != VERSION:
        raise ValueError(f"the rocm archive's PKG-INFO is not {NAME} {VERSION}")
    info = f"{NAME}-{VERSION}.dist-info"
    files[f"{info}/METADATA"] = meta
    files[f"{info}/WHEEL"] = WHEEL_FILE
    files[f"{info}/entry_points.txt"] = entry
    files[f"{info}/top_level.txt"] = b"rocm_sdk\n"
    record_name = f"{info}/RECORD"
    record = "\n".join([_record_line(p, files[p]) for p in sorted(files)] + [f"{record_name},,", ""]).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as z:
        for path in [*sorted(files), record_name]:
            zi = zipfile.ZipInfo(path, date_time=DATE)
            zi.external_attr = 0o644 << 16
            zi.create_system = 0
            z.writestr(zi, files[path] if path != record_name else record)
    return out.getvalue()


def build(sdist: Path | str, out_dir: Path | str) -> Path:
    """Write the wheel into out_dir and return its path (setup then checks it against pins.ROCM_WHEEL_SHA256)."""
    dest = Path(out_dir) / WHEEL_NAME
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(wheel_bytes(sdist))
    return dest


if __name__ == "__main__":
    p = build(sys.argv[1], sys.argv[2])
    print(p, hashlib.sha256(p.read_bytes()).hexdigest())
