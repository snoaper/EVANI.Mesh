"""Capability evaluation driver: sends a set of pictures to a *private* E.Mesh server one after another
(the server's queue already runs one graphics-card job at a time), rigs the ones marked as characters,
fits a couple of library clips to them, and records time, card memory and the PC's peak RAM per job.

    python tools/capability_eval.py --server http://127.0.0.1:8937 --plan eval_plan.json --log results.json

The plan is a list of {"key", "picture", "quality", "rig": bool, "clips": [ids]}. Jobs already in the log are
skipped, so a stopped run carries on where it left off. Never point it at the owner's own server.
"""
import argparse
import ctypes
import json
import mimetypes
import time
import urllib.request
import uuid
from pathlib import Path


class _Mem(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_percent() -> int:
    m = _Mem()
    m.dwLength = ctypes.sizeof(_Mem)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return int(m.dwMemoryLoad)


def call(server: str, method: str, path: str, body=None, headers=None):
    data = body
    if isinstance(body, dict):
        data = json.dumps(body).encode()
        headers = {"content-type": "application/json"}
    req = urllib.request.Request(server + path, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def upload(server: str, picture: Path, name: str, quality: str) -> dict:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in {"name": name, "quality": quality, "seed": "1", "texture_size": "2048"}.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    ctype = mimetypes.guess_type(picture.name)[0] or "image/png"
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{picture.name}"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n'.encode() + picture.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return call(server, "POST", "/api/models", b"".join(parts),
                {"content-type": f"multipart/form-data; boundary={boundary}"})


def wait(server: str, mid: str, task: str, timeout_s: float = 5400) -> tuple[dict, int, float]:
    start, peak = time.time(), 0
    while True:
        m = call(server, "GET", f"/api/models/{mid}")
        peak = max(peak, ram_percent())
        if m["task"] == task and m["state"] in ("done", "failed", "cancelled"):
            return m, peak, round(time.time() - start, 1)
        if time.time() - start > timeout_s:
            return m, peak, round(time.time() - start, 1)
        time.sleep(5)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--only", nargs="*", help="run only these keys")
    a = ap.parse_args()
    if a.server.rstrip("/").endswith(":8931"):
        raise SystemExit("Refusing to use the owner's own E.Mesh server (port 8931).")
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    log_path = Path(a.log)
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    for item in plan:
        key = item["key"]
        if log.get(key, {}).get("done") or (a.only and key not in a.only):
            continue
        entry = log.setdefault(key, {"key": key, "picture": item["picture"], "quality": item["quality"]})
        if "id" not in entry:
            m = upload(a.server, Path(item["picture"]), f"eval-{key}", item["quality"])
            entry["id"] = m["id"]
        print(f"[{time.strftime('%H:%M:%S')}] {key}: generating ({item['quality']})", flush=True)
        m, peak, wall = wait(a.server, entry["id"], "generate")
        gen = m["result"].get("generate", {})
        entry.update(state=m["state"], error=m.get("error"), wall_s=wall, seconds=gen.get("seconds"),
                     peak_vram_mb=gen.get("peak_vram_mb"), peak_ram_pc_percent=peak, mesh=gen.get("mesh"),
                     projection=gen.get("projection"), character=m["result"].get("character"),
                     dir=m.get("dir"), files=m.get("files"))
        log_path.write_text(json.dumps(log, indent=1), encoding="utf-8")
        print(f"   -> {m['state']} in {wall}s, card {gen.get('peak_vram_mb')} MB, PC RAM peak {peak}%", flush=True)
        if m["state"] == "done" and item.get("rig"):
            call(a.server, "POST", f"/api/models/{entry['id']}/rig", {"preset": "humanoid"})
            m, peak, wall = wait(a.server, entry["id"], "rig")
            rig = m["result"].get("rig", {})
            entry["rig"] = {"state": m["state"], "error": m.get("error"), "wall_s": wall, **rig}
            print(f"   rig -> {m['state']} {rig.get('refused') or rig.get('pose_note') or m.get('error')}", flush=True)
            if m["state"] == "done" and "rigged" in m.get("files", {}) and item.get("clips"):
                call(a.server, "POST", f"/api/models/{entry['id']}/anims", {"add": item["clips"]})
                m, peak, wall = wait(a.server, entry["id"], "anim")
                anim = m["result"].get("anim", {})
                entry["anim"] = {"state": m["state"], "error": m.get("error"), "wall_s": wall,
                                 "added": anim.get("added"), "reports": anim.get("reports")}
                print(f"   anim -> {m['state']} {anim.get('added')}", flush=True)
            entry["files"] = m.get("files")
        entry["done"] = True
        log_path.write_text(json.dumps(log, indent=1), encoding="utf-8")
    print("all done", flush=True)


if __name__ == "__main__":
    main()
