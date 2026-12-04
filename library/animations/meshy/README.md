# Meshy animation library (for E.Mesh)

**Source:** Meshy's animation library (https://api.meshy.ai, `/openapi/v1/animations`), made on the owner's own
Meshy account with his credits, **for his own use**. The clip files are kept out of git (see `.gitignore`); only
this README and `manifest.json` are tracked.

- `dummy_mesh.glb`: the plain mannequin made with Meshy text-to-3D (meshy-6-lite, T-pose), 15 credits.
- `dummy_rigged.glb` / `.fbx`: that dummy rigged by Meshy (biped, 24 bones, Mixamo-style names), 5 credits.
- `clips/<action id>_<key>.glb`: each library animation played on the rigged dummy (skeleton + mesh + one clip,
  30 fps), 3 credits each.
- `manifest.json`: every two-legged clip in the library: `action_id`, `name`, `key`, `category`,
  `sub_category`, `priority_group`, `duration` (s), `frames`, `file`, `bytes`, `status` (`done`, `todo`,
  `failed`), `credits`, `task_id`. Four-legged (animal) clips are skipped: Meshy refuses them on a biped rig.

Downloaded in batches of exactly 20 requests (send 20, wait for all, download, then the next 20) with
`tools/meshy/download_anims.mjs` (resumable: a clip already done or in flight is never paid for twice).
Order, as the owner asked: plain core locomotion, then all fighting, then jumping, climbing and acrobatics, then
locomotion variants, everyday actions, emotes and gestures, dances. The run stops when the balance would fall
below the floor (`--floor 300`, the owner's "keep 300 credits spare").

E.Mesh retargets these clips onto its own rigged characters (backend/emesh/blender/retarget.py).
