"""A new E.Mesh install takes up the model weights another E.Mesh on this PC already downloaded (backend/emesh/weights.py,
setup.py reuse_weights) only after checking every file against weights_manifest.json; it copies (or hard-links the big
.safetensors) into its own folder and never writes into the other install's folder.

Everything is made in the test's own folder (fake weights: small files in the real layout, with a fake manifest made
from them); the owner's own emesh.local.json and models are only read, by the tests at the end.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

from emesh import config, pins, weights

REPO = Path(__file__).resolve().parents[1]
OWNER_MODELS = Path(r"C:\VibeArea\EVANI.Mesh\models")
MAIN, LARGE = "microsoft/TRELLIS.2-4B", "microsoft/TRELLIS-image-large"
PIPELINE = json.dumps({"args": {"models": {"sparse_structure_decoder": f"{LARGE}/ckpts/ss_dec",
                                           "shape_flow": "ckpts/shape_flow"}}}).encode()
HF_FILES = {
    MAIN: {"pipeline.json": PIPELINE, "ckpts/shape_flow.json": b'{"name": "flow"}',
           "ckpts/shape_flow.safetensors": b"S" * 4096},
    LARGE: {"ckpts/ss_dec.json": b'{"name": "dec"}', "ckpts/ss_dec.safetensors": b"D" * 2048},
}
ZIP_FILES = {
    "dinov3": ("MODELS", {"dinov3/config.json": b"{}", "dinov3/model.safetensors": b"V" * 3000,
                          "dinov3/README.md": b"readme"}),
    "RMBG-2.0": ("MODELS", {"RMBG-2.0/birefnet.py": b"class BiRefNet: pass\n", "RMBG-2.0/config.json": b'{"a": 1}',
                            "RMBG-2.0/model.safetensors": b"R" * 5000}),
    "rtmpose": ("rtmpose", {"v1/onnx/end2end.onnx": b"O" * 1000, "v1/onnx/pipeline.json": b"{}"}),
}


def _rec(data: bytes) -> dict:
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def fake_manifest() -> dict:
    return {
        "hf": {repo: {"revision": pins.HF_REVISIONS[repo], "files": {k: _rec(v) for k, v in files.items()}}
               for repo, files in HF_FILES.items()},
        "zips": {name: {"zip_sha256": "0" * 64, "dest": dest, "files": {k: _rec(v) for k, v in files.items()}}
                 for name, (dest, files) in ZIP_FILES.items()},
    }


@pytest.fixture(autouse=True)
def _fake_manifest(monkeypatch):
    monkeypatch.setattr(weights, "_manifest_cache", fake_manifest())
    monkeypatch.delenv("EMESH_REUSE_LINK", raising=False)


@pytest.fixture
def link_on(monkeypatch):
    monkeypatch.setenv("EMESH_REUSE_LINK", "1")


def make_weights(models: Path, skip: str | None = None, revisions: dict | None = None) -> Path:
    revs = revisions or pins.HF_REVISIONS
    for repo, files in HF_FILES.items():
        snap = models / weights.snapshot_rel(repo, revs[repo])
        for rel, data in files.items():
            if rel != skip:
                (snap / rel).parent.mkdir(parents=True, exist_ok=True)
                (snap / rel).write_bytes(data)
    for dest, files in ZIP_FILES.values():
        for rel, data in files.items():
            (models / dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (models / dest / rel).write_bytes(data)
    return models


def make_install(folder: Path, models: Path | None = None) -> Path:
    (folder / "backend" / "emesh").mkdir(parents=True)
    (folder / "emesh.cmd").write_text("@echo off\n")
    (folder / "backend" / "emesh" / "launcher.py").write_text("")
    if models:
        (folder / "emesh.local.json").write_text(json.dumps({"models_dir": str(models)}), encoding="utf-8")
    return folder


def tamper(path: Path, data: bytes | None = None) -> None:
    """Changes a file's bytes but keeps its size (a size check alone would miss it)."""
    old = path.read_bytes()
    new = data if data is not None else bytes([old[0] ^ 1]) + old[1:]
    assert len(new) == len(old)
    path.write_bytes(new)


def snapshot(folder: Path) -> list:
    return sorted((p.relative_to(folder).as_posix(), p.stat().st_mtime_ns, p.read_bytes()) for p in folder.rglob("*")
                  if p.is_file())


RMBG_PY = "MODELS/RMBG-2.0/birefnet.py"
RMBG_ST = "MODELS/RMBG-2.0/model.safetensors"
FLOW_ST = weights.snapshot_rel(MAIN, pins.HF_REVISIONS[MAIN]) + "/ckpts/shape_flow.safetensors"


# ---------------------------------------------------------------- what counts as a complete set, and where donors are

def test_complete_needs_every_file(tmp_path):
    assert weights.complete(make_weights(tmp_path / "a"))
    assert not weights.complete(make_weights(tmp_path / "b", skip="ckpts/shape_flow.safetensors"))
    assert not weights.complete(tmp_path / "none")


def test_only_the_pinned_revisions_count(tmp_path):
    """A set downloaded at another Hugging Face commit is not taken up: setup downloads the pinned one instead."""
    other = {repo: "0" * 40 for repo in pins.HF_REVISIONS}
    assert not weights.complete(make_weights(tmp_path / "old", revisions=other))
    assert weights.find_donor(tmp_path / "mine", [], [tmp_path / "old"]) is None
    c = make_weights(tmp_path / "c")
    (c / "MODELS" / "dinov3" / "model.safetensors").unlink()
    assert not weights.complete(c)


def test_finds_another_install_s_weights_but_never_its_own(tmp_path):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    make_weights(roots / "EVANI.Mesh" / "models")
    make_install(roots / "E.Mesh")  # an E.Mesh folder with no weights: skipped
    make_install(roots / "Other")  # not named like E.Mesh: never looked into
    make_weights(roots / "Other" / "models")
    own = tmp_path / "LocalAppData" / "E.Mesh" / "models"
    assert weights.find_donor(own, [roots]) == (roots / "EVANI.Mesh" / "models").resolve()
    assert weights.find_donor(roots / "EVANI.Mesh" / "models", [roots]) is None
    assert all("Other" not in str(c) for c in weights.candidates([roots]))
    # An install that keeps its weights elsewhere (its emesh.local.json models_dir) is followed there.
    elsewhere = make_weights(tmp_path / "D" / "weights")
    make_install(tmp_path / "p2" / "evani-mesh", elsewhere)
    assert weights.find_donor(own, [tmp_path / "p2"]) == elsewhere.resolve()
    # A plain folder that isn't an E.Mesh install is never looked into, only EMESH_REUSE_MODELS_FROM names folders.
    assert weights.find_donor(own, [tmp_path / "D"]) is None
    assert weights.find_donor(own, [], [tmp_path / "D" / "weights"]) == elsewhere.resolve()


# ---------------------------------------------------------------- every donor file checked

def test_a_clean_donor_is_accepted_and_becomes_this_install_s_own(tmp_path, link_on):
    donor = make_weights(tmp_path / "donor")
    before = snapshot(donor)
    own = tmp_path / "new" / "models"
    lines: list[str] = []
    assert weights.reuse(own, [], [donor], lines.append) == donor.resolve()
    assert weights.complete(own)
    assert snapshot(donor) == before  # the donor is only read
    assert not (donor / weights.CHECK_FILE).exists()
    for e in weights.entries():
        assert (own / e.rel).read_bytes() == (donor / e.rel).read_bytes()
        same = os.path.samefile(own / e.rel, donor / e.rel)
        # Code, configs and every small file are copies; only the .safetensors may be hard links (same drive here).
        assert same == e.rel.endswith(".safetensors"), e.rel
    for repo, rev in pins.HF_REVISIONS.items():
        assert (own / "hf" / "hub" / f"models--{repo.replace('/', '--')}" / "refs" / "main").read_text() == rev
    check = json.loads((own / weights.CHECK_FILE).read_text(encoding="utf-8"))
    assert set(check["linked"]) == {e.rel for e in weights.entries() if e.rel.endswith(".safetensors")}
    weights.check_at_load(own)
    assert any("Took up the checked weights" in line for line in lines)


def test_copy_is_the_default_and_link_is_opt_in(tmp_path, monkeypatch):
    assert not weights.link_allowed()
    for v in ("1", "true", "On"):
        monkeypatch.setenv("EMESH_REUSE_LINK", v)
        assert weights.link_allowed()
    for v in ("0", "", "off", "no"):
        monkeypatch.setenv("EMESH_REUSE_LINK", v)
        assert not weights.link_allowed()
    monkeypatch.delenv("EMESH_REUSE_LINK")
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    assert weights.reuse(own, [], [donor]) is not None
    assert not any(os.path.samefile(own / e.rel, donor / e.rel) for e in weights.entries())


def test_link_off_copies_everything(tmp_path, monkeypatch):
    monkeypatch.setenv("EMESH_REUSE_LINK", "0")
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    assert weights.reuse(own, [], [donor]) is not None
    assert not any(os.path.samefile(own / e.rel, donor / e.rel) for e in weights.entries())
    assert json.loads((own / weights.CHECK_FILE).read_text(encoding="utf-8"))["linked"] == {}


@pytest.mark.parametrize("rel", [RMBG_PY, RMBG_ST, FLOW_ST, "MODELS/RMBG-2.0/config.json"])
def test_a_tampered_donor_file_rejects_the_whole_donor(tmp_path, rel):
    donor = make_weights(tmp_path / "donor")
    tamper(donor / rel)
    own = tmp_path / "own"
    lines: list[str] = []
    assert weights.reuse(own, [], [donor], lines.append) is None
    assert not [p for p in own.rglob("*") if p.is_file() and p.name != weights.CHECK_FILE]  # nothing taken
    assert any("Not using" in line and "not the pinned file" in line for line in lines)
    with pytest.raises(weights.DonorRejected):
        weights.adopt(donor, own)


@pytest.mark.parametrize("extra", ["MODELS/RMBG-2.0/evil.py", "MODELS/RMBG-2.0/sub/helper.py",
                                   "MODELS/dinov3/pytorch_model.bin",
                                   weights.snapshot_rel(MAIN, pins.HF_REVISIONS[MAIN]) + "/ckpts/x.py"])
def test_an_extra_code_file_rejects_the_donor(tmp_path, extra):
    donor = make_weights(tmp_path / "donor")
    (donor / extra).parent.mkdir(parents=True, exist_ok=True)
    (donor / extra).write_text("import os\n")
    with pytest.raises(weights.DonorRejected, match="code files"):
        weights.adopt(donor, tmp_path / "own")
    assert not (tmp_path / "own" / "MODELS").exists()


def test_extra_harmless_files_are_ignored_and_not_copied(tmp_path):
    donor = make_weights(tmp_path / "donor")
    (donor / "MODELS" / "RMBG-2.0" / "notes.txt").write_text("hi")
    (donor / "hf" / "modules" / "transformers_modules" / "x.py").parent.mkdir(parents=True)
    (donor / "hf" / "modules" / "transformers_modules" / "x.py").write_text("old copy")  # not a model folder
    own = tmp_path / "own"
    assert weights.reuse(own, [], [donor]) is not None
    assert not (own / "MODELS" / "RMBG-2.0" / "notes.txt").exists() and not (own / "hf" / "modules").exists()


def test_a_bad_donor_is_skipped_for_the_next_good_one(tmp_path):
    bad, good = make_weights(tmp_path / "bad"), make_weights(tmp_path / "good")
    tamper(bad / RMBG_PY)
    assert weights.reuse(tmp_path / "own", [], [bad, good]) == good.resolve()


def test_the_check_file_is_this_install_s_and_never_the_donor_s(tmp_path, monkeypatch):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    tamper(donor / RMBG_ST)
    # A donor's own record claiming its files are fine is never read.
    fake = weights.CheckFile(donor)
    for e in weights.entries():
        fake.remember(donor / e.rel, (donor / e.rel).stat(), e.sha256)
    fake.save()
    with pytest.raises(weights.DonorRejected):
        weights.adopt(donor, own)


def test_a_second_check_is_fast_but_code_is_always_hashed(tmp_path, monkeypatch):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    weights.verify_donor(donor, weights.CheckFile(own))  # nothing saved: the first look hashes everything
    check = weights.CheckFile(own)
    weights.verify_donor(donor, check)
    check.save()
    hashed: list[str] = []
    real = weights.hash_file
    monkeypatch.setattr(weights, "hash_file", lambda p, *a, **k: hashed.append(p.name) or real(p, *a, **k))
    weights.verify_donor(donor, weights.CheckFile(own))
    assert sorted(hashed) == sorted(Path(e.rel).name for e in weights.entries() if e.rel.endswith((".py", ".json")))
    # A big file changed (same size, new time): hashed again and refused.
    tamper(donor / RMBG_ST)
    hashed.clear()
    with pytest.raises(weights.DonorRejected, match="not the pinned file"):
        weights.verify_donor(donor, weights.CheckFile(own))
    assert "model.safetensors" in hashed


# ---------------------------------------------------------------- checked again when the model loads

def test_check_at_load_catches_changed_code_extra_code_and_a_changed_link(tmp_path, link_on):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    weights.reuse(own, [], [donor])
    weights.check_at_load(own)
    tamper(own / RMBG_PY)
    with pytest.raises(weights.WeightsNotTrusted, match="birefnet.py"):
        weights.check_at_load(own)
    tamper(own / RMBG_PY)  # flipped back
    weights.check_at_load(own)
    (own / "MODELS" / "RMBG-2.0" / "extra.py").write_text("x")
    with pytest.raises(weights.WeightsNotTrusted, match="code files"):
        weights.check_at_load(own)
    (own / "MODELS" / "RMBG-2.0" / "extra.py").unlink()
    tamper(donor / FLOW_ST)  # written in place through the donor's name: the linked file changes too
    with pytest.raises(weights.WeightsNotTrusted, match="has changed"):
        weights.check_at_load(own)


def _swap_in_place(path: Path, byte: int = 0) -> None:
    """Same size, different bytes, modification time put back: what a size+time check can't see."""
    st = path.stat()
    old = path.read_bytes()
    with open(path, "r+b") as f:
        f.write(bytes([old[byte] ^ 1]))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_mtime_ns == st.st_mtime_ns and path.stat().st_size == st.st_size


def test_an_in_place_donor_edit_with_the_time_restored_is_caught_at_the_next_load(tmp_path, link_on):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    assert weights.reuse(own, [], [donor]) is not None
    weights.check_at_load(own)
    _swap_in_place(donor / FLOW_ST)  # through the donor's name: the linked file is the same file
    assert (own / FLOW_ST).read_bytes() == (donor / FLOW_ST).read_bytes()
    with pytest.raises(weights.WeightsNotTrusted, match="has changed"):
        weights.check_at_load(own)


def test_an_in_place_edit_through_this_install_s_name_is_caught_too(tmp_path, link_on):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    weights.reuse(own, [], [donor])
    _swap_in_place(own / RMBG_ST)
    with pytest.raises(weights.WeightsNotTrusted, match="has changed"):
        weights.check_at_load(own)


def test_the_link_record_holds_the_file_identity_and_hash(tmp_path, link_on):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    weights.reuse(own, [], [donor])
    rec = json.loads((own / weights.CHECK_FILE).read_text(encoding="utf-8"))["linked"][FLOW_ST]
    st = (own / FLOW_ST).stat()
    want = {e.rel: e.sha256 for e in weights.entries()}[FLOW_ST]
    assert rec["sha256"] == want and rec["ino"] == st.st_ino and rec["dev"] == st.st_dev
    assert rec["size"] == st.st_size and rec["mtime_ns"] == st.st_mtime_ns


def test_a_link_no_longer_shared_is_trusted_from_its_record_only_while_it_is_the_recorded_file(tmp_path, link_on,
                                                                                               monkeypatch):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    weights.reuse(own, [], [donor])
    (donor / FLOW_ST).unlink()  # the donor lets go of its name: this install's file is its own alone
    hashed: list[str] = []
    real = weights.hash_file
    monkeypatch.setattr(weights, "hash_file", lambda p, *a, **k: hashed.append(Path(p).name) or real(p, *a, **k))
    weights.check_at_load(own)
    assert "shape_flow.safetensors" not in hashed  # alone, and the very file recorded: the record is enough
    info = json.loads((own / weights.CHECK_FILE).read_text(encoding="utf-8"))
    info["linked"][FLOW_ST]["sha256"] = ""  # a missing or old hash is never trusted: hashed again (and still fine)
    (own / weights.CHECK_FILE).write_text(json.dumps(info), encoding="utf-8")
    weights.check_at_load(own)
    assert "shape_flow.safetensors" in hashed
    _swap_in_place(own / FLOW_ST)
    with pytest.raises(weights.WeightsNotTrusted, match="has changed"):
        weights.check_at_load(own)


def test_a_donor_swapped_between_the_check_and_the_link_is_rejected(tmp_path, link_on, monkeypatch):
    """Same size, time put back, other bytes, in the gap between verify_donor and os.link: the link is hashed, found
    wrong and removed; the copy that follows is checked too; the donor is refused and nothing is kept."""
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    real_link = os.link
    swapped: list[str] = []

    def swap_then_link(src, dst, *a, **k):
        if not swapped and str(src).endswith("shape_flow.safetensors"):
            swapped.append(str(src))
            _swap_in_place(Path(src))
        return real_link(src, dst, *a, **k)

    monkeypatch.setattr(weights.os, "link", swap_then_link)
    lines: list[str] = []
    assert weights.reuse(own, [], [donor], lines.append) is None
    assert swapped
    assert not [p for p in own.rglob("*") if p.is_file() and p.name != weights.CHECK_FILE]  # no link, no part file
    assert any("Not using" in line for line in lines)


def test_a_bad_link_falls_back_to_a_checked_copy_when_the_donor_is_fine(tmp_path, link_on, monkeypatch):
    """The link made holds wrong bytes (a stand-in for any swap seen only through the link): it is removed and the
    donor's good bytes are copied, so the install still takes the donor up, with that file unlinked."""
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    real_link = os.link

    def bad_link(src, dst, *a, **k):
        if str(src).endswith("shape_flow.safetensors"):
            Path(dst).write_bytes(b"X" * Path(src).stat().st_size)  # a different file with the wrong bytes
            return None
        return real_link(src, dst, *a, **k)

    monkeypatch.setattr(weights.os, "link", bad_link)
    assert weights.reuse(own, [], [donor]) is not None
    assert (own / FLOW_ST).read_bytes() == (donor / FLOW_ST).read_bytes()
    assert not os.path.samefile(own / FLOW_ST, donor / FLOW_ST)
    assert os.path.samefile(own / RMBG_ST, donor / RMBG_ST)
    linked = json.loads((own / weights.CHECK_FILE).read_text(encoding="utf-8"))["linked"]
    assert FLOW_ST not in linked and RMBG_ST in linked
    weights.check_at_load(own)


def test_copy_mode_hashes_the_bytes_at_the_target_not_the_donor(tmp_path, monkeypatch):
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    real = weights.hash_file
    seen: list[Path] = []

    def hash_target(p, *a, **k):
        p = Path(p)
        if p.name.endswith(weights.PART):
            seen.append(p)
        return real(p, *a, **k)

    monkeypatch.setattr(weights, "hash_file", hash_target)
    assert weights.reuse(own, [], [donor]) is not None
    assert len(seen) == len(weights.entries()) and all(own in p.parents for p in seen)  # hashed where written


def test_copy_mode_refuses_target_bytes_that_are_not_the_pinned_ones(tmp_path, monkeypatch):
    """The donor is fine all through; the file written at the target is damaged: it must not be kept."""
    donor = make_weights(tmp_path / "donor")
    own = tmp_path / "own"
    real = weights.hash_file
    done: list[Path] = []

    def damage_then_hash(p, *a, **k):
        p = Path(p)
        if p.name == "model.safetensors" + weights.PART and not done:
            done.append(p)
            with open(p, "r+b") as f:
                f.write(b"\xff")
        return real(p, *a, **k)

    monkeypatch.setattr(weights, "hash_file", damage_then_hash)
    assert weights.reuse(own, [], [donor]) is None
    assert done
    assert not [p for p in own.rglob("*") if p.is_file() and p.name != weights.CHECK_FILE]


def test_check_at_load_passes_on_a_normal_download(tmp_path):
    weights.check_at_load(make_weights(tmp_path / "m"))  # nothing linked, every code file pinned


# ---------------------------------------------------------------- setup's step

@pytest.fixture
def setup_mod(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path / "emesh.local.json")
    monkeypatch.delenv("EMESH_MODELS_DIR", raising=False)
    monkeypatch.delenv("EMESH_REUSE_MODELS_FROM", raising=False)
    spec = importlib.util.spec_from_file_location("emesh_setup_under_test", REPO / "setup" / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _settings(models: Path, roots: list[Path]) -> config.Settings:
    return config.Settings(models_dir=models, outputs_dir=models.parent / "out", port=8959, project_roots=roots,
                           blender=models.parent / "blender.exe")


def test_setup_takes_up_checked_weights_into_its_own_folder(setup_mod, tmp_path):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    donor = make_weights(roots / "EVANI.Mesh" / "models")
    before = snapshot(donor)
    own = tmp_path / "new" / "models"
    assert setup_mod.reuse_weights(_settings(own, [roots])) is True
    assert weights.complete(own)
    assert not config.LOCAL_CONFIG.exists()  # models_dir stays this install's own; nothing points at the donor
    assert snapshot(donor) == before
    # A second setup run: its own set is complete, the usual step fetches nothing.
    assert setup_mod.reuse_weights(_settings(own, [roots])) is False


def test_setup_downloads_as_usual_when_the_donor_was_changed(setup_mod, tmp_path):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    donor = make_weights(roots / "EVANI.Mesh" / "models")
    tamper(donor / RMBG_PY)
    own = tmp_path / "new" / "models"
    assert setup_mod.reuse_weights(_settings(own, [roots])) is False
    assert not (own / "MODELS").exists()


@pytest.fixture
def own_repo_models(setup_mod, tmp_path, monkeypatch):
    """Points config.REPO at a temp folder so the legacy-shared test never writes into the real models folder."""
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    monkeypatch.setattr(config, "REPO", fake_repo)
    return fake_repo / "models"


def test_an_old_shared_setting_is_replaced_by_a_checked_copy(setup_mod, own_repo_models, tmp_path):
    """An older setup pointed models_dir at another install's folder: this install gets its own folder back and takes
    that folder's weights up only after checking them."""
    donor = make_weights(tmp_path / "donor")
    before = snapshot(donor)
    config.write_local({"models_dir": str(donor), "models_shared": True})
    s = _settings(donor, [])
    assert setup_mod.reuse_weights(s) is True
    assert s.models_dir == own_repo_models.resolve() and weights.complete(own_repo_models)
    local = json.loads(config.LOCAL_CONFIG.read_text(encoding="utf-8"))
    assert local["models_shared"] is False and local["models_dir"] == ""
    assert snapshot(donor) == before


def test_an_old_shared_setting_gets_its_own_folder(setup_mod, own_repo_models, tmp_path):
    donor = make_weights(tmp_path / "donor")
    tamper(donor / RMBG_PY)
    config.write_local({"models_dir": str(donor), "models_shared": True})
    s = _settings(donor, [])
    assert setup_mod.reuse_weights(s) is False  # the usual download step runs...
    assert s.models_dir == own_repo_models.resolve()  # ...into this install's own folder, not the other one
    assert json.loads(config.LOCAL_CONFIG.read_text(encoding="utf-8"))["models_shared"] is False


def test_evani_app_s_own_install_reuses_only_a_donor_it_names(setup_mod, tmp_path, monkeypatch):
    roots = tmp_path / "projects"
    make_install(roots / "EVANI.Mesh")
    donor = make_weights(roots / "EVANI.Mesh" / "models")
    own = tmp_path / "install" / "models"
    monkeypatch.setenv("EMESH_MODELS_DIR", str(own))
    assert setup_mod.reuse_weights(_settings(own, [roots])) is False  # project roots are not searched
    assert not own.exists()
    monkeypatch.setenv("EMESH_REUSE_MODELS_FROM", str(roots / "EVANI.Mesh"))
    assert setup_mod.reuse_weights(_settings(own, [roots])) is True
    assert weights.complete(own) and not config.LOCAL_CONFIG.exists()


def test_own_complete_weights_keep_the_usual_step(setup_mod, tmp_path):
    own = make_weights(tmp_path / "own")
    assert setup_mod.reuse_weights(_settings(own, [])) is False


# ---------------------------------------------------------------- a fresh download is hashed before first use

ALL_FILES = sum(len(f) for f in HF_FILES.values()) + sum(len(f) for _, f in ZIP_FILES.values())
CODE_FILES = sum(1 for e in fake_manifest()["hf"].values() for r in e["files"] if r.endswith((".py", ".json"))) + \
    sum(1 for _, f in ZIP_FILES.values() for r in f if r.endswith((".py", ".json")))


def test_a_fresh_download_is_hashed_file_by_file_and_remembered(tmp_path):
    own = make_weights(tmp_path / "m")
    assert weights.check_downloaded(own) == ALL_FILES
    # The next setup run hashes only the code and config files again; the big files are known by size and time.
    assert weights.check_downloaded(own) == CODE_FILES
    weights.check_at_load(own)


@pytest.mark.parametrize("rel", [FLOW_ST, RMBG_ST, RMBG_PY, "rtmpose/v1/onnx/end2end.onnx",
                                 weights.snapshot_rel(MAIN, pins.HF_REVISIONS[MAIN]) + "/pipeline.json"])
def test_a_tampered_downloaded_file_is_refused_and_deleted(tmp_path, rel):
    own = make_weights(tmp_path / "m")
    tamper(own / rel)  # same size: only the hash can tell
    with pytest.raises(weights.WeightsRefused, match=r"^Refused ") as e:
        weights.check_downloaded(own)
    assert "not the pinned file" in str(e.value) and "deleted" in str(e.value)
    assert not (own / rel).exists()
    assert (own / RMBG_PY if rel != RMBG_PY else own / FLOW_ST).exists()  # only the refused file goes


def test_a_file_tampered_after_it_was_checked_is_still_caught_by_size_or_time(tmp_path):
    own = make_weights(tmp_path / "m")
    weights.check_downloaded(own)
    st = (own / FLOW_ST).stat()
    tamper(own / FLOW_ST)  # new bytes, new time: the remembered hash no longer vouches for it
    os.utime(own / FLOW_ST, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    with pytest.raises(weights.WeightsRefused, match="Refused"):
        weights.check_downloaded(own)
    assert not (own / FLOW_ST).exists()


def test_a_downloaded_file_of_the_wrong_size_is_refused_and_deleted(tmp_path):
    own = make_weights(tmp_path / "m")
    (own / RMBG_ST).write_bytes(b"R" * 10)
    with pytest.raises(weights.WeightsRefused, match=r"Refused .*10 bytes"):
        weights.check_downloaded(own)
    assert not (own / RMBG_ST).exists()


def test_a_missing_file_after_the_download_stops_setup(tmp_path):
    own = make_weights(tmp_path / "m", skip="ckpts/shape_flow.safetensors")
    with pytest.raises(weights.WeightsRefused, match="missing"):
        weights.check_downloaded(own)


def test_a_refused_cache_link_takes_its_blob_with_it(tmp_path):
    """With symlinks on, a Hugging Face cache file is a link to its blob: both go."""
    own = make_weights(tmp_path / "m")
    blob = own / "hf" / "hub" / "models--microsoft--TRELLIS.2-4B" / "blobs" / "abc"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"X" * 4096)  # the right size, the wrong bytes
    (own / FLOW_ST).unlink()
    try:
        os.symlink(blob, own / FLOW_ST)
    except OSError:
        pytest.skip("symlinks are not allowed for this user")
    with pytest.raises(weights.WeightsRefused):
        weights.check_downloaded(own)
    assert not (own / FLOW_ST).is_symlink() and not blob.exists()


def test_setup_s_weights_step_refuses_a_tampered_download(setup_mod, tmp_path, monkeypatch):
    own = tmp_path / "models"
    calls = []

    def fake_download(cmd, env=None, cwd=None):  # stands in for the Hugging Face download
        calls.append(cmd)
        make_weights(own)
        tamper(own / FLOW_ST)

    monkeypatch.setattr(setup_mod, "run", fake_download)
    monkeypatch.setattr(setup_mod, "step_extra_models", lambda s: None)
    monkeypatch.setattr(setup_mod, "step_pose_model", lambda s: None)
    with pytest.raises(SystemExit) as e:
        setup_mod.step_weights(_settings(own, []))
    assert str(e.value).startswith("[setup] Refused ") and FLOW_ST in str(e.value)
    assert not (own / FLOW_ST).exists()
    # The download script is given pipeline.json's pinned hash, and it checks that file before it reads it.
    assert calls[0][-1] == fake_manifest()["hf"][MAIN]["files"]["pipeline.json"]["sha256"]


def test_setup_s_weights_step_passes_a_clean_download(setup_mod, tmp_path, monkeypatch):
    own = tmp_path / "models"
    monkeypatch.setattr(setup_mod, "run", lambda cmd, env=None, cwd=None: make_weights(own))
    monkeypatch.setattr(setup_mod, "step_extra_models", lambda s: None)
    monkeypatch.setattr(setup_mod, "step_pose_model", lambda s: None)
    setup_mod.step_weights(_settings(own, []))
    assert weights.complete(own)


def _fake_hf_hub(tmp_path: Path, served: dict[str, bytes]) -> Path:
    """A stand-in huggingface_hub that 'downloads' from memory into a cache folder (nothing reaches the network)."""
    pkg = tmp_path / "stub" / "huggingface_hub"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "import json, os\nfrom pathlib import Path\n"
        "class constants:\n    HF_HUB_CACHE = os.path.join(os.environ['HF_HOME'], 'hub')\n"
        f"SERVED = {{k: bytes.fromhex(v) for k, v in {json.dumps({k: v.hex() for k, v in served.items()})}.items()}}\n"
        "def hf_hub_download(repo, name, revision):\n"
        "    p = Path(constants.HF_HUB_CACHE) / repo / revision / name\n"
        "    p.parent.mkdir(parents=True, exist_ok=True)\n"
        "    p.write_bytes(SERVED[f'{repo}/{name}'])\n"
        "    return str(p)\n", encoding="utf-8")
    (pkg / "utils.py").write_text("class EntryNotFoundError(Exception):\n    pass\n", encoding="utf-8")
    return pkg.parent


def test_the_download_script_refuses_a_changed_pipeline_json_before_reading_it(setup_mod, tmp_path):
    import subprocess
    import sys
    good = HF_FILES[MAIN]["pipeline.json"]
    bad = json.dumps({"args": {"models": {"x": "evil/repo/ckpts/x"}}}).encode()
    stub = _fake_hf_hub(tmp_path, {f"{MAIN}/pipeline.json": bad})
    env = {**os.environ, "PYTHONPATH": str(stub), "HF_HOME": str(tmp_path / "hf")}
    r = subprocess.run([sys.executable, "-c", setup_mod.HF_SCRIPT, MAIN, json.dumps(pins.HF_REVISIONS),
                        hashlib.sha256(good).hexdigest()], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "Refused" in r.stderr and "pipeline.json" in r.stderr
    assert not list((tmp_path / "hf").rglob("pipeline.json"))  # deleted, never parsed


# ---------------------------------------------------------------- the real manifest

def test_the_manifest_matches_the_pins(monkeypatch):
    monkeypatch.setattr(weights, "_manifest_cache", None)
    man = weights.manifest()
    assert {repo: sec["revision"] for repo, sec in man["hf"].items()} == pins.HF_REVISIONS
    zips = {name: sec["zip_sha256"] for name, sec in man["zips"].items()}
    assert zips == {**{n: p["sha256"] for n, p in pins.EXTRA_MODELS.items()}, "rtmpose": pins.RTMPOSE_SHA256}
    assert {sec["dest"] for sec in man["zips"].values()} == {"MODELS", "rtmpose"}
    files = man["hf"][MAIN]["files"]
    assert "pipeline.json" in files
    for sec in man["hf"].values():
        for rel in sec["files"]:
            if rel.endswith(".safetensors"):
                assert rel[:-len(".safetensors")] + ".json" in sec["files"]
    for name in pins.EXTRA_MODELS:
        listed = man["zips"][name]["files"]
        assert f"{name}/model.safetensors" in listed and f"{name}/config.json" in listed
    assert "RMBG-2.0/birefnet.py" in man["zips"]["RMBG-2.0"]["files"]
    assert any(r.endswith("end2end.onnx") for r in man["zips"]["rtmpose"]["files"])
    assert all(len(f["sha256"]) == 64 for e in man["hf"].values() for f in e["files"].values())


def test_the_manifest_names_every_model_in_the_pinned_pipeline(monkeypatch):
    """pipeline.json (hash-checked against the manifest) names exactly the models the manifest lists."""
    monkeypatch.setattr(weights, "_manifest_cache", None)
    man = weights.manifest()
    p = OWNER_MODELS / weights.snapshot_rel(MAIN, pins.HF_REVISIONS[MAIN]) / "pipeline.json"
    if not p.is_file():
        pytest.skip("no E.Mesh weights on this PC")
    assert pins.sha256_file(p) == man["hf"][MAIN]["files"]["pipeline.json"]["sha256"]
    want = {f"{MAIN}/pipeline.json"}
    for path in json.loads(p.read_text(encoding="utf-8"))["args"]["models"].values():
        full = path if path.startswith(LARGE) else f"{MAIN}/{path}"
        for ext in (".json", ".safetensors"):
            want.add(full + ext)
    have = {f"{repo}/{rel}" for repo, sec in man["hf"].items() for rel in sec["files"]}
    assert have == want


def test_the_real_weights_on_this_pc_match_the_manifest(monkeypatch):
    """Read only: every code and config file of the owner's own weights matches, every big file has its size (the
    big files' hashes were checked when the manifest was made, and by the end-to-end install check)."""
    monkeypatch.setattr(weights, "_manifest_cache", None)
    if not (OWNER_MODELS / "hf").exists():
        pytest.skip("no E.Mesh weights on this PC")
    assert weights.complete(OWNER_MODELS)
    weights.check_at_load(OWNER_MODELS)


def test_a_refused_file_in_a_model_zip_brings_that_zip_back_on_the_next_run(setup_mod, tmp_path, monkeypatch):
    own = make_weights(tmp_path / "m")
    assert all(weights.zip_complete(own, n) for n in ZIP_FILES)
    tamper(own / "rtmpose/v1/onnx/pipeline.json")
    with pytest.raises(weights.WeightsRefused):
        weights.check_downloaded(own)
    assert not weights.zip_complete(own, "rtmpose") and weights.zip_complete(own, "dinov3")
    fetched = []
    monkeypatch.setattr(setup_mod, "fetch_checked", lambda urls, dest, sha, what: fetched.append(what) or
                        (_ for _ in ()).throw(SystemExit("stop here")))
    with pytest.raises(SystemExit, match="stop here"):
        setup_mod.step_pose_model(_settings(own, []))
    assert fetched == ["the RTMPose download"]
    setup_mod.step_extra_models(_settings(own, []))  # complete: nothing fetched
    assert fetched == ["the RTMPose download"]
