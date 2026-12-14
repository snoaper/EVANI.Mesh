# Contributing to Evani Mesh

## Development environment

Use uv and Node 22 or 24. Work in the `codex` folder of a full checkout or in the standalone package root. Install the locked dependencies, rebuild the checked-in browser bundle and run the test suite.

```sh
npm ci --ignore-scripts
npm run build
npm run check
uv sync --project plugins/evani-mesh --frozen --no-build --python 3.12
uv run --project plugins/evani-mesh --frozen python -m pytest -q
npm run validate -- plugins/evani-mesh/assets/scout.glb tests/data/mannequin.glb
```

The Python tests include a real stdio MCP session, a local HTTP server in a temporary data directory, file round trips, job cancellation, animation geometry, camera projection, and runtime selection on simulated hardware descriptions. They never download generation weights. The package verification tool validates the two manifest schemas, skill metadata, dependencies and release contents. It reads two public schema documents.

```sh
uv run --project plugins/evani-mesh --frozen python tools/check_package.py
```

Run `uv run --no-project --python 3.12 python -B tools/check_downloads.py` before a release. It compares all runtime and GGUF pins with upstream metadata and downloads about 95 MB of source archives for the Metal checksum check. It does not fetch the model weights.

For the editor suite, provide a disposable workspace with a rigged, named biped including a Wave clip and a configured generation engine. Use `npm run test:studio -- "URL#model=ID"`. This test adds new animation clips, checks the size menu, simulates a paste event and cancels an unsent image draft. It never submits a Codex chat.

Use `npm run test:timeline -- "URL#model=scout"` and `npm run test:templates -- "URL#model=scout"` against a fresh disposable workspace. These do not need an engine. The first checks animation holds, pins, axis manipulation, moving individual keys, mode changes, responsive layout and round trips. The second saves a personal template and checks actual hover motion, favorites, filters and applying clips. For pack provenance and reproduction see [templates](docs/templates.md).

## Browser checks

Run `npm run test:mix -- "URL#model=scout"` for the two kits, motion, color and part changes, custom attachments, recipe loading, downloads and responsive layout. Run `npm run test:rig -- "URL#model=scout"` on the animated sample and repeat with a freshly fitted biped with no clips to exercise the starter motion option. Both tests create new History items. Use a disposable workspace.

Use a fresh `EVANI_MESH_HOME` and set `EVANI_MESH_PORT=0`. Run `uv run --no-project --python 3.12 python -I plugins/evani-mesh/evani.py open` and give the printed URL to `npm run test:browser -- URL`. This opens a temporary headless Chrome profile. The optional variables `MESH_BROWSER=msedge`, `MESH_SCREENSHOTS=PATH` and `MESH_TEST_IMPORT=1` select the browser channel, save comparison images and exercise an actual model-to-code job. Use `evani.py stop` with that same data folder afterwards.

For hardware contributions, follow the [hardware guide](docs/hardware.md). Include the backend and driver, whether a real GPU generated a model, and the sanitized test report. Please distinguish a route test, successful build, and completed generation. After a successful `smoke --gpu --rig`, set `MESH_TEST_RIG_ID` to the returned model ID when running the browser test. It checks playback, scrubbing, skeleton visibility, model switching and the animated export links.

## Repository layout

- `.agents/plugins/marketplace.json` describes the evani marketplace.
- `plugins/evani-mesh` is the complete installable plugin. Its portable `plugin.json` and `mcp.json` use the [Agent Plugins format](https://developers.openai.com/plugins/build/plugins).
- `backend/emesh` inside the plugin holds the queue, loopback service, launcher, engine adapters, Blender scripts and model conversion code.
- `web/src` is the editable viewer. The checked-in bundle lets end users run it without a frontend toolchain.
- `tests` contains an original synthetic mannequin and its source generator.

## Preparing a release

Keep the manifest, Python package, Python version constant and npm version in sync. Refresh the lock files and rebuild after a dependency change. Check the actual SHA-256 values before updating any engine or weight pin. Retain the license notices and update the hardware matrix based on observed tests.

Stage only reviewed changes. Run `git diff --cached --check` and the package checks. Commit the clean tree, then use `git archive --format=zip --prefix=evani-mesh-codex/ --output=../evani-mesh-codex.zip HEAD:codex` from the full repository. In a standalone Git checkout use `HEAD` as the tree. This preserves the marketplace metadata and excludes the developer environment and private runtime data. Test installation from the extracted archive and a fresh Codex profile. A versioned GitHub release can serve as a Git-backed marketplace. The repository has no automatic publishing step.
