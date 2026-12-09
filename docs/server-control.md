# Install, Start and Stop from the E.Mesh tab

The E.Mesh tab installs, starts and stops the local server with no terminal. emesh.cmd keeps working by hand
(`emesh`, `emesh setup`), and a server started that way is found and can be stopped from the tab.

## The launcher: `emesh ctl <verb>`

`emesh.cmd ctl status | start | stop | install` runs `backend/emesh/launcher.py` with whichever Python the PC has
(standard library only). On a PC with no Python, `ctl install` first fetches uv, which brings Python 3.11.
Each call prints one line of JSON (the last line of its output) and returns within a couple of seconds:

| verb | what it does |
|---|---|
| status | looks at the port and the launcher's own files; no side effects except noting a crash it finds |
| start | starts `python -m emesh.server` hidden and detached, unless one is already running or starting (then `already: true`) |
| stop | ends the whole process tree at once (`taskkill /T /F`, then any survivor by PID): server, TRELLIS.2 worker on the graphics card, Blender, the converter. Running jobs end with it (they show as stopped). Also ends an install in progress |
| install | starts `setup/setup.py` (hardware check first) in a hidden process and returns; follow it with status |

Answer fields: `ok`, `state` (`not-installed`, `installing`, `install-failed`, `cant-run`, `stopped`, `starting`,
`running`, `error`), `port`, `pid`, `message` (plain words), `last` (`"stopped"`, `"crashed"` or null: how it last
ended), `install` (`{step, steps, pct, text, log_tail}` or null), `download` (the download size in words), `busy`,
`already` (start), `killed` (PID list, stop), `port_free`, `seconds` (stop).

The launcher can only start the E.Mesh server or E.Mesh's own setup; it takes no command, path or environment from
its caller. `--port` and `--engine mock` exist for tests only; Evani.App passes the verb alone. The server stays on
127.0.0.1.

State files live in `outputs/service/`: `server-<port>.json` (written by the server as it starts, removed on a clean
exit, so one left behind by a dead server means it crashed), `launcher-<port>.json` (starting, stopping, stopped and
how), `install.json` and `install.log`.

## Stop without Evani.App's hook

The tab can stop a running server through its file mailbox: a `stop` request in `.evani/tabs/emesh/requests/`.
The server writes a last `status.json` saying `stopped`, ends its children by PID and exits. The web page served by
the server can stop it with `POST /api/shutdown` and the header `X-EMesh: stop` (another web page can't send it).
The mailbox is only tried while the server's heartbeat is live: an install, or a server still starting, has no reader,
so a Stop Evani.App refuses there stays refused in its own words.

## A refused Start, Stop or Install (tab 0.5.5)

One rule for every state (running, starting, installing, the installer getting ready, stopped, error, not installed),
with or without Evani.App's launcher and with or without a mailbox file:
- **Where**: in the centred card's hint line while a card covers the work area (it hides the actions bar and `#msg`);
  with no card (E.Mesh running, where Stop is the only server button) in a small notice right under Stop, above
  everything (the actions bar may be under Convert to code, or far down at narrow widths). Never in `#msg`.
- **Which words**: Evani.App's own refusal (busy, needs a click, can't run here, ...). When it refused Stop and the
  mailbox can't be used either, still Evani.App's words; the mailbox's own line only shows when there is no launcher.
- **How long**: until a later Start, Stop or Install is answered, the state moves on by itself (the first state after
  the refusal is noted; any other one clears the words, e.g. install-failed after a refused Stop install), or the owner
  hides them with ×. While an action is on its way the old words step aside. A refused action puts back the card it
  replaced (no "Stopping…" or "Starting…" left behind).

## Evani.App's side (its contract: `src/shared/emeshService.ts` and `src/main/emeshServiceCore.ts` there)

Evani.App gives the built-in E.Mesh tab (and only it) `evani.service.status()`, `start()`, `stop()` and `install()`;
the tab checks each with `typeof evani.service?.<verb> === 'function'` and keeps Start/Install greyed out, with how to
start by hand, where one is missing (Stop then works through the mailbox). `tab/tab.json` declares the ability.

- **The command**: exactly `cmd.exe /d /s /c ""<E.Mesh folder>\emesh.cmd" ctl <verb>"` (verbatim arguments), hidden, from
  E.Mesh's folder, at most 30 s (install: 10 min, then Evani.App holds it as "installing" and ends its job tree on Stop
  or after 45 min). The folder is the one the owner picks in Settings › Tabs › E.Mesh (here `C:\VibeArea\EVANI.Mesh`),
  else `%LOCALAPPDATA%\E.Mesh`. Evani.App doesn't carry E.Mesh's files: Install fetches them first where they're missing
  (see "Install on a PC with no E.Mesh files yet" below).
- **Start, Stop, Install** need a real click in the visible tab (a refusal rejects with code -32007); **status** needs
  none and is asked at most once a second. Never at Evani.App's own start.
- **The answer**: the *last non-empty line* of what the command prints, as JSON (a size-capped object); the exit code is
  not looked at. Status and Stop are read through a pipe (so nothing the launcher leaves running may hold it open); Start
  and Install are detached and their line is redirected to a file, and that call ends when cmd.exe does (so
  `emesh.cmd ctl start` exits while the server lives on). Evani.App passes on only the known fields, type-checked
  (`ok` must be exactly true; an unknown `state` becomes `error`): `ok, state, port, pid, message, last, install{step,
  steps, pct, text, log_tail}, already, killed, busy, download, log_tail, port_free, seconds`. A refusal of Evani.App's
  own rejects with an Error that has `code` (-32009 busy, -32014 this PC can't run it, -32015 the folder isn't usable or
  has no E.Mesh files, -32016 no readable answer) and plain words in `message`, which the tab shows as they are.
- **The environment** is small: Windows' own variables, `EMESH_*` and `CUDA_PATH*`. No proxy settings and no HF_TOKEN
  (E.Mesh's downloads don't need a token). `EMESH_PROJECT_ROOTS` is added from Evani.App's project list: the parent
  folder of each project, `;`-separated, ahead of any value the owner set. E.Mesh reads it (`config.project_roots`) and
  looks in `<root>\*\.evani\tabs\emesh` for every project's saved models and mailbox. Unset, it is E.Mesh's own parent
  folder, as before. `ctl start` hands the environment on to the server.
- **Install and Stop**: E.Mesh's install worker leaves Evani.App's install job on purpose, so Evani.App's own Stop cannot
  end it; `ctl stop` does (the worker, setup.py, pip, downloads: the whole tree), and the tab shows **Stop install** while
  the install runs. While Evani.App's installer is still getting ready (before E.Mesh's own install shows steps) the tab
  holds "Installing" for up to 10 minutes.

## Install on a PC with no E.Mesh files yet (tab 0.5.7)

E.Mesh is one install for the whole of Evani.App. Why Install dead-ended on 8 Dec 2026: Evani.App stopped taking a project
folder that holds E.Mesh by itself (its 0ac6c9609, TOOL-47: such a folder was only *suggested* in Settings) and only looked
in its own `%LOCALAPPDATA%\E.Mesh`, which was empty; with no way to get E.Mesh's files there, Install could only refuse
("E.Mesh's own files aren't in Evani.App's E.Mesh folder ... click Use this folder in Settings").

- **An E.Mesh already on the PC** (Evani.App's side): on the owner's Install or Start click, Evani.App takes up the E.Mesh
  folder it would have suggested and remembers it; no trip to Settings. `ctl install` on a folder that is already set up
  does nothing and answers `stopped` with `already: true` ("E.Mesh is already installed. Click Start to use it.").
- **No E.Mesh at all** (Evani.App's side, reference `tools/emesh-fetch.mjs`, tested by `node tests/fetch_bootstrap.mjs
  [--online]`): Install gets E.Mesh's files from its GitHub address (`git clone --depth 1` when git exists, else GitHub's
  zip of main), into a new empty folder beside E.Mesh's folder; checks it is E.Mesh (emesh.cmd, the launcher, setup, the
  tab) without running anything from it; then renames it into place (only if E.Mesh's folder is missing or empty) and runs
  `ctl install` as before. While it fetches, status says `installing` with `install.step` 0 and the text "Getting E.Mesh's
  files" (the card shows no "Step 0 of 7"). A private repo uses the PC's own git or gh sign-in; nothing is asked for,
  stored or printed.
- **When the files can't be got**, Install rejects with -32015 and `error.data.reason` one of `no-source`, `bad-source`,
  `offline`, `no-access`, `bad-download`, `folder-not-empty`, `fetch-failed`, `stopped` (Stop during the fetch), in plain words. The tab shows its own card,
  "E.Mesh's files couldn't be fetched", with those words and **Retry** (no red line, no dead end). It goes once E.Mesh is
  installing or installed.
- **The model weights** (about 16 GB) need not be fetched twice: see "Taking up another E.Mesh's weights" below.

## Taking up another E.Mesh's weights, file by file (security review follow-up, 9 Dec 2026)

Evani.App's security worker found that weights reuse trusted another E.Mesh's folder by file names only, while
`MODELS/RMBG-2.0` is loaded with `trust_remote_code` (its `birefnet.py` runs). Evani.App therefore set
`EMESH_MODELS_DIR=<install>\models` for its own installs, which switched reuse off (a 16 GB download). Now setup
(`reuse_weights` in `setup/setup.py`, `backend/emesh/weights.py`) checks every file before it uses any:

- **What each file must be** is in `backend/emesh/weights_manifest.json` (committed; never fetched at install time):
  every Hugging Face file setup downloads, by the LFS SHA-256 in the pinned revision's tree (the small `.json` files
  downloaded fresh and checked against their git blob id, then hashed), and every file inside the pinned dinov3,
  RMBG-2.0 and RTMPose zips by its own SHA-256. 39 files. It was made by `setup/make_weights_manifest.py` from fresh
  downloads into an empty folder, and this PC's own weights matched it file for file.
- **Every donor file is hashed**, the small code and config files (`.py`, `.json`) every time, the big ones too, with
  progress lines. What was hashed is remembered in this install's own `models\.emesh-weights-check.json`, by path, size
  and modification time, so a second look is fast; a donor's own copy of that file is never read.
- **One mismatch, or an extra code file** (a `.py`, or a pickle-style weights file such as `.bin`, `.pt`, `.pth`) in a
  donor's model folders (each pinned snapshot, `MODELS/dinov3`, `MODELS/RMBG-2.0`, `rtmpose/...`), and that donor is
  skipped entirely: anything already taken from it is removed and the next donor, or the usual download, follows.
  Harmless extra files (pictures, notes, the donor's `hf/modules` copy) are ignored and not copied.
- **The weights become this install's own.** Setup no longer points `models_dir` at another folder (the old
  `models_shared` setting is replaced by a checked copy on the next setup run). Everything is **copied by default**, and
  each copy is hashed **at the target** once it is written (re-read from the new file, not from the donor), so a donor
  changed between its check and the copy, or a damaged write, is refused and the donor skipped.
- **Hard links are opt-in: `EMESH_REUSE_LINK=1`** (same drive only, about 16 GB saved, `.safetensors` only). Why copy is
  the default (decided 9 Dec 2026, after Evani.App's verifier found a gap): a hard link is the *same file* as the donor's.
  An in-place write through either name changes both; a donor changed between its check and the link (same size, time
  put back with `os.utime`) would otherwise be kept; and a size+time cache can't see either. A copy has none of that, and
  costs only disk and a one-off copy. Evani.App passes `EMESH_REUSE_LINK=0` regardless.
  When links are on: (1) right after `os.link`, the bytes are hashed **through the new link** against the manifest; a
  mismatch removes the link and the file is copied and checked instead (if that fails too the donor is rejected and
  setup downloads as usual); (2) the target's own check file records each link's identity (device and file index, which
  on Windows is the file index, size, times) **and its SHA-256**; (3) a linked file stays shared with the donor, so it is
  **hashed at every model load while it still has another name** (nothing cached can vouch for it); only once the donor's
  name is gone is the record trusted, and only while the file is the very one recorded.
- **Checked again at every model load** (`weights.check_at_load`, in the TRELLIS.2 worker): every manifest `.py` and
  `.json` must still match, no unlisted code file may sit in a model folder, and each linked file is hashed again as
  above (cost with links on: a few seconds per load for the 16 GB). A mismatch stops the load with "Run E.Mesh's setup
  again". Copied files are this install's own and are not re-hashed at load.

**Which donors.** Without `EMESH_MODELS_DIR`: E.Mesh installs inside `EMESH_PROJECT_ROOTS` (only folders named like
E.Mesh's), then the folders in `EMESH_REUSE_MODELS_FROM`. **With `EMESH_MODELS_DIR` set** (Evani.App's own install):
only the folders `EMESH_REUSE_MODELS_FROM` names, so reuse happens only when Evani.App asks for it.

**How Evani.App switches reuse back on:** keep `EMESH_MODELS_DIR=<install>\models` and, for `ctl install`, also pass
`EMESH_REUSE_MODELS_FROM=<the other E.Mesh folder, or its weights folder>` (`;`-separated for several), for example
the owner's proven checkout. Nothing else changes; a donor that fails any check is simply not used, and setup downloads.
Optional: `EMESH_REUSE_LINK=1` to hard-link the big files instead of copying (not the default; see above).

## Everything setup downloads is pinned and checked before use (security review R1, 9 Dec 2026)

Evani.App's security review (finding R1) found that setup downloaded and ran files nobody checked. Now every download
has one exact address (or mirrors of the same file) and a SHA-256, checked **before** the file is unpacked, installed or
run. A file that doesn't match is deleted unopened and setup stops with a plain "Refused ..." message; nothing from it is
used. The values live in `backend/emesh/pins.py` (standard library only), except where noted.

| What | Pinned to | Checked by |
|---|---|---|
| uv (makes the .venv, brings Python 3.11) | release 0.11.23, `uv-x86_64-pc-windows-msvc.zip` SHA-256 `02ad29f0…` and its `uv.exe` SHA-256 `2a406d26…` | `setup/get-uv.ps1` (emesh.cmd, `Get-FileHash`) and `launcher._get_uv` (Python); a `vendor\uv\uv.exe` with another hash is never run but replaced |
| dinov3.zip, RMBG-2.0.zip | one SHA-256 each, the same for the GitHub and SourceForge copies (checked on both) | `setup.py` `step_extra_models` |
| RTMPose-m zip | SHA-256 `f7fbb6c5…` | `setup.py` `step_pose_model` |
| Portable Blender 4.5.17 zip | SHA-256 `282b9bfc…` (blender.org's own `.sha256`) | `setup.py` `step_blender` (a zip left by an older run is used only if it matches) |
| TRELLIS.2-4B and TRELLIS-image-large weights | Hugging Face commits `af44b45f…` and `25e0d31f…` (`pins.HF_REVISIONS`), and the SHA-256 of every file in `backend/emesh/weights_manifest.json` | `setup.py` `HF_SCRIPT` downloads with `revision=`, refuses any repo without a pin, checks `pipeline.json`'s hash before reading it and sets the cache's `refs/main` to the pin, so the server (offline, by "main") loads exactly those files; then `check_weights` (below) |
| Every weights and model file once it is in place (the 39 files of the manifest: Hugging Face files and what the three model zips held) | `backend/emesh/weights_manifest.json` (size and SHA-256 each) | `setup.py` `check_weights` → `weights.check_downloaded`, right after the downloads and before anything uses them: a wrong or missing file stops setup; a wrong one is deleted first ("Refused …: it is not the pinned file … It has been deleted"), so the next setup downloads it again |
| Python packages | `setup/locks/torch.lock` (torch 2.8.0+cu128, torchvision, torchaudio, xformers, from the PyTorch cu128 index) and `setup/locks/requirements.lock` (the 93 other packages, from PyPI), every one with its SHA-256s | `uv pip install --require-hashes --only-binary :all: --no-deps -r <lock>` (binary-only: see below) |
| The TRELLIS.2 build's own wheels | SHA-256 of each file in `vendor/trellis2/whl` (`pins.TRELLIS2_WHEELS`) | `setup.py` `trellis_wheels`, before any is installed; then installed under the same flags from a temporary requirements file (`<name> @ file:///… --hash=sha256:…`, `--no-index`) |
| TRELLIS.2 code | git commit `e7252619…` (`config.TRELLIS2_COMMIT`, unchanged) | git |

**Binary-only installs (security review S1, 9 Dec 2026).** Every package install is ready-made wheels only: nothing is
ever built from source, because a source build downloads build tools (setuptools, meson, maturin…) that no hash covers,
and runs them. `setup.py` has one place that writes an install command, `install_command`, and it always adds
`SAFE_INSTALL` = `--require-hashes --only-binary :all: --no-deps` (uv and pip alike; uv reads `--only-binary :all:` as
`--no-build`); `pip_install` takes requirements files only. The locks still list each package's source-archive hash next
to its wheel hashes (that is how `uv pip compile` writes them), but binary-only means the source archive is never used.
If a pinned package ever has no wheel for this PC, setup stops at once (no retries) with a plain message: "Refused: <name>
<version> has no ready-made file (wheel) for this PC, and E.Mesh never builds a package from source … Nothing was built".
emesh.cmd, `get-uv.ps1` and the launcher install no packages (they only fetch the pinned uv, which brings Python 3.11 and
makes the `.venv`). `tests/test_pins.py` checks every install command (uv and pip: both locks and the wheels), that no
other file writes an install, and, with the real uv, that a package offered only as a source archive is refused without
its build code running, and that local wheels install under the flags while a changed one is refused.

**Python.** E.Mesh's own pinned uv is preferred everywhere: `emesh ctl` uses the `.venv`, then the Python 3.11 that uv
installed (`uv python find 3.11 --managed-python`), and a Python on PATH (`py -3`, `python`) only for status, start and
stop when neither exists; `ctl install` always gets the pinned uv. `emesh setup` and the launcher's install make the
`.venv` with `uv venv --python 3.11 --managed-python` and pass the checked uv to setup.py as `EMESH_UV`; a Python 3.11 on
PATH is used only when uv can't be downloaded at all.

### Moving a pin

1. Download the new file fresh into its own new, empty folder (never run anything from it), hash it
   (`certutil -hashfile <file> SHA256` or `Get-FileHash`) and compare with the publisher's own hash where there is one
   (uv's `.sha256` on its release page, blender.org's `.sha256`). For the model zips, download both mirrors and check they
   give the same hash.
2. Put the address and hash in `backend/emesh/pins.py`. For uv also change the three defaults at the top of
   `setup/get-uv.ps1` (the zip's hash and the hash of the `uv.exe` inside it); `tests/test_pins.py` fails until they agree.
3. Weights: set the new commit in `pins.HF_REVISIONS` (the snapshot folder name under
   `models/hf/hub/models--<org>--<repo>/snapshots/`, or the commit on the model's Hugging Face page). Installs at the old
   commit then download the new one and no longer take up an old set. After moving a weights pin (or a model zip),
   make the weights manifest again into a new empty folder and commit it:
   `.venv\Scripts\python.exe -I setup\make_weights_manifest.py --work .evani\tmp\weights-manifest\<new> --check-local models`
   (`tests/test_weights.py` fails while the manifest and the pins disagree).
4. Python packages: edit the exact version in `setup/locks/requirements.in` or `setup/locks/torch.in`, then make the
   locks again with uv:
   ```bat
   uv pip compile setup\locks\requirements.in -o setup\locks\requirements.lock --generate-hashes --no-deps --python-version 3.11 --python-platform x86_64-pc-windows-msvc --index-url https://pypi.org/simple --no-header
   uv pip compile setup\locks\torch.in -o setup\locks\torch.lock --generate-hashes --no-deps --python-version 3.11 --python-platform x86_64-pc-windows-msvc --index-url https://download.pytorch.org/whl/cu128 --no-header
   ```
   `--no-deps` keeps each lock to exactly the listed set: the `.in` files are the complete list of what works together
   (add a new dependency there by hand). Every package must have a `win_amd64` (or `py3-none-any`) wheel at its
   version for Python 3.11: setup never builds one. Install into a clean `.venv`, run `uv pip check`, the tests and one
   model.
5. A new TRELLIS.2 commit: also re-hash its `whl` folder into `pins.TRELLIS2_WHEELS` and compare its
   `requirements-lock.txt` with `requirements.in` (`tests/test_pins.py` checks every version there is in the lock).

**Licences of what setup downloads.** RMBG-2.0 is BRIA's, under CC BY-NC 4.0: **non-commercial use only**. DINOv3 is
Meta's, under its own DINOv3 License. nvdiffrast / nvdiffrec inside the TRELLIS.2 build are NVIDIA's non-commercial licence.
E.Mesh's own repository has no top-level LICENSE file: choosing one is the owner's decision (README, "Models used and
their licences").

## Tests

- `tests/test_service_contract.py`: the real `emesh.cmd ctl <verb>` run as Evani.App runs it (cmd.exe /d /s /c, the small
  environment, a pipe for status and stop, a file for start and install) on a test port; the answer read as Evani.App
  reads it; `EMESH_PROJECT_ROOTS` with two roots reaching the server; an install in progress seen and ended by `ctl stop`.
- `tests/tab_harness/fake-evani.js` mirrors Evani.App's bridge (frozen object, -32007 without a click, cleaned answers,
  refusals with codes); `?service=real|installing|not-installed|install-failed|getting-ready|getting-ready-stop-fails|no-source|cant-run|no-folder|scripted`
  (`scripted&state=<state>`, with `__fakeEvani.setState()` to move on by itself), `&refuse=<verb>[.<verb>]` (busy, once
  per mention, real and scripted) and `&nofiles=1` (no small project file for the mailbox).

- `tests/test_launcher.py` (more under "Evani.App's side" above): status, start once, stop, crash, a server started by hand, the mailbox stop, the shutdown
  header, a port held by another program, install and its steps, the four verbs only; `-m gpu` adds the graphics card
  check (a child holding 1 GB on the card is gone and the memory is back after Stop).
- `tests/server_control_state.mjs`: the tab's states from faked answers.
- `node tests/big_model_ui.mjs`: a 40 MB model in the tab (0.5.10): chunked reads of 8 MB, the "changed" restart, the older
  Evani.App fallbacks (whole file, `.part` files), no model load while generating, a leftover red line cleared (harness port 8971).
- `node tests/server_control_ui.mjs [--shots]`: the tab page end to end in a hidden, muted Chrome, at 1280, 700, 2560, 428 and 360 px (the narrow tab's card sits right under the top bar).
- `node tests/fetch_bootstrap.mjs [--online]`: getting E.Mesh's files (tools/emesh-fetch.mjs) into throwaway folders: a
  shallow clone, a zip like GitHub's, no address, a bad address, offline, private or gone, a folder with other files.
- `tests/test_weights.py`: a new install takes up another E.Mesh's weights only after every file checks out: a changed
  `birefnet.py`, a changed `.safetensors` (same size), a changed config or an extra `.py` / `.bin` rejects the whole donor
  and nothing from it stays; a clean donor is copied (links only with `EMESH_REUSE_LINK=1`) and never written to; the copy is hashed at the
  target; a donor swapped between its check and the link (same size, time put back) is rejected; an in-place donor edit
  after install is caught at the next load; the check file is this install's own; the load-time check catches changed
  code, extra code and a changed link; Evani.App's own install
  reuses only a donor it names; the manifest matches the pins, the pinned pipeline and this PC's own weights.
- `tests/test_pins.py`: every download refused on a wrong SHA-256 before it is opened (uv through `get-uv.ps1` and the
  launcher, the model zips on both mirrors, RTMPose, Blender, a changed TRELLIS.2 wheel), served from a local test server;
  both lock files have an exact version and hashes for every package, match their `.in` files and keep every version of
  the TRELLIS.2 build; every install command (uv and pip, both locks and the TRELLIS.2 wheels) carries `--require-hashes`
  and `--only-binary :all:` and nothing else writes one; with the real uv, a package offered only as a source archive is
  refused with the plain message and its build code never runs, local wheels (a `+` in the version, a space in the path)
  install and a changed one is refused; weights are fetched at the pinned commits.
- `tests/test_weights.py` (after the download): every file of a fresh download is hashed against the manifest and
  remembered (the next run hashes only code and configs); a changed file (same size: a `.safetensors`, `birefnet.py`, the
  RTMPose `.onnx`, `pipeline.json`), a wrong size or a missing file stops setup with "Refused" and the file is deleted
  (a cache link's blob with it); setup's weights step refuses a tampered download; the download script refuses a changed
  `pipeline.json` before reading it; a refused file in a model zip brings that zip back on the next run.
- `EMESH_UI_TEST_PORT=8963 node tests/server_control_ui.mjs`: the page test on another pair of ports, so two copies running
  at once never stop each other's server.

## Big model files in the tab

Evani.App reads at most 8 MB of a file at once. The tab (0.5.10, `readBig` in `web/src/transport-evani.js`) reads a model in parts with
`evani.files.read(path, {offset, version})`, restarts on a `changed` answer, and does not load a model while it is generating
(it is rewritten as it is painted). The `.partNNN` copies that `tab_bridge.py` makes of finished models are only for older Evani.App;
they can go once every Evani.App has chunked reads.
