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
- **The model weights** (about 18 GB) are not fetched twice: when this install has none, setup (`reuse_weights`,
  `backend/emesh/weights.py`) looks for another E.Mesh with a complete set in `EMESH_PROJECT_ROOTS` (or
  `EMESH_REUSE_MODELS_FROM`) and uses that folder as its `models_dir` (`models_shared: true` in emesh.local.json). A shared
  folder is never downloaded into or changed; if it stops being complete, this install goes back to its own folder.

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
- `node tests/server_control_ui.mjs [--shots]`: the tab page end to end in a hidden, muted Chrome, at 1280, 700, 2560, 428 and 360 px (the narrow tab's card sits right under the top bar).
- `node tests/fetch_bootstrap.mjs [--online]`: getting E.Mesh's files (tools/emesh-fetch.mjs) into throwaway folders: a
  shallow clone, a zip like GitHub's, no address, a bad address, offline, private or gone, a folder with other files.
- `tests/test_weights.py`: a new install takes up another E.Mesh's complete weights and never writes into them.
- `EMESH_UI_TEST_PORT=8963 node tests/server_control_ui.mjs`: the page test on another pair of ports, so two copies running
  at once never stop each other's server.
