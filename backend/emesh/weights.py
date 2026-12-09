"""Are E.Mesh's model weights all on this PC, and can a new install take up the ones another E.Mesh already downloaded?

E.Mesh is one install for the whole of Evani.App, but a PC can still end up with a second copy (Evani.App's own E.Mesh
folder next to an older project folder that holds E.Mesh). The weights are about 16 GB, so a new install can take up a
set it finds instead of downloading it again, but only file by file and only after checking each file:

- **What a file must be** comes from weights_manifest.json (committed, made once by setup/make_weights_manifest.py from
  the pinned revisions and zips in pins.py; never fetched at install time): the Hugging Face files by the LFS SHA-256
  of the pinned revision's tree, and every file inside the dinov3, RMBG-2.0 and RTMPose zips by its own SHA-256.
- **Every donor file is hashed.** Code and config files (.py, .json; RMBG-2.0's birefnet.py runs with
  trust_remote_code) always; big files too, with progress, remembered in this install's own check file
  (CHECK_FILE, keyed by path, size and modification time) so a second look is fast. The donor's own records are never
  read.
- **Any mismatch, or an extra code file** (a .py, or a pickle-style weights file) in a donor's model folders, and the
  donor is skipped entirely: what was already taken from it is removed and setup downloads as usual.
- **The files are this install's own afterwards.** Code, configs and everything small are copied (and hashed again
  while they are copied, so the bytes kept are the bytes checked). Only the big .safetensors files are hard-linked when
  the donor is on the same drive (saving about 16 GB): safetensors holds numbers only, so nothing in them can run, and a
  donor that later deletes or re-downloads its copy doesn't change this one. EMESH_REUSE_LINK=0 copies those too.
  check_at_load re-checks the code files every time the model loads, and a linked file whose size or time changed is
  hashed again then (a mismatch stops the load).

Which donors are looked at: candidates(). With EMESH_MODELS_DIR set (Evani.App's own install sets it) only the folders
EMESH_REUSE_MODELS_FROM names deliberately; otherwise also E.Mesh installs inside the project roots.

Standard library only (setup imports it before any package is installed). Nothing here runs a donor's files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from emesh import pins

TRELLIS2_HF_REPO = "microsoft/TRELLIS.2-4B"
EXTRA = ("dinov3", "RMBG-2.0")
MANIFEST = Path(__file__).with_name("weights_manifest.json")
CHECK_FILE = ".emesh-weights-check.json"   # in this install's own weights folder
ALWAYS_HASH = (".py", ".json")
LINKABLE = (".safetensors",)
# Files that can run code when a model folder is loaded (a script, or a pickle-style weights file). One of these in a
# donor's model folder that the manifest doesn't list rejects the donor.
RISKY = (".py", ".pyc", ".pyd", ".pyw", ".pth", ".pt", ".bin", ".pkl", ".pickle", ".ckpt", ".dll", ".so", ".exe",
         ".bat", ".cmd", ".ps1")
PART = ".emesh-part"


class DonorRejected(Exception):
    """Another install's weights did not match the manifest; nothing from that donor is kept."""


class WeightsNotTrusted(Exception):
    """This install's own weights no longer match the manifest; the model is not loaded."""


@dataclass(frozen=True)
class Entry:
    rel: str       # posix path inside a weights folder
    size: int
    sha256: str


_manifest_cache: dict | None = None


def manifest() -> dict:
    global _manifest_cache
    if _manifest_cache is None:
        _manifest_cache = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return _manifest_cache


def snapshot_rel(repo: str, revision: str) -> str:
    return f"hf/hub/models--{repo.replace('/', '--')}/snapshots/{revision}"


def entries(man: dict | None = None) -> list[Entry]:
    """Every file of a complete weights folder, as paths inside it."""
    man = man or manifest()
    out = []
    for repo, sec in man["hf"].items():
        base = snapshot_rel(repo, sec["revision"])
        out += [Entry(f"{base}/{rel}", f["size"], f["sha256"]) for rel, f in sec["files"].items()]
    for sec in man["zips"].values():
        out += [Entry(f"{sec['dest']}/{rel}", f["size"], f["sha256"]) for rel, f in sec["files"].items()]
    return out


def model_folders(man: dict | None = None) -> list[str]:
    """The folders a donor must hold no unlisted code in: each pinned snapshot and each zip's top folder."""
    man = man or manifest()
    out = [snapshot_rel(repo, sec["revision"]) for repo, sec in man["hf"].items()]
    for sec in man["zips"].values():
        tops = {rel.split("/")[0] for rel in sec["files"]}
        out += [f"{sec['dest']}/{t}" for t in sorted(tops)]
    return out


def complete(models_dir: Path | str) -> bool:
    """Every file the manifest lists is there with its size (a quick look: nothing is hashed)."""
    root = Path(models_dir)
    for e in entries():
        try:
            if (root / e.rel).stat().st_size != e.size:
                return False
        except OSError:
            return False
    return True


# ---------------------------------------------------------------- hashing and this install's check file

def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class CheckFile:
    """This install's own record of files it has hashed (by path, size and modification time) and of the files it
    hard-linked. It lives in this install's weights folder; a donor's copy of it is never read."""

    def __init__(self, models_dir: Path):
        self.path = Path(models_dir) / CHECK_FILE
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.hashes: dict = data.get("hashes") if isinstance(data.get("hashes"), dict) else {}
        self.linked: dict = data.get("linked") if isinstance(data.get("linked"), dict) else {}
        self.donor: str = str(data.get("donor") or "")

    def known(self, path: Path, st: os.stat_result) -> str | None:
        rec = self.hashes.get(_key(path))
        if isinstance(rec, dict) and rec.get("size") == st.st_size and rec.get("mtime_ns") == st.st_mtime_ns:
            return rec.get("sha256")
        return None

    def remember(self, path: Path, st: os.stat_result, sha: str) -> None:
        self.hashes[_key(path)] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "donor": self.donor, "linked": self.linked, "hashes": self.hashes},
                                  indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def _quiet(_text: str) -> None:
    pass


def hash_file(path: Path, say=_quiet, label: str = "") -> str:
    h = hashlib.sha256()
    done, last = 0, time.time()
    size = path.stat().st_size
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8 << 20), b""):
            h.update(block)
            done += len(block)
            if time.time() - last > 5:
                last = time.time()
                say(f"  {label or path.name}: {done >> 20} of {size >> 20} MB checked")
    return h.hexdigest()


# ---------------------------------------------------------------- checking and taking up a donor

def _extras(donor: Path, listed: set[str]) -> list[str]:
    """Code-like files in the donor's model folders that the manifest doesn't list."""
    bad = []
    for folder in model_folders():
        base = donor / folder
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            for name in filenames:
                rel = Path(dirpath, name).relative_to(donor).as_posix()
                if rel not in listed and name.lower().endswith(RISKY):
                    bad.append(rel)
    return bad


def verify_donor(donor: Path, check: CheckFile, say=_quiet) -> dict[str, os.stat_result]:
    """Hashes every manifest file in donor. Returns each file's stat as it was checked; raises DonorRejected on a
    missing, changed or extra code file (before anything is copied)."""
    todo = entries()
    listed = {e.rel for e in todo}
    extra = _extras(donor, listed)
    if extra:
        raise DonorRejected(f"it has code files E.Mesh doesn't ship: {', '.join(extra[:5])}")
    stats: dict[str, os.stat_result] = {}
    for e in todo:
        p = donor / e.rel
        try:
            st = p.stat()
        except OSError:
            raise DonorRejected(f"{e.rel} is missing") from None
        if not stat.S_ISREG(st.st_mode) or st.st_size != e.size:
            raise DonorRejected(f"{e.rel} has the wrong size")
        stats[e.rel] = st
    total = sum(e.size for e in todo)
    seen = 0
    for i, e in enumerate(todo, 1):
        p, st = donor / e.rel, stats[e.rel]
        cached = None if e.rel.lower().endswith(ALWAYS_HASH) else check.known(p, st)
        if cached is None:
            if e.size > (64 << 20):
                say(f"Checking {Path(e.rel).name} ({e.size >> 20} MB; {seen * 100 // max(total, 1)}% of all checked)")
            got = hash_file(p, say, Path(e.rel).name)
            after = p.stat()
            if (after.st_size, after.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                raise DonorRejected(f"{e.rel} changed while it was checked")
            if got != e.sha256:
                raise DonorRejected(f"{e.rel} is not the pinned file (SHA-256 {got[:12]}..., "
                                    f"expected {e.sha256[:12]}...)")
            if not e.rel.lower().endswith(ALWAYS_HASH):
                check.remember(p, st, got)
        elif cached != e.sha256:
            raise DonorRejected(f"{e.rel} is not the pinned file")
        seen += e.size
    return stats


def _copy_checked(src: Path, dst: Path, sha: str) -> None:
    """Copies src to dst, hashing the bytes as they are written; dst appears only when they are the pinned ones."""
    tmp = dst.with_name(dst.name + PART)
    h = hashlib.sha256()
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            for block in iter(lambda: fi.read(8 << 20), b""):
                h.update(block)
                fo.write(block)
        if h.hexdigest() != sha:
            raise DonorRejected(f"{src.name} changed while it was copied")
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _link(src: Path, dst: Path, want: os.stat_result) -> bool:
    """Hard-links src to dst when that is possible (same drive, a plain file); True if done. The link is the same
    file the check hashed only while its size and time are the ones checked, so those are compared again."""
    try:
        lst = os.lstat(src)
    except OSError:
        return False
    if stat.S_ISLNK(lst.st_mode) or getattr(lst, "st_file_attributes", 0) & 0x400:  # a link or reparse point: copy
        return False
    tmp = dst.with_name(dst.name + PART)
    tmp.unlink(missing_ok=True)
    try:
        os.link(src, tmp)
    except OSError:
        return False
    st = tmp.stat()
    if (st.st_size, st.st_mtime_ns) != (want.st_size, want.st_mtime_ns):
        tmp.unlink(missing_ok=True)
        raise DonorRejected(f"{src.name} changed after it was checked")
    os.replace(tmp, dst)
    return True


def link_allowed() -> bool:
    return os.environ.get("EMESH_REUSE_LINK", "1").strip().lower() not in ("0", "false", "no", "off")


def adopt(donor: Path, target: Path, say=_quiet, link: bool | None = None) -> list[str]:
    """Checks donor against the manifest, then copies (or, for .safetensors on the same drive, hard-links) every file
    this install is missing into target, and points each Hugging Face cache's refs/main at the pinned commit.
    Returns the files it linked. On DonorRejected nothing it added is left behind."""
    donor, target = Path(donor), Path(target)
    link = link_allowed() if link is None else link
    check = CheckFile(target)
    try:
        stats = verify_donor(donor, check, say)
    finally:
        check.save()  # what was hashed is remembered either way, so a second look is fast
    added: list[Path] = []
    linked: list[str] = []
    try:
        for e in entries():
            src, dst = donor / e.rel, target / e.rel
            if dst.exists():
                try:
                    if os.path.samefile(src, dst):
                        linked.append(e.rel)
                        continue
                except OSError:
                    pass
                st = dst.stat()
                if st.st_size == e.size and (check.known(dst, st) or hash_file(dst)) == e.sha256:
                    continue
                dst.unlink()
            dst.parent.mkdir(parents=True, exist_ok=True)
            if link and e.rel.lower().endswith(LINKABLE) and _link(src, dst, stats[e.rel]):
                linked.append(e.rel)
            else:
                if e.size > (64 << 20):
                    say(f"Copying {Path(e.rel).name} ({e.size >> 20} MB)")
                _copy_checked(src, dst, e.sha256)
            added.append(dst)
            if not e.rel.lower().endswith(ALWAYS_HASH):
                check.remember(dst, dst.stat(), e.sha256)
    except (DonorRejected, OSError) as err:
        for p in added:
            p.unlink(missing_ok=True)
        check.save()
        raise DonorRejected(str(err)) from None
    for repo, sec in manifest()["hf"].items():
        ref = target / "hf" / "hub" / f"models--{repo.replace('/', '--')}" / "refs" / "main"
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(sec["revision"], encoding="utf-8")
    for rel in linked:
        st = (target / rel).stat()
        check.linked[rel] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    check.donor = str(donor)
    check.save()
    return linked


def check_at_load(models_dir: Path | str) -> None:
    """Run before the model loads: every code and config file the manifest lists that this weights folder holds must
    match, no unlisted code file may sit in a model folder, and a hard-linked file whose size or time changed since it
    was taken up is hashed again. Raises WeightsNotTrusted otherwise."""
    root = Path(models_dir)
    listed = {e.rel for e in entries()}
    extra = [rel for rel in _extras(root, listed)]
    if extra:
        raise WeightsNotTrusted(f"E.Mesh's weights folder has code files it doesn't ship: {', '.join(extra[:5])}. "
                                "Delete them, or run E.Mesh's setup again.")
    check = CheckFile(root)
    for e in entries():
        p = root / e.rel
        if e.rel.lower().endswith(ALWAYS_HASH):
            if p.is_file() and pins.sha256_file(p) != e.sha256:
                raise WeightsNotTrusted(f"{e.rel} in E.Mesh's weights folder is not the pinned file. "
                                        "Run E.Mesh's setup again.")
        elif e.rel in check.linked and p.is_file():
            st, rec = p.stat(), check.linked[e.rel]
            if (st.st_size, st.st_mtime_ns) != (rec.get("size"), rec.get("mtime_ns")):
                if st.st_size != e.size or hash_file(p) != e.sha256:
                    raise WeightsNotTrusted(f"{e.rel} (linked from another E.Mesh) has changed. "
                                            "Run E.Mesh's setup again.")


# ---------------------------------------------------------------- where donors are looked for

def _models_dir_of(install: Path) -> Path:
    """Where an E.Mesh install keeps its weights: its emesh.local.json's models_dir, else its models folder."""
    try:
        local = json.loads((install / "emesh.local.json").read_text(encoding="utf-8"))
        if isinstance(local, dict) and isinstance(local.get("models_dir"), str) and local["models_dir"].strip():
            return Path(local["models_dir"])
    except (OSError, ValueError):
        pass
    return install / "models"


def is_install(folder: Path) -> bool:
    return (folder / "emesh.cmd").is_file() and (folder / "backend" / "emesh" / "launcher.py").is_file()


EMESH_NAME = re.compile(r"^(?:evani[ ._-]?mesh|e[ ._-]?mesh)$", re.IGNORECASE)


def candidates(roots: list[Path], extra: list[Path] | None = None) -> list[Path]:
    """Weights folders to look at, in order: EMESH_REUSE_MODELS_FROM (';'-separated weights folders or E.Mesh folders),
    then each E.Mesh install directly inside a project root (EMESH_PROJECT_ROOTS: Evani.App's project folders' parents).
    Only folders named like E.Mesh's own (EVANI.Mesh, E.Mesh, evani-mesh, ...) are looked into: every other project folder
    (and anything private beside them) is never opened."""
    out: list[Path] = []
    for p in extra or []:
        out.append(_models_dir_of(p) if is_install(p) else p)
    for root in roots:
        try:
            kids = sorted(c for c in root.iterdir() if EMESH_NAME.match(c.name) and c.is_dir())
        except OSError:
            continue
        out.extend(_models_dir_of(k) for k in kids if is_install(k))
    return out


def _others(own: Path, roots: list[Path], extra: list[Path] | None) -> list[Path]:
    key = lambda p: os.path.normcase(os.path.abspath(str(p)))  # noqa: E731
    mine = key(own)
    seen: set[str] = set()
    out = []
    for cand in candidates(roots, extra):
        k = key(cand)
        if k == mine or k in seen:
            continue
        seen.add(k)
        try:
            if os.path.samefile(cand, own):  # the same folder under another name (a junction, a mapped drive)
                continue
        except OSError:
            pass
        if complete(cand):
            out.append(Path(os.path.abspath(str(cand))))
    return out


def find_donor(own: Path, roots: list[Path], extra: list[Path] | None = None) -> Path | None:
    """The first other weights folder that looks complete (sizes only; adopt() checks every file), or None."""
    found = _others(own, roots, extra)
    return found[0] if found else None


def reuse(own: Path, roots: list[Path], extra: list[Path] | None = None, say=_quiet) -> Path | None:
    """Takes up the weights of the first other E.Mesh whose every file checks out (adopt), into own. Returns that
    donor, or None when there is none (setup then downloads as usual)."""
    for donor in _others(own, roots, extra):
        say(f"Checking the model weights already on this PC, file by file: {donor}")
        try:
            linked = adopt(donor, own, say)
        except DonorRejected as e:
            say(f"Not using {donor}: {e}")
            continue
        if complete(own):
            how = f"{len(linked)} big files linked, the rest copied" if linked else "copied"
            say(f"Took up the checked weights from {donor} ({how}); nothing is downloaded.")
            return donor
    return None


def reuse_from_env() -> list[Path]:
    raw = os.environ.get("EMESH_REUSE_MODELS_FROM", "")
    return [Path(p.strip().strip('"')) for p in raw.split(";") if p.strip().strip('"')]
