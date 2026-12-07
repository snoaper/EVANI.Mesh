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

## Four-legged clips

`tools/meshy/download_quad.mjs` gets Meshy's 127 four-legged (quadruped) clips the same way: listing is free and is
kept in `manifest_quadruped.json` (tracked), in priority order (idle, walk, run, jump, then the rest; horse, dog,
wolf, then the other animals). Before any clip it has Meshy rig a four-legged dummy (E.Mesh's own test horse,
`dummy_quadruped_mesh.glb`, `animation_type: quadruped`) and saves the rig's bone names (`dummy_quadruped.json`), so
the clips can be mapped onto E.Mesh's quadruped skeleton by name. Clips go to `clips_quadruped/`. It never buys
credits and stops at the floor (`--floor 300`). On 7 Dec 2026 the balance was 301, so nothing was downloaded; run it
again after the monthly credit reset (about 29 Dec): `node tools/meshy/download_quad.mjs --floor 300`.

Meshy's Terms of Use (read 7 Dec 2026) say nothing specific about the animation library. Section 3.1 licenses
Meshy's animations and rigs ("Service Assets") only as incorporated into, and needed to use, your own output;
section 3.2 gives paid-plan users ownership of their output (free plan: Meshy owns it, CC BY 4.0 with credit). Keep
the clips local to E.Mesh; don't publish or share them on their own.
