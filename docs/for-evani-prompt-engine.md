# E.Mesh: when Evani's prompt engine should choose it

Machine-readable version: [`backend/emesh/capability.json`](../backend/emesh/capability.json).
Evidence: [`docs/capability-eval.md`](capability-eval.md) (13 objects in 11 categories, December 2026).

## What it is

A local picture-to-3D generator on this PC's NVIDIA card (TRELLIS.2-4B). One picture (or up to four) of one object
becomes a textured PBR model (GLB; OBJ and FBX on request) in about **1-6 minutes** at Standard. Standing
two-legged characters can then be **rigged** (about 15 s) and given any of **423 library animations** (walk and run,
fighting, jumps and climbing, everyday, dancing; 5-15 s each). Four-legged animals standing on their legs (horse,
dog) are rigged with a quadruped skeleton and get Idle, Walk, Trot, Canter, Gallop and Jump (about 30 s). Free and
offline once installed; no credits.

## Choose E.Mesh when

- The user wants a **3D model of one thing** from a picture or a description (make the picture first with
  generate_image: plain light background, whole object, three-quarter view from slightly above, even light).
- It is a **character** (person, humanoid, robot, mascot) and they want it **rigged or animated**: this is its
  strongest case. Use a standing A-pose picture with the arms away from the body.
- It is a **four-legged animal** (horse, dog, wolf, deer...) they want as a model or **animated walking, trotting,
  cantering, galloping or jumping**: use a picture of it standing side-on or three-quarter with all four legs
  apart down to the ground. Meshy's four-legged library clips aren't available yet; the six generated gaits are.
- It is a **bird or creature** they want as a still model (no rig for those).
- It is **furniture, a building, a prop, a weapon, a vehicle, a tree or a simple boat** for a game, scene or preview.

## Think twice, or say what to expect

- **Cars, weapons with engraving, boats with a few ropes, trees:** fine for games and previews; paint is flat and small
  ornament softens. Say so.
- **Exact colours** (a brand colour, a product shot): colours can drift; check the result.
- **Real-time games:** the mesh is dense (about 200k triangles); plan to decimate.

## Don't choose it

- **Dense thin detail:** a ship's full rigging, fences, chains, wires, spokes, flowing hair strands; also readable
  text and logos. They come out chunky or broken, and High quality barely helps.
- **Rigging birds, objects, or animals that lie, sit, rear or hide their legs under fur:** refused. Use another tool
  for those.
- **Scenes, rooms, landscapes or several objects in one picture;** CAD-accurate or measured parts; models that must
  come apart into moving pieces (doors, wheels).
- **A PC that can't run it:** needs an NVIDIA card with 8 GB or more, 32 GB RAM, Windows 11, about 35 GB free.
  Don't offer it there.

## Before using it

1. **Can this PC run it?** `python setup/hwcheck.py --json` (exit 0 = yes), or resource_check: NVIDIA, 7.5 GB or more
   of card memory, 30 GB or more RAM.
2. **Is it installed?** `.venv/Scripts/python.exe` exists, `emesh.local.json` says `"setup_done": true`, and the
   TRELLIS.2-4B weights are in `models/hf/hub/`. If not, **ask the user** whether to install it (about a 25 GB
   download, 30-60 minutes; `emesh setup`, which checks the hardware first and installs nothing on a PC that falls
   short).
3. **Is it running?** `GET http://127.0.0.1:8931/api/health`. If not, start it with `emesh` in the EVANI.Mesh folder.
   Never stop a server the owner started.
4. **Memory:** a job holds about 22 GB of RAM. Check resource_check first and send one job at a time.

## How to ask for a model

- **HTTP:** `POST /api/models` (multipart: `file`, optional `views` up to 3, `quality` standard, `texture_size` 2048),
  then poll `GET /api/models/{id}` until `state` is `done`, then download `urls.glb`. Characters:
  `POST /api/models/{id}/rig`, then `POST /api/models/{id}/anims {"add": [clip ids]}`; clip ids from
  `GET /api/animlib`.
- **From an Evani tab (no localhost access):** the file mailbox in `<project>/.evani/tabs/emesh/requests/`, answered
  in `status.json`; see `capability.json` → `requests.tab_mailbox`.

## Licences in one line

Fine for the owner's own use. Before offering it in a paid product: two parts are non-commercial (NVIDIA's
nvdiffrast and BRIA's RMBG-2.0 background remover), DINOv3 has Meta's own terms, and the animation clips came from
the owner's Meshy account for his own use.
