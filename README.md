# Evani.Mesh

## Install in Codex

Use the [Codex plugin](codex/README.md) to create and animate 3D models in Codex Browser. It includes a local viewer, joint and timeline editing, a [biped animation library](codex/docs/templates.md) and [Mix & Match](codex/docs/mix-and-match.md) for interchangeable parts. The original Evani.App tab remains available below.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and a recent [Codex CLI](https://developers.openai.com/codex/cli/). Then run both commands from a terminal.

```sh
codex plugin marketplace add snoaper/EVANI.Mesh
codex plugin add evani-mesh@evani
```

In a new Codex chat, ask **“Open Evani Mesh in Codex Browser.”** To try outfit variations, ask **“Open Evani Mesh Mix & Match. Make 50 Everyday outfits, keep the original fabric colors and export a ZIP.”**

The sample kits, editing and animation templates work without a generation model. For local image-to-3D, follow the [hardware setup guide](codex/docs/hardware.md). Optional engines and model downloads have [separate terms](codex/plugins/evani-mesh/THIRD-PARTY-NOTICES.md). You can also get the standalone plugin ZIP from [Releases](https://github.com/snoaper/EVANI.Mesh/releases).

![Evani Mesh in Codex Browser with five Mix and Match previews](codex/plugins/evani-mesh/assets/mix.png)

## E.Mesh for Evani.App

A self-hosted picture-to-3D generator that runs on this PC's own graphics card. A picture goes in. A textured 3D model
with PBR materials comes out, shows in a 3D viewer you can orbit, and downloads as **GLB**, **OBJ** (zipped with its
material and textures) or **FBX**. Character models can then be **auto-rigged** and given preset animations
(Idle, Walk, Wave, Jump), which export as an animated GLB or FBX.

It opens as the **E.Mesh** tab inside Evani.App, or as a normal web page at <http://127.0.0.1:8931/app/>.
Once the weights are downloaded, everything runs offline. No cloud service is used for 3D, rigging or animation.

## Hardware and software you need

E.Mesh is only offered on a PC that can run it. The numbers live in one file,
[`backend/emesh/hardware_spec.json`](backend/emesh/hardware_spec.json), and are measured on the PC it was built on
(RTX 4060 Ti 8 GB, 64 GB RAM, Windows 11): a job peaked at 3.2 GB of graphics memory and 24.6 GB of system memory,
and a full install takes 25.7 GB.

| | Needed | Why |
|---|---|---|
| Graphics card | any maker, **8 GB** or more; **NVIDIA** to make new models | The 3D model (TRELLIS.2) runs on CUDA only, so making new models needs an NVIDIA card. On another maker's 8 GB+ card the tab opens with a short note, and saved models can be opened, viewed and downloaded. Tested on an RTX 4060 Ti 8 GB. |
| Driver | NVIDIA driver with CUDA 12.8 support (version 570 or newer), on NVIDIA cards only | PyTorch 2.8 is built for CUDA 12.8. |
| Memory | **32 GB** RAM or more | Low-memory mode keeps the 4-billion-parameter model in system memory (24.6 GB measured) and moves one stage at a time onto the card. |
| Disk | about **35 GB** free for a new install | Weights 16.3 GB (18 GB asked), Python environment 8.4 GB plus TRELLIS code and Blender 1 GB (12 GB asked), 5 GB room for the models you make. Parts already installed don't count again. |
| System | **Windows 11** 64-bit and `git` | The only system it was tested on. Setup fetches its own pinned `uv`, which brings Python 3.11. |
| Internet | only for setup | |

What each card size gets (the `tiers` in the spec; `backend/emesh/gpu.py` reads them):

| Card memory | What runs |
|---|---|
| under 8 GB | nothing: E.Mesh is not set up, started or offered |
| 8 to 15 GB | TRELLIS.2-4B in low-memory mode (one stage on the card at a time), *Standard* quality by default; Fast and High can be picked |
| 16 to 23 GB | TRELLIS.2-4B, *High* (1536 cascade) by default, still low-memory mode |
| 24 GB and up | TRELLIS.2-4B, *High* by default, the whole model kept on the card |

**Where the check runs.**

- `emesh setup` checks first, before it makes the Python environment. It runs `setup/hwcheck.py` with any Python the PC already has. On a PC that falls short it prints
  *"This PC can't run E.Mesh. It needs: …"* with each missing thing, installs and downloads nothing, and exits with code 3.
  `python setup/hwcheck.py --json` shows the reading and the verdict. The card is found from several sources
  (`backend/emesh/gpu.py`): nvidia-smi on PATH or in NVIDIA's folders (System32, NVSMI), then Windows' display-adapter
  registry keys (`HardwareInformation.qwMemorySize`, the true memory of any maker's card), then WMI as a last resort
  (its `AdapterRAM` stops at 4 GB, so a card at that cap counts as "not known", never "too small").
- `emesh` (the server) checks again at start and doesn't start on a PC that falls short.
- The **E.Mesh tab** checks before it shows anything. It reads this PC's graphics card, card memory and RAM through
  Evani's `resource_check` tool (the tab asks for it once), and also uses the server's own check while the server runs.
  When either finds a shortfall, the tab shows only a *"This PC can't run E.Mesh"* panel with what is missing.
  A reading that couldn't name the card is not a shortfall: on a busy PC nvidia-smi can miss Evani's time limit and the
  reading then comes from Windows' busy counters, with no card name or memory (tab 0.5.6 fix for "none was found").

## Setup (once)

```bat
emesh setup
```

This one command:

- checks this PC against `hardware_spec.json` first, and stops there (installing nothing) if it falls short
- gets the pinned uv (0.11.23, SHA-256 checked before it is unpacked) into `vendor/uv`, and makes the Python 3.11
  environment in `.venv` with the Python that uv installs (a Python on PATH only if uv can't be downloaded)
- checks the graphics card and writes the model choice to `emesh.local.json`
- fetches the Windows build of TRELLIS.2 (pinned commit) into `vendor/trellis2`, and checks its wheels' SHA-256s
- installs PyTorch 2.8 (CUDA 12.8) and the other packages from `setup/locks/*.lock` with `--require-hashes` and
  `--only-binary :all:`: an exact version and SHA-256 for every package, ready-made wheels only (nothing is built from
  source; a package with no wheel stops setup with a plain message)
- downloads the weights into the weights folder: TRELLIS.2 at a pinned Hugging Face commit, and the dinov3, RMBG-2.0
  and RTMPose zips, each SHA-256 checked before it is unpacked; then every weights and model file is checked against
  its SHA-256 in `backend/emesh/weights_manifest.json` before first use (a wrong one is deleted and refused)
- downloads portable Blender 4.5 LTS (SHA-256 checked) into `vendor/blender`
- checks that everything loads

Running it again only finishes what is missing. A download that is not the pinned file is refused before it is opened,
and setup stops with a plain message. What is pinned, and how to move a pin: `docs/server-control.md`, "Everything setup
downloads is pinned and checked before use".
Options: `--check` (hardware check and model choice only), `--skip-weights`, `--skip-blender`, `--models-dir D:\somewhere`.

**Where the weights go.** By default they go in the `models/` folder inside this project, which git ignores.
To move them, set `EMESH_MODELS_DIR` or run `emesh setup --models-dir <folder>`; setup saves that in `emesh.local.json`.
Other settings: `EMESH_OUTPUTS_DIR` (server logs and job index, default `outputs/`), `EMESH_PORT` (default 8931),
`EMESH_PROJECT_ROOTS` (folders holding Evani projects, default this folder's parent), `EMESH_BLENDER`, and
`EMESH_COLOUR_MATCH` (`0` keeps each texture exactly as the model baked it).

## Start

```bat
emesh
```

Then open the **E.Mesh** tab in Evani.App, or go to <http://127.0.0.1:8931/app/>. The server listens on 127.0.0.1 only.
It never starts by itself (not with Windows, not with Evani.App). `Ctrl+C` stops it. `emesh test` runs the quick tests.

**From the tab, with no terminal.** While E.Mesh is off, the tab shows a big **Start E.Mesh** button in the middle;
while it runs, **Stop E.Mesh** sits beside the short status at the top right and stops it at once (any job that runs
ends, the graphics card is freed). On a PC without E.Mesh the middle of the tab offers **Install E.Mesh** with the
download size, and shows the install's progress. Start and Install need an Evani.App with the E.Mesh launcher hook;
Stop works with any. Behind them is `emesh ctl status|start|stop|install`: see [docs/server-control.md](docs/server-control.md).

## Using it

- **Picture:** on the web page, drop, paste or choose a picture. In the Evani tab, pick a picture already in the
  project: Evani's own pictures in `generated-images/`, or any you put in an `inbox/` folder.
  One object or character on a plain background works best.
- **Text:** in the Evani tab, type a description and press *Make picture, then 3D*. Evani's image maker draws the picture
  on your signed-in ChatGPT plan; the first time, Evani asks you once on a card. The picture then goes to the local
  3D model like any other. No image model is downloaded or run locally.
- **Settings:** Quality is *Fast* (512 pipeline, 8 steps, 150 000 faces), *Standard* (1024 cascade, 200 000 faces)
  or *High* (1536 cascade, 500 000 faces).
  You can also set the texture size (1024, 2048 or 4096) and a seed for repeatable results.
- **Queue:** jobs wait their turn. Only one job uses the graphics card at a time, and you can cancel a job.
  History is kept between runs.
- **Viewer:** drag to orbit, scroll to zoom, right-drag to pan. You can switch between Textured, Clay and Wireframe,
  turn on Turntable, and use Fit view.
- **Downloads:** GLB is always there. *Make OBJ* and *Make FBX* build those files on request, and the button then
  becomes a download.
- **Picture projection:** TRELLIS.2 bakes its texture from a 3D colour field it rebuilt at a lower resolution than
  the picture, so small prints blur (the robot gardener's two-leaf badge became a smear), lit parts turn into ordinary
  paint and some colours drift (the robot came out much darker than its picture, the apple slices lost most of their red
  peel). After each model, E.Mesh finds the camera the picture was taken from (the model's outline must fit the
  picture's cut-out, and among outlines that fit about as well, the model's own colours must look most like the
  picture), then paints the picture onto the surfaces it sees squarely, faded out towards edges
  (`backend/emesh/projection.py`, about 10 s on the graphics card). It also:
  - undoes an even darkening of the whole texture (colour curves per channel, only when all three channels agree, so
    the back and sides match the painted front; a texture of the right brightness is left alone);
  - finds the picture's lit parts (much brighter than their surroundings, strongly coloured, with a near-white hot
    core) and writes them to an emissive map, so a glowing ring still glows under the viewer's lights; OBJ downloads
    carry it as `map_Ke`, FBX through Blender.

  A model whose outline doesn't fit its picture well is left exactly as it was baked, and the job result records the
  camera, both fits and what was done. Switch it off with `EMESH_COLOUR_MATCH=0`. For a model made before this step:
  `python -m emesh.projection <prepared.png> <model.glb> [<rigged.glb>] [--debug <folder>]` (the debug folder gets the
  outline fit, base colour before and after, the glow mask and the emissive map, all seen from the picture's camera).
  What it can't do: parts the picture doesn't show keep TRELLIS's colours, and where TRELLIS rebuilt the shape
  differently from the picture (a heap of apple slices), thin seams show where the picture's edges and the model's
  disagree. `backend/emesh/colour_match.py` (the earlier one-curve brightness lift) is no longer run after each model;
  its GLB helpers and its darkening test are used by the projection.
- **Rig and animate:** fits a skeleton with game-standard bone names (Hips, Spine, LeftArm and so on) and skins the mesh.
  It adds Idle, Walk, Wave and Jump clips, which you can play, pause and scrub in the viewer. You can then
  download an *Animated GLB* or make an *Animated FBX*. It works on people and creatures standing upright with their
  arms away from the body. Other models are refused with a plain reason. The pose finder is trained on people. On a
  cartoon or robot face it can bunch the eyes and ears around the mouth. Face points that don't look like a face are
  not used, and the head is placed from the model's outline instead. The joints picture (`rig/joints.png`) shows them
  as grey rings.
- **Four-legged animals** (a horse, a dog) are found automatically: four separate feet on the ground in front and hind
  pairs, legs free of the body up to the belly, feet under the body rather than at the corners (so a chair or table
  is not taken for one) and a head rising at the front. They get E.Mesh's own 28-bone quadruped skeleton (spine,
  neck, head, three tail bones, and legs that zig-zag like an animal's: stifle forward and hock back behind, elbow
  back and knee in front), placed from the mesh by following each leg up from its foot. Each leg is skinned to its own
  bones and fades into the body at the belly line. Instead of Wave, the clips are generated gaits: Idle, Walk (four
  beats), Trot (diagonal pairs), Canter (three beats), Gallop (four beats with a moment in the air) and Jump, made
  in place with stride and timing scaled to the leg length and planted feet kept on the ground
  (`backend/emesh/blender/quad_build.py`, `quad_geom.py`). The rig report (`rig/rig.json`) checks every frame for
  joints bending the wrong way, feet going through the ground and edges stretching. The joints picture is a side view.
  The library drawer shows only four-legged clips for an animal (none yet: see below).

- **Several pictures of one object:** after choosing a picture, *Other angles of the same object* takes up to three
  more (four in all), for example front, side and top. On the web page press *Add angle* or choose several files at
  once (the first is the main picture). In the Evani tab press *Add angle*, then pick the picture in the list. Each
  has a small remove button. See *Several pictures* below for what it does and what it costs.

## What it is good at

Tested on 13 objects in 11 categories (December 2026, [`docs/capability-eval.md`](docs/capability-eval.md)):
people, robots, animals, birds, furniture, buildings and props come out very well; cars, weapons with engraving,
simple boats and trees are OK; dense thin detail (full ship rigging, chains, small print) is poor. Rigging and the
animation library work on two-legged standing characters; four-legged animals standing on their legs get the
quadruped rig and its six generated gaits. Evani's prompt engine reads
[`backend/emesh/capability.json`](backend/emesh/capability.json) and
[`docs/for-evani-prompt-engine.md`](docs/for-evani-prompt-engine.md).

## Getting the best results

- **Use a three-quarter view.** A picture from slightly to one side and slightly above shows the front, one side and
  the top at once. A flat side-on or straight front-on picture hides the depth, so TRELLIS.2 has to guess it.
- **Plain background.** One object on a plain, light or neutral background, with nothing touching it. Busy or dark
  scenes (sea, fog, a dark vignette) confuse the background remover and leave floating specks on the model.
- **The whole object in frame, with some margin.** Nothing cut off at the edges.
- **Even light.** Soft light from all sides. Deep shadows and dramatic lighting get painted into the texture.
- **Avoid thin, wire-like parts where you can.** Ropes, rigging, wires, antennas, hair strands and chains are thinner
  than one cell of the model's 3D grid (about 1/1536 of the object's size at High, 1/1024 at Standard). They come out
  as chunky strands, blobs or gaps whatever the picture. Solid parts (hull, sails, body, wheels) come out well.
- **Bigger pictures don't help.** TRELLIS.2 shrinks a picture to at most 1024 px, then reads it at 512 px for the
  overall shape and at 1024 px for detail and colours. About 1024 px on the long side is plenty; a 4000 px picture
  gives the same result. (The older TRELLIS reads pictures at 518 px.)
- **High quality** is the best this 8 GB card can do. It uses TRELLIS.2's finest grid (1536), keeps 500 000 faces
  instead of 200 000 so thin parts survive the simplification, and with a 4096 px texture it gives the sharpest
  colours. It takes about three to four times as long as Standard (the pirate ship: about 40 minutes on a busy PC,
  against 13 for Standard). It peaked at 4.8 to 5.3 GB of graphics memory in low-memory mode, so it fits 8 GB, and
  the ship kept the full 1536 grid. There is no finer grid in TRELLIS.2 to go to.
- **Try another seed** if one part comes out wrong. The same picture with another seed gives a different guess.

### Several pictures

TRELLIS.2 itself takes one picture (`Trellis2ImageTo3DPipeline.run` in the Windows build; its own API notes say
"Trellis 2 is single-image only"). Its three generating stages (shape outline, surface, texture) all use the same
flow sampler and read the picture only as a list of picture tokens. That is the same set-up as the older TRELLIS,
whose `run_multi_image` ("multidiffusion") uses several pictures without retraining. E.Mesh does the same for
TRELLIS.2 (`backend/emesh/engines/trellis2_multi.py`). At every step the model makes one prediction per picture, the
predictions are averaged, and then the usual guidance is applied. Each picture pulls the one shared 3D shape towards
what it shows.

- It needs no new weights and almost no extra graphics memory (the passes run one after another).
- Each generating step runs once per picture, so four pictures take roughly two to four times as long.
- The pictures must really show the same object: the same colours and parts, each on a plain background. The model
  isn't told which angle each picture shows. It works that out itself, as it does for one picture. Pictures that
  disagree (a different number of masts, say) give a blurred mix.
- Sides one picture can't show come from another picture rather than a guess. Thin parts don't get thinner,
  because the grid size stays the same.
- What it gave on the pirate ship (December 2026, 4 pictures made with Evani's image maker): a cleaner hull and
  colours closer to the pictures than the original side-on picture, but no clear gain over one good three-quarter
  picture, and the sails came out slightly lumpier where the pictures disagreed. It took about twice as long
  (78 minutes on a busy PC) and used no more graphics memory (5.3 GB peak). Start with one good three-quarter picture;
  add angles when an important side is hidden in it.
- The picture projection (colour touch-up) uses the main picture only.

### Animation library (rigged characters)

A rigged character can pick more animations from the **Library** button under the viewer: a searchable list of the
clips downloaded from Meshy's animation library (`library/animations/meshy/`, see its README; kept out of git, 423 of
Meshy's 678 two-legged clips so far), grouped as walk and run, fighting, jumps and climbing, everyday, dancing.
Picking one fits it to the selected character in headless Blender (`backend/emesh/blender/retarget.py`, about
5-15 s a clip on the CPU, on its own queue so it never waits behind a model being made):

- Each bone copies the clip's rotations, not its positions. Arms and legs first line their rest direction up with the
  library dummy's T-pose, so an arm hanging down in the clip hangs down on an A-posed character too.
- Hip and root motion are scaled by the ratio of the two characters' leg lengths. Each ankle follows the clip's ankle
  path, scaled the same way, through a two-bone leg solve. While the clip's foot is planted, the character's foot is
  pinned where it landed, and no foot goes under the ground.
- Where an elbow or hand would pass through a wider torso than the dummy's, the arm is turned out just enough.
- Fitted clips are cached per model in `<model>/anims/` (made again only after *Rig again*). The picked ones are merged
  with the model's 4 preset clips into a **new** file, `animated_library.glb` (and `animated_library.fbx` on request),
  which the *Animated GLB* and *Animated FBX* buttons then download. `rigged.glb` itself is never changed.
  A clip made for another skeleton is refused rather than played wrong.

`node tests/anim_library_api.mjs <server> <model ids> <clip ids>` fits clips through the API and checks each one
(ankle drop, pinned-foot slide). `tools/anim_sheet.py` (Blender, Workbench) draws an animation sheet of a model's clips
for checking by eye, and `tools/shoot-library.mjs` checks the drawer on the page at 1280, 700 and 2560 px wide.

### Convert to code (after a model is made)

A finished model can be turned into **one small HTML program** that rebuilds it in the browser and makes variations of
it by seed: no mesh file, no pictures, no network. Press **Convert to code** under the viewer (or `POST
/api/models/<id>/code` with `{"tier": "standard", "seed": 0}`).

- **Three sizes.** Low is about 100 kB, Standard 250 kB, High 500 kB. Each is fitted for the best match its bytes can
  buy; on the test robot they reach 98.7%, 99.3% and 99.5% silhouette overlap with mean colour differences (ΔE₀₀) of
  4.5, 2.9 and 2.2 (`experiments/pure-code/RESULTS.md` has the sweeps and the other models). A simple model comes out
  smaller than its limit.
- **Seeds.** Seed 0 is the fitted model itself. Any other number is a variation: the model is split into 8 to 30
  parts, each part gets its own length, girth and a small offset within fixed ranges (0.8 to 1.25), mirrored pairs
  share their numbers, and the colours shift a little within a small limit. The panel's seed box, **Re-roll** and
  **Original** change the live preview at once; `program.html?seed=7` opens a chosen one.
- **It runs on this PC and uses no tokens.** The fit is a short CPU job on the server's second queue (`code_job.py`
  starts `python -m emesh.codegen`), 5 to 60 s depending on the size. Changing only the seed never fits again.
- **Where it goes.** `code/<tier>.html` and its report `code/<tier>.json` are saved in the model's own folder under
  `.evani/tabs/emesh/models/<id>/`, listed with the model's other files and kept the same way. **Download HTML** saves
  a copy that opens on the seed on show.
- **Send to Evani.commons** (in the Evani tab) starts a small Evani helper that packs the program for the Evani
  library (the page with the library's loading screen, a picture, a README, a licence) and runs the upload check. It
  is told not to publish. The tab then shows the picture and asks whose work it is and who may find it; only your
  **Publish** click hands it on to Evani.App's own publish step. Packing uses a few tokens.
- **AI touch-up** (in the Evani tab) starts a helper that polishes a copy of the program's code over a few rounds and
  leaves it beside the program as `code/<tier>-touchup.html`; the panel then offers *Converted* and *Touched up*. This
  is the one step that really uses tokens, and the button says so.

How it works, in short: `backend/emesh/codegen/` fits a signed-distance grid, a colour palette and (from 250 kB) a
front-detail field to the GLB, reuses the model's mirror symmetry, and packs them as 7-bit text into a page with a
20 kB runtime (`runtime.js`, minified into `page.min.js` by `node tools/build-codegen.mjs`). The parts for the seeds
come from `parts.py`: pieces cut where the local thickness changes, folded on the mirror plane and joined where a
joint is wide. It builds on the ideas of CoACD (MIT, notice in `codegen/LICENSE-COACD.txt`), which can be used in
its place for comparison (`tools/codegen_parts.py --methods auto,coacd,coacd-plain`) but is not installed by setup:
it takes minutes a model where ours takes a second. `tools/codegen_sweep.py` converts a model with several settings
and scores each against the original in a hidden browser.

### How the Evani tab reaches the server

Evani.App's custom tabs run sandboxed and **may not connect to a server on this computer**: localhost is refused
for tab network access. They may read the open project's files and copy a project file into their own folder.
So the tab and the server talk through files (`backend/emesh/tab_bridge.py`):

- **Tab to server:** the tab copies the chosen picture into `<project>/.evani/tabs/emesh/requests/`. The file name
  carries the request, for example `r123~gen~q=standard~s=1~t=2048~n=<name>.png`. Rig, export, cancel and delete
  requests work the same way. For several pictures of one object the tab first copies each extra picture as
  `r123~view~i=2.png` (3, 4), then sends the gen request with `~v=<how many>`; the server waits up to a minute for
  them and keeps them with the model.
- **Server to tab:** the server writes `<project>/.evani/tabs/emesh/status.json` (a heartbeat, the answers and the
  models with their progress) and keeps the models in `<project>/.evani/tabs/emesh/models/<id>/`.
  Files over 6 MB are also split into parts, because the tab reads up to 8 MB at a time.
  That folder ignores itself in git.

The server picks up projects under `EMESH_PROJECT_ROOTS` and finds saved jobs in the tab's models folder,
`outputs/jobs` and any registered job folders. The tab can open and download saved models with the server off.
New jobs from the tab, HTTP API and scripts such as `tools/capability_eval.py` keep their models, exports
and thumbnail images together in `.evani/tabs/emesh/models/<id>/`. The API saves to the E.Mesh project by
default. Set `EMESH_PROJECT_DIR` when running an isolated server for another project.
Evani.App's file register keeps the E.Mesh models folder for good under the purpose “E.Mesh model outputs.”
Downloads go through Evani's Save window, up to 24 MB per file. Bigger files stay in the project folder.

To register an existing jobs folder in this project, run this from the checkout in PowerShell.

```powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe tools\register_models.py --jobs .evani/tmp/capability-eval/outputs/jobs
```

The script writes the tab's saved-model catalog and any needed file parts. The original jobs stay where they are.

## Models used and their licences

| Part | What it does | Licence | Limits that matter if Evani offers this to customers |
|---|---|---|---|
| [TRELLIS.2-4B](https://huggingface.co/microsoft/TRELLIS.2-4B) (Microsoft) | Picture to 3D shape and PBR texture | MIT | None |
| [TRELLIS-image-large](https://huggingface.co/microsoft/TRELLIS-image-large) sparse-structure decoder (Microsoft) | Part of the TRELLIS.2 pipeline | MIT | None |
| [TRELLIS.2 Windows build](https://github.com/IgorAherne/TRELLIS.2-stableprojectorz) (StableProjectorz) | Windows wheels and low-memory mode | MIT | None |
| nvdiffrast / nvdiffrec (NVIDIA, inside that build) | Rasterising and texture baking | NVIDIA Source Code License (non-commercial) | **Non-commercial use only.** A paid service needs NVIDIA's permission or a replacement. |
| cubvh (inside that build's cumesh wheel, as `_cubvh.pyd`) | Closest-point search while remeshing | NVIDIA Source Code License (instant-ngp, non-commercial) at the pinned commit | **Non-commercial use only.** cubvh became MIT only later (191b020, August 2026); the pinned wheel bundles the older code. |
| DINOv3 ViT-L (Meta), mirrored by the Windows build | Reads the picture for TRELLIS.2 | DINOv3 License | Meta's own licence: read its terms (attribution, acceptable use) before offering it to customers |
| [RMBG-2.0](https://huggingface.co/briaai/RMBG-2.0) (BRIA), mirrored by the Windows build | Cuts the background out of the picture | CC BY-NC 4.0 | **Non-commercial use only.** Commercial use needs a BRIA licence or a swap to an MIT background remover such as BiRefNet. |
| [BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet) (ZhengPeng7), the AMD path only | Cuts the background out of the picture, in place of RMBG-2.0 | MIT | None |
| [RTMPose-m](https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose) (OpenMMLab) | Finds body joints for rigging (ONNX on the CPU) | Apache-2.0 | None |
| [Blender 4.5 LTS](https://www.blender.org) | Rigging, skinning, animation, FBX; run headless as a separate program | GPL-3.0 | None for the files it makes. Shipping Blender itself means following the GPL. |
| [three.js](https://threejs.org) | The 3D viewer | MIT | None |

All of these allow local personal use. RMBG-2.0 (BRIA, CC BY-NC 4.0) is **non-commercial only**, and DINOv3 comes
under Meta's own DINOv3 License; setup downloads both (pinned by SHA-256). The full list, with links and conditions,
is in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). E.Mesh's own licence is described under "Licence" below.

**Not used:** Hunyuan3D 2.x/2.1 (Tencent). It is strong, but its licence does not apply in the EU, UK or South Korea,
so it can't be used from Denmark.

**Why TRELLIS.2-4B:** it was the best-quality free, locally runnable picture-to-3D model at the time of building
(December 2026). It makes real PBR materials (base colour, metallic, roughness), and its MIT licence has no regional
limits. The Windows build's low-memory mode keeps one stage on the card at a time, so it fits an 8 GB card.

## Licence

E.Mesh's own code is licensed under the [MIT License](LICENSE) (Copyright (c) 2026 Chris Pearson (snoaper)).

The parts that setup downloads keep their own licences. They are not covered by E.Mesh's licence, and this repository
does not contain them. [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) lists each one with its licence, link and
conditions. CoACD's licence text is kept in `backend/emesh/codegen/LICENSE-COACD.txt` and three.js' in
`web/dist/LICENSE-THREE.txt`.

**Non-commercial for now (the NVIDIA path).** Four downloaded parts do not allow commercial use: NVIDIA's nvdiffrast
and nvdiffrec_render (NVIDIA Source Code License, research or evaluation only), cubvh bundled inside the cumesh wheel
(NVIDIA's instant-ngp Source Code License at the pinned commit, non-commercial) and BRIA's RMBG-2.0 (CC BY-NC 4.0).
The Meshy animation clips are the owner's own outputs only, not for redistribution. Until they are replaced, **E.Mesh as
installed on an NVIDIA card is for non-commercial use only**, whatever licence its own code has.

**The AMD path has none of them.** On a card from AMD's list (see [docs/amd.md](docs/amd.md)) setup installs neither
nvdiffrast, nvdiffrec_render, cumesh (with its cubvh), flex_gemm nor o_voxel's compiled part: E.Mesh's own MIT code
stands in for them (`backend/emesh/portable/`), and BiRefNet (MIT) replaces RMBG-2.0. Its parts are listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md), "The AMD path".

## No internet while generating

- The model worker runs with `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1` and the weights folder as its only source.
- It refuses every network connection or name lookup that would leave this computer. Each job records any blocked
  attempt in its result (`network_blocked`, normally empty).
- Blender runs with `--factory-startup`, which means no add-ons and no online access.
- The pose finder runs from a local ONNX file.
- The server binds to 127.0.0.1 and makes no outgoing calls.

## Tests

```bat
emesh test                     :: quick tests, stand-in engine, no graphics card needed
.venv\Scripts\python -m pytest -m gpu       :: real generation on the card, offline (needs the weights)
.venv\Scripts\python -m pytest -m blender   :: rigging and FBX through Blender
node tests/validate_glb.mjs <file.glb>      :: Khronos glTF validator
```

`tests/tab_harness/` runs the tab's own page with a stand-in Evani bridge. `tests/tab_harness/drive.mjs`
then drives text prompt, picture, model, viewer, download and rig in a hidden, muted browser.
Its stand-in resource check can fake a PC (`?hw=low-vram`, `no-nvidia`, `low-ram`, `laptop`, `not-allowed`) to show the
tab's hardware gate. `tests/test_hardware.py` checks the hardware rules with faked readings (pass, no NVIDIA card, low
card memory, low RAM, low disk, Windows 10, old driver) and that setup stops before installing anything;
`tests/hardware_gate.mjs` does the same for the tab's own check and its requirements table.
`tests/test_colour_match.py`, `tests/test_projection.py` and `tests/test_rig_face.py` cover the colour test, the
picture projection (glow finding, colour curves, textures written into a GLB) and the face check.
`tests/tab_textures.mjs` (`npm run test:textures [more.glb ...]`) loads a textured still model and a rigged copy into
the viewer under the Evani tab's own page rules (no `fetch()` at all, pictures from `blob:` allowed) and checks each
shows its base-colour texture. three.js reads a GLB's textures with `fetch(blob:)` by default, which the tab refuses,
so the viewer decodes them through an `<img>` instead (Dec 2026: every model showed plain white in the tab). The tab
harness serves its page under the same rules, so such a break shows there too.
`tests/test_multiview.py` checks the several-pictures maths against TRELLIS.2's own flow sampler (one pass per
picture, averaged, then guidance) and the upload, inbox and tab-mailbox routes. `node tests/multiview_ui.mjs` drives
*Other angles* on the web page and in the tab harness with the stand-in engine, at 1280, 700 and 2560 px wide.
`tests/test_codegen.py` covers Convert to code without a browser (the packed text, the byte limit, seeds, the part
split, the server job, the HTTP API and the mailbox); `node tests/code_ui.mjs [model.glb] [--shots]` drives it on the web
page and in the tab harness: live preview, seed 0 equal to the saved program pixel for pixel, download, the library
and touch-up hand-offs with stand-in helpers, at 1280, 700 and 2560 px wide.
`tools/shoot.mjs` and `tools/shoot-states.mjs` take the hidden, muted pictures used for review.
`tools/compare-models.mjs <out.png> "<label>=<model.glb>[@<degrees>]" ...` draws several models side by side from the
same camera (textured and clay).

## Layout

```
emesh.cmd             setup / start / test / ctl (the tab's install, start, stop and status)
setup/setup.py        card check, environment, weights, Blender
backend/emesh/        server.py (API + page), launcher.py (ctl: start, stop the process tree, install, status),
                      jobs.py (history + one-at-a-time queue), tab_bridge.py (the tab's mailbox),
                      engines/ (TRELLIS.2 worker, stand-in), export.py (GLB checks, OBJ, FBX), rig/ (pose finder + rigging),
                      blender/ (headless Blender scripts)
                      codegen/ (Convert to code: fit, parts, seeds, the program's runtime), code_job.py (its server job)
web/                  the page (index.html, style.css, src/*.js -> dist/emesh.js via `npm run build`)
tab/                  the Evani tab's page (`npm run build:tab`)
tests/                quick tests, GPU and Blender tests, tab harness
```

Not in git: `.venv/`, `models/`, `vendor/`, `outputs/`, `inbox/` pictures and `emesh.local.json`.

## Project governance

[Chris Pearson (@snoaper)](https://github.com/snoaper) is the sole maintainer of this official repository. He sets the project's direction, decides which contributions to merge, appoints maintainers and publishes official releases.

Community contributions are welcome. You can fork this project, maintain your own version and share it under the [MIT License](LICENSE). Independent forks are unofficial unless Chris explicitly endorses them.
