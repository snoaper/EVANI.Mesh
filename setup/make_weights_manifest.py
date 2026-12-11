"""Makes backend/emesh/weights_manifest.json: the SHA-256 of every model weights file setup puts in place, so a new
install can check another E.Mesh's weights file by file before it takes them up (weights.py, setup.py reuse_weights).

Run it once whenever a pin in pins.py moves (docs/server-control.md, "Moving a pin"), with an empty work folder:

  .venv\\Scripts\\python.exe -I setup\\make_weights_manifest.py --work .evani\\tmp\\weights-manifest\\run1
                             [--check-local models]

What it does, and nothing else:
- Hugging Face: reads the file tree of each pinned revision (pins.HF_REVISIONS) from the Hugging Face API. Large files
  are stored with Git LFS, whose pointer carries the file's SHA-256: that is the hash recorded. Small files (the .json
  configs) are downloaded fresh into the work folder, checked against their git blob id in the same tree, and hashed.
  The file list is the one setup's HF_SCRIPT downloads: pipeline.json and the .json and .safetensors of every model it
  names.
- dinov3, RMBG-2.0 and RTMPose: downloads each pinned zip fresh into the work folder (checked against pins.py while it
  streams), then hashes every file inside it, read straight out of the zip. Nothing is unpacked and nothing is run.
- The AMD path's own model ("amd": pins.AMD_HF_REVISIONS and AMD_HF_FILES, BiRefNet): the same way as the Hugging Face
  files above, plus the zips it leaves out (pins.AMD_WITHOUT_ZIPS). --amd-only refreshes just that section of the
  existing manifest (the rest is kept byte for byte).
- --check-local: hashes the same files in an existing weights folder (read only) and stops if any differs.

Standard library only. Nothing from the work folder is ever imported or run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from emesh import config, pins  # noqa: E402

OUT = REPO / "backend" / "emesh" / "weights_manifest.json"
HF = "https://huggingface.co"
UA = {"User-Agent": "E.Mesh-manifest"}


def say(text: str) -> None:
    print(f"[manifest] {text}", flush=True)


def get_json(url: str):
    """GET url as JSON; returns (data, next page url or None) following the API's Link header."""
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        data = json.loads(r.read().decode("utf-8"))
        m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link") or "")
        return data, (m.group(1) if m else None)


def tree(repo: str, rev: str) -> dict[str, dict]:
    url: str | None = f"{HF}/api/models/{repo}/tree/{rev}?recursive=true"
    out: dict[str, dict] = {}
    while url:
        page, url = get_json(url)
        for e in page:
            if e.get("type") == "file":
                out[e["path"]] = e
    return out


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def fetch_small(repo: str, rev: str, path: str, entry: dict, work: Path) -> bytes:
    """A small (non-LFS) file at the pinned revision, downloaded fresh and checked against its git blob id."""
    if entry.get("lfs"):
        raise SystemExit(f"{repo}/{path} is an LFS file, not a small one")
    url = f"{HF}/{repo}/resolve/{rev}/{path}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        data = r.read()
    if git_blob_sha1(data) != entry["oid"] or len(data) != entry["size"]:
        raise SystemExit(f"{repo}/{path}: the download does not match the pinned revision's tree")
    dest = work / "hf" / repo.replace("/", "--") / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return data


def hf_section(work: Path) -> dict:
    """Every Hugging Face file setup's HF_SCRIPT downloads, with its size and SHA-256, per pinned repo."""
    trees = {repo: tree(repo, rev) for repo, rev in pins.HF_REVISIONS.items()}
    files: dict[str, dict[str, dict]] = {repo: {} for repo in pins.HF_REVISIONS}

    def record(repo: str, path: str) -> bytes | None:
        e = trees[repo][path]
        if e.get("lfs"):
            files[repo][path] = {"size": e["lfs"]["size"], "sha256": e["lfs"]["oid"]}
            return None
        data = fetch_small(repo, pins.HF_REVISIONS[repo], path, e, work)
        files[repo][path] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        return data

    main = config.TRELLIS2_HF_REPO
    pipeline = json.loads(record(main, "pipeline.json"))
    for key, path in pipeline["args"]["models"].items():
        for full in (f"{main}/{path}", path):  # the same lookup as HF_SCRIPT
            parts = full.split("/")
            repo, name = "/".join(parts[:2]), "/".join(parts[2:])
            if repo in trees and f"{name}.json" in trees[repo] and f"{name}.safetensors" in trees[repo]:
                record(repo, f"{name}.json")
                record(repo, f"{name}.safetensors")
                break
        else:
            raise SystemExit(f"model {key} ({path}) is not in any pinned repo")
    return {repo: {"revision": pins.HF_REVISIONS[repo], "files": dict(sorted(files[repo].items()))}
            for repo in pins.HF_REVISIONS}


def amd_section(work: Path) -> dict:
    """The AMD path's own Hugging Face files (pins.AMD_HF_FILES at pins.AMD_HF_REVISIONS) and the zips it leaves out."""
    hf = {}
    for repo, rev in pins.AMD_HF_REVISIONS.items():
        t = tree(repo, rev)
        files = {}
        for path in pins.AMD_HF_FILES[repo]:
            e = t[path]
            if e.get("lfs"):
                files[path] = {"size": e["lfs"]["size"], "sha256": e["lfs"]["oid"]}
            else:
                data = fetch_small(repo, rev, path, e, work)
                files[path] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        hf[repo] = {"revision": rev, "files": dict(sorted(files.items()))}
    return {"about": "The AMD path (backend rocm): these repos are added and these zips left out.",
            "hf": hf, "without_zips": list(pins.AMD_WITHOUT_ZIPS)}


def zip_files(zip_path: Path) -> dict[str, dict]:
    """size and SHA-256 of every file inside the zip, read from the zip itself (nothing is unpacked)."""
    out: dict[str, dict] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            p = PurePosixPath(info.filename)
            if p.is_absolute() or ".." in p.parts or ":" in info.filename or "\\" in info.filename:
                raise SystemExit(f"{zip_path.name}: unsafe name {info.filename!r}")
            h, n = hashlib.sha256(), 0
            with zf.open(info) as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
                    n += len(block)
            out[str(p)] = {"size": n, "sha256": h.hexdigest()}
    return dict(sorted(out.items()))


def zips_section(work: Path) -> dict:
    pinned = {name: (pin["urls"], pin["sha256"], "MODELS") for name, pin in pins.EXTRA_MODELS.items()}
    pinned["rtmpose"] = ([pins.RTMPOSE_URL], pins.RTMPOSE_SHA256, "rtmpose")
    out = {}
    for name, (urls, sha, dest) in pinned.items():
        z = pins.fetch_any(urls, work / "zips" / f"{name}.zip", sha, say)
        say(f"Hashing the files inside {z.name}")
        out[name] = {"zip_sha256": sha, "dest": dest, "files": zip_files(z)}
    return out


def local_files(manifest: dict, models: Path) -> list[tuple[Path, dict]]:
    out = []
    for repo, sec in manifest["hf"].items():
        snap = models / "hf" / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots" / sec["revision"]
        out += [(snap / rel, want) for rel, want in sec["files"].items()]
    for sec in manifest["zips"].values():
        out += [(models / sec["dest"] / rel, want) for rel, want in sec["files"].items()]
    return out


def check_local(manifest: dict, models: Path) -> None:
    items = local_files(manifest, models)
    bad = []
    for i, (path, want) in enumerate(items, 1):
        say(f"Checking {i}/{len(items)}: {path.relative_to(models)} ({want['size'] >> 20} MB)")
        if not path.is_file() or path.stat().st_size != want["size"] or pins.sha256_file(path) != want["sha256"]:
            bad.append(str(path))
    if bad:
        raise SystemExit("These local files differ from the manifest:\n  " + "\n  ".join(bad))
    say(f"All {len(items)} local files in {models} match.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, help="an empty folder for the fresh downloads")
    ap.add_argument("--check-local", help="a weights folder to check against the new manifest (read only)")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--amd-only", action="store_true", help="refresh only the AMD path's section of the manifest")
    args = ap.parse_args()
    work = Path(args.work).resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    if args.amd_only:
        manifest = json.loads(Path(args.out).read_text(encoding="utf-8"))
        manifest["amd"] = amd_section(work)
    else:
        manifest = {
            "about": "SHA-256 of every weights file setup puts in place, from the pinned revisions and zips in pins.py. "
                     "Made by setup/make_weights_manifest.py; never edit by hand.",
            "hf": hf_section(work),
            "zips": zips_section(work),
            "amd": amd_section(work),
        }
    if args.check_local:
        check_local(manifest, Path(args.check_local).resolve())
    Path(args.out).write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    n = sum(len(s["files"]) for s in manifest["hf"].values()) + sum(len(s["files"]) for s in manifest["zips"].values())
    n += sum(len(s["files"]) for s in manifest["amd"]["hf"].values())
    say(f"Wrote {args.out}: {n} files.")


if __name__ == "__main__":
    main()
