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

The tab can always stop the server through its file mailbox: a `stop` request in `.evani/tabs/emesh/requests/`.
The server writes a last `status.json` saying `stopped`, ends its children by PID and exits. The web page served by
the server can stop it with `POST /api/shutdown` and the header `X-EMesh: stop` (another web page can't send it).

## Evani.App's side

Evani.App gives the built-in E.Mesh tab (and only it) `evani.service.status()`, `start()`, `stop()` and `install()`.
Each runs exactly `cmd.exe /d /s /c ""<E.Mesh folder>\emesh.cmd" ctl <verb>"` (verbatim arguments), hidden, from a
real click in the visible tab (status needs no click), and never when Evani.App starts. `tab/tab.json` declares the
ability with its reason. Until an Evani.App has it, the tab shows Start switched off with how to start by hand, and
Stop still works through the mailbox.

## Tests

- `tests/test_launcher.py`: status, start once, stop, crash, a server started by hand, the mailbox stop, the shutdown
  header, a port held by another program, install and its steps, the four verbs only; `-m gpu` adds the graphics card
  check (a child holding 1 GB on the card is gone and the memory is back after Stop).
- `tests/server_control_state.mjs`: the tab's states from faked answers.
- `node tests/server_control_ui.mjs [--shots]`: the tab page end to end in a hidden, muted Chrome, at 1280, 700, 2560, 428 and 360 px (the narrow tab's card sits right under the top bar).
