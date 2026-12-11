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
  again once they are written: the copy at the target is what is hashed, not the donor). The big .safetensors files are
  copied too, unless EMESH_REUSE_LINK=1 opts in to hard links (same drive only, saving about 16 GB). A hard link is
  verified through the link itself right after it is made (a mismatch removes it and falls back to a checked copy), but
  it stays the SAME FILE as the donor's: an in-place write through either name changes both. So check_at_load re-hashes
  every linked file that is still shared with a donor each time the model loads (the size+time cache can't vouch for
  it), and trusts the cache only for a file that is no longer shared and whose identity (device, file index, size,
  times) is the one recorded with its hash. A mismatch stops the load.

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


def active_backend() -> str:
    """Which set of weights this install uses: "cuda" (the NVIDIA path, the default) or "rocm" (the AMD path, which
    swaps RMBG-2.0 for BiRefNet). EMESH_BACKEND, else the "backend" setup wrote into emesh.local.json."""
    value = os.environ.get("EMESH_BACKEND")
    if not value:
        from emesh import config
        value = config.read_local().get("backend")
    return "rocm" if str(value or "").strip().lower() == "rocm" else "cuda"


def _sections(man: dict, backend: str | None) -> tuple[dict, dict]:
    """The manifest's Hugging Face repos and zips for one backend. The "amd" section adds its own repos (BiRefNet) and
    names the zips the AMD path doesn't use (RMBG-2.0); the NVIDIA path reads "hf" and "zips" exactly as before."""
    hf, zips = dict(man["hf"]), dict(man["zips"])
    if (backend or active_backend()) == "rocm":
        amd = man.get("amd") or {}
        hf.update(amd.get("hf") or {})
        for name in amd.get("without_zips") or ():
            zips.pop(name, None)
    return hf, zips


def entries(man: dict | None = None, backend: str | None = None) -> list[Entry]:
    """Every file of a complete weights folder, as paths inside it (for this install's backend unless one is named)."""
    hf, zips = _sections(man or manifest(), backend)
    out = []
    for repo, sec in hf.items():
        base = snapshot_rel(repo, sec["revision"])
        out += [Entry(f"{base}/{rel}", f["size"], f["sha256"]) for rel, f in sec["files"].items()]
    for sec in zips.values():
        out += [Entry(f"{sec['dest']}/{rel}", f["size"], f["sha256"]) for rel, f in sec["files"].items()]
    return out


def model_folders(man: dict | None = None, backend: str | None = None) -> list[str]:
    """The folders a donor must hold no unlisted code in: each pinned snapshot and each zip's top folder."""
    hf, zips = _sections(man or manifest(), backend)
    out = [snapshot_rel(repo, sec["revision"]) for repo, sec in hf.items()]
    for sec in zips.values():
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


def zip_complete(models_dir: Path | str, name: str) -> bool:
    """Every file of one manifest zip (dinov3, RMBG-2.0, rtmpose) is in place with its size: setup downloads that zip
    again otherwise (so a file refused by check_downloaded comes back on the next run)."""
    sec = manifest()["zips"][name]
    root = Path(models_dir) / sec["dest"]
    for rel, f in sec["files"].items():
        try:
            if (root / rel).stat().st_size != f["size"]:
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

def _extras(donor: Path, listed: set[str], backend: str | None = None) -> list[str]:
    """Code-like files in the donor's model folders that the manifest doesn't list."""
    bad = []
    for folder in model_folders(backend=backend):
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


def _copy_checked(src: Path, dst: Path, sha: str, say=_quiet) -> None:
    """Copies src to dst; dst appears only when the bytes now at the target (re-read after they are written, not the
    donor's) are the pinned ones."""
    tmp = dst.with_name(dst.name + PART)
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            shutil.copyfileobj(fi, fo, 8 << 20)
            fo.flush()
            os.fsync(fo.fileno())
        if hash_file(tmp, say, dst.name) != sha:
            raise DonorRejected(f"{src.name} is not the pinned file once copied (it changed, or the copy is damaged)")
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _identity(st: os.stat_result) -> dict:
    """Who a file is, beyond its size and time: device and file index (the Windows file index on Windows), and the
    change/creation time. A link and the donor's name share all of it."""
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "ctime_ns": st.st_ctime_ns, "ino": st.st_ino,
            "dev": st.st_dev}


def _link(src: Path, dst: Path, sha: str, say=_quiet) -> bool:
    """Hard-links src to dst when that is possible (same drive, a plain file); True if done. The bytes are hashed
    through the new link before it is kept: a donor changed between its check and now (same size, time put back) fails
    here. On a mismatch the link is removed and False returned, so the caller copies (and checks that copy) instead."""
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
    try:
        ok = hash_file(tmp, say, dst.name) == sha
    except OSError:
        ok = False
    if not ok:
        tmp.unlink(missing_ok=True)
        return False
    os.replace(tmp, dst)
    return True


def link_allowed() -> bool:
    """Hard links are opt-in (EMESH_REUSE_LINK=1): a link shares the donor's file, a copy is this install's own."""
    return os.environ.get("EMESH_REUSE_LINK", "0").strip().lower() in ("1", "true", "yes", "on")


def adopt(donor: Path, target: Path, say=_quiet, link: bool | None = None) -> list[str]:
    """Checks donor against the manifest, then copies (or, with EMESH_REUSE_LINK=1, hard-links .safetensors on the same
    drive; every link is hashed through itself) every file this install is missing into target, and points each Hugging Face cache's refs/main at the pinned commit.
    Returns the files it linked. On DonorRejected nothing it added is left behind."""
    donor, target = Path(donor), Path(target)
    link = link_allowed() if link is None else link
    check = CheckFile(target)
    try:
        verify_donor(donor, check, say)
    finally:
        check.save()  # what was hashed is remembered either way, so a second look is fast
    added: list[Path] = []
    linked: list[str] = []
    try:
        for e in entries():
            src, dst = donor / e.rel, target / e.rel
            if dst.exists():
                try:
                    same = os.path.samefile(src, dst)
                except OSError:
                    same = False
                if same and link:
                    if hash_file(dst, say, dst.name) == e.sha256:   # the donor's file under this install's name
                        linked.append(e.rel)
                        continue
                    raise DonorRejected(f"{e.rel} is not the pinned file")
                if same:
                    dst.unlink()   # a link left by an earlier run, and links are off now: replaced by a checked copy
                else:
                    st = dst.stat()
                    if st.st_size == e.size and (check.known(dst, st) or hash_file(dst)) == e.sha256:
                        continue
                    dst.unlink()
            dst.parent.mkdir(parents=True, exist_ok=True)
            if link and e.rel.lower().endswith(LINKABLE) and _link(src, dst, e.sha256, say):
                linked.append(e.rel)
            else:
                if e.size > (64 << 20):
                    say(f"Copying {Path(e.rel).name} ({e.size >> 20} MB)")
                _copy_checked(src, dst, e.sha256, say)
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
    manifest_sha = {e.rel: e.sha256 for e in entries()}
    for rel in linked:
        st = (target / rel).stat()
        check.linked[rel] = {**_identity(st), "sha256": manifest_sha[rel]}
    check.donor = str(donor)
    check.save()
    return linked


class WeightsRefused(Exception):
    """A downloaded weights file is not the pinned one (it has been deleted), or one is missing after the download."""


def _remove_download(p: Path, root: Path) -> None:
    """Deletes a refused file. A Hugging Face cache entry may be a link to its blob: the blob goes too, but only when it
    lies inside this install's own weights folder."""
    try:
        if p.is_symlink():
            target = p.resolve()
            p.unlink(missing_ok=True)
            if target.is_relative_to(root.resolve()):
                target.unlink(missing_ok=True)
        else:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def check_downloaded(models_dir: Path | str, say=_quiet) -> int:
    """Run right after setup's downloads, before anything uses them: every file weights_manifest.json lists must be in
    this install's own weights folder with its pinned size and SHA-256. A file this install already hashed at the same
    size and time is not hashed again (CHECK_FILE); code and config files always are. On a mismatch the file is deleted
    (so the next setup downloads it afresh) and WeightsRefused raised. Returns how many files were hashed."""
    root = Path(models_dir)
    check = CheckFile(root)
    hashed = 0
    try:
        for e in entries():
            p = root / e.rel
            try:
                st = p.stat()
            except OSError:
                raise WeightsRefused(f"{e.rel} is missing after the download. Run setup again.") from None
            got = None
            if stat.S_ISREG(st.st_mode) and st.st_size == e.size:
                got = None if e.rel.lower().endswith(ALWAYS_HASH) else check.known(p, st)
                if got is None:
                    if e.size > (64 << 20):
                        say(f"Checking {Path(e.rel).name} ({e.size >> 20} MB) against its pinned SHA-256")
                    got = hash_file(p, say, Path(e.rel).name)
                    hashed += 1
            if got != e.sha256:
                check.hashes.pop(_key(p), None)
                _remove_download(p, root)
                what = (f"SHA-256 {got[:12]}..., expected {e.sha256[:12]}..." if got else
                        f"{st.st_size} bytes, expected {e.size}")
                raise WeightsRefused(f"Refused {e.rel}: it is not the pinned file ({what}). It has been deleted and "
                                     "nothing used it; run setup again to download it afresh.")
            if not e.rel.lower().endswith(ALWAYS_HASH):
                check.remember(p, st, got)
    finally:
        check.save()
    return hashed


def check_at_load(models_dir: Path | str, backend: str | None = None) -> None:
    """Run before the model loads: every code and config file the manifest lists that this weights folder holds must
    match, no unlisted code file may sit in a model folder, and every hard-linked file still shared with a donor is hashed
    again (see _linked_file_trusted). Raises WeightsNotTrusted otherwise."""
    root = Path(models_dir)
    listed = {e.rel for e in entries(backend=backend)}
    extra = [rel for rel in _extras(root, listed, backend)]
    if extra:
        raise WeightsNotTrusted(f"E.Mesh's weights folder has code files it doesn't ship: {', '.join(extra[:5])}. "
                                "Delete them, or run E.Mesh's setup again.")
    check = CheckFile(root)
    for e in entries(backend=backend):
        p = root / e.rel
        if e.rel.lower().endswith(ALWAYS_HASH):
            if p.is_file() and pins.sha256_file(p) != e.sha256:
                raise WeightsNotTrusted(f"{e.rel} in E.Mesh's weights folder is not the pinned file. "
                                        "Run E.Mesh's setup again.")
        elif e.rel in check.linked and p.is_file():
            if not _linked_file_trusted(p, check.linked[e.rel], e):
                raise WeightsNotTrusted(f"{e.rel} (linked from another E.Mesh) has changed. "
                                        "Run E.Mesh's setup again.")


def _linked_file_trusted(p: Path, rec: dict, e: Entry) -> bool:
    """A linked file is the donor's file under this install's name, so while it is still shared (more than one name)
    the cache can't vouch for it: whoever writes through the donor's name changes it and can put its size and time
    back. It is hashed every time then. Once it is this install's alone (the donor's name is gone), the recorded hash is
    trusted only while the file is the very file recorded (device, file index, size, times); anything else, or a
    missing or old record, is hashed."""
    st = p.stat()
    if st.st_size != e.size:
        return False
    if st.st_nlink <= 1 and rec.get("sha256") == e.sha256 and all(rec.get(k) == v for k, v in _identity(st).items()):
        return True
    return hash_file(p) == e.sha256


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
