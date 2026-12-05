# What E.Mesh is good at: capability test, December 2026

**Question (the owner's):** what is E.Mesh good for? His guess: good for bipeds, people and animals; poor for fine
detail such as boats; maybe OK for cars.

**Answer, short:** the guess is right about people and animals, and E.Mesh is better than expected at almost
everything else: furniture, buildings, props, weapons, a simple boat and a car all came out as recognisable, solid
models. What it really can't do is **very thin, dense detail** (a ship's full rigging, small engraving, printed text).
Rigging and the animation library work **only for two-legged standing characters**. They worked on all three tried,
and the test found a defect: a horse was wrongly rigged as a person. That is now fixed and the horse is refused.

![All 13 results: picture, then the model from two angles, textured and clay](capability-eval/overview.jpg)

## How it was tested

- 13 pictures made with Evani's image maker (ChatGPT plan): one object each, plain light-grey background,
  three-quarter view from slightly above, even light.
- Each one made with the existing engine (TRELLIS.2-4B) at **Standard** quality (1024 cascade, 200k faces, 2048
  textures, seed 1), on a private E.Mesh server (port 8937, its own outputs folder). The owner's own server and jobs
  were not touched.
- Characters were rigged (`POST /rig`), then given two library clips: **Casual Walk** (#30) and **Attack** (#4).
  Animals were also sent to rigging to see whether they are refused.
- Earlier evidence used too: the robot gardener (High, Dec 4, good, rigged with 7 library clips) and the pirate ship
  (Standard, High, three-quarter and 4-picture runs, Dec 4).
- PC: RTX 4060 Ti 8 GB, 64 GB RAM, Windows 11, busy with other work (several other helpers ran in between).
- Pictures: `.evani/shots/capability-eval/` (on this PC; `.evani` is not in git). For each object:
  `NN-<name>.png` = input picture | the model from a three-quarter and a back three-quarter view (the side the
  picture can't show), textured on top and clay (shape only) below. `anim-<name>.png` = walk (top row) and attack
  (bottom row), 6 moments each, drawn in Blender. `08-boat-closeup.png` = the ropes close up.
  Earlier: `.evani/shots/ship-quality/ship-quality-comparison.png`, `.evani/shots/robot-anim/`.

Scores are 1 (bad) to 5 (as good as the picture), judged by eye from those pictures.
**Shape** = outline and proportions, including the unseen back. **Texture** = colours and materials.
**Fine detail** = small parts and prints. **Rig/anim** = rigging and the two library clips (n/a: not a biped, and
correctly refused).

## Results

| # | Object (category) | Time (Standard) | Shape | Texture | Fine detail | Rig / anim | Notes |
|---|---|---|---|---|---|---|---|
| 1 | Knight in plate armour (person) | 234 s | 5 | 4 | 4 | 4 | Armour plates, plume and fleur-de-lis prints kept; back plausible. Rig confidence 0.76; walk and attack clean, the cloth tabard stretches in the deepest lunge. |
| 2 | Cartoon robot (stylised robot) | 79 s | 5 | 4 | 4 | 5 | Near perfect; glowing face kept. Slight green tint on the unseen back. Rig 0.60; both clips clean. |
| 3 | Villager woman (person) | 215 s | 5 | 4 | 4 | 4 | Face, hair bun, belt, rolled sleeves all there. Rig 0.87; clips clean, a few loose hair strands streak down while moving. |
| 4 | Golden retriever (four-legged animal) | 136 s | 5 | 4 | 4 | n/a | Fur shapes, face and tail excellent; the back is redder than the picture. Rigging refused (right: no quadruped rig). |
| 5 | Horse (four-legged animal) | 121 s | 5 | 4 | 4 | 1, now n/a | Very faithful; the back hooves have a green tinge. **Rigging wrongly accepted it** (pose score 0.32 just over 0.30) and the walk tore the mesh apart (`anim-horse.png`). Fixed: refused now (see below). |
| 6 | Macaw parrot (bird) | 241 s | 5 | 5 | 4 | n/a | Best texture of the set; feathers, claws, beak all right. Rigging refused (right). |
| 7 | Red sports car (car) | 333 s | 4 | 3 | 3 | n/a | Body, wheels, spoiler and grille right. Paint flat red, windows dark, panel lines and lights soft; the colour touch-up was skipped (colours didn't line up). OK, not showroom. |
| 8 | Fishing boat with mast and ropes (boat) | 173 s | 4 | 4 | 3 | n/a | Better than expected: hull, cabin, mast, furled sail and the main ropes are there as continuous strands, about 2-3x too thick; pulleys and cleats become blobs, windows flat. |
| - | Pirate ship, full rigging (boat, Dec 4) | 785 s (High 2369 s) | 4 | 2 | 2 | n/a | Hull and sails good; dense rigging chunky, broken or webbed; texture dark. High and 4 pictures helped only a little. |
| 9 | Mid-century armchair (furniture) | 382 s | 5 | 3 | 4 | n/a | Shape excellent (thin legs, armrests, cushions). Teal fabric came out dark blue (colour touch-up skipped). |
| 10 | Ornate longsword (weapon) | 52 s | 4 | 4 | 3 | n/a | Blade, guard, grip and gem right; engraving softened to bumps, gold reads coppery. |
| 11 | Fantasy cottage (building) | 341 s | 5 | 4 | 4 | n/a | Roof tiles, timber frame, chimney, door, lit windows, plants and base all there; back invented sensibly. |
| 12 | Treasure chest (prop) | 746 s* | 5 | 5 | 4 | n/a | Coins, padlock, iron bands and studs all there; closed back invented well. The crown stamps on the coins soften. |
| 13 | Oak tree (plant) | 379 s* | 3 | 3 | 3 | n/a | Trunk, roots and grass base good; the canopy came out narrower and taller than the picture, leaves are clumps of one flat green (colour touch-up skipped). OK for a background tree. |

Times are the engine's own generating seconds (Standard), on a busy PC (*: chest and tree ran while the PC was at 94-95% memory and the card was full from other work, so they took about twice as long); add 30-60 s for the first job while the model
loads. Rigging took about 10-15 s and the two library clips 5-10 s together. Peak card memory 3.2-4.9 GB on every
job (8.7 GB reported for the last two: the card was shared with other work then). Peak system memory: the 3D worker holds about 22 GB, so this 64 GB PC (about half full with other work) reached
82-90% during each job.

## What it is good, OK and poor at

**Good (shape 5, texture 4-5): choose E.Mesh.**
- People and humanoid characters, realistic-stylised or cartoon, standing in an A-pose: model **and** rig **and**
  library animations all work.
- Stylised robots and mascots.
- Four-legged animals and birds (the **model** only; no rig).
- Furniture, buildings and chunky props with clear, solid shapes (armchair, cottage, treasure chest).

**OK (shape 4, texture 3-4, fine detail 3): fine for games and previews, not for close-ups.**
- Cars and other vehicles: right shape, flat paint, soft panel lines.
- Weapons and tools with engraving or filigree: shape right, small ornament softened.
- Simple boats with a few ropes: ropes survive but too thick.
- Trees and leafy plants: trunk and base good, canopy simplified into clumps of one green, proportions can shift.
- Anything whose exact colour matters: colours can drift (teal to blue) when the touch-up step can't line the picture
  up.

**Poor (fine detail 2): pick another way, or expect clean-up.**
- Dense thin structures: full ship rigging, wire fences, chains, antennas, bicycle spokes, hair strands. They are
  thinner than one cell of the 3D grid (1/1024 of the object at Standard, 1/1536 at High) and come out chunky,
  broken or webbed. High quality helps only a little.
- Small printed text, logos and fine engraving.
- Rigging anything that isn't a two-legged standing character (four-legged animals, birds, vehicles): not supported;
  refused.

## Defect found and fixed

![Knight: walk and attack, clean](capability-eval/anim-knight.jpg)
![Horse before the fix: rigged as a person, the mesh tears](capability-eval/anim-horse.jpg)

The character check (`backend/emesh/rig/__init__.py`, `assess`) trusts the pose finder when it "finds" a body, and
then skips the shape test. On the horse's front picture the pose finder scored 0.32 (bar: 0.30), so the horse was
rigged with a human skeleton and the walk tore it apart. Standing people measure 0.26-0.34 as deep (front to back)
as they are tall; the horse 1.05, the dog 1.22, the parrot 1.28. New rule (`standing_shape`): when the pose finder
found the body, the model must also be at most 0.6 as deep as it is tall. Re-checked through the real pipeline:
horse, dog and parrot refused; knight, robot and villager still rigged. `tests/test_rig_shape.py` covers it with the
measured boxes, including the owner's own robot.

## Other notes

- **Colour touch-up:** on 4 of the 13 new models (car, boat, armchair, tree; also the High ship earlier) the picture-projection
  step left the texture as baked, because the outline or the colours didn't line up well enough. Those are the
  models whose colours drifted most.
- **Orientation:** TRELLIS.2 doesn't always face a model the same way (the cottage and boat came out turned). Turn it
  in the game or viewer.
- **Mesh:** about 190k-200k triangles at Standard, 12-17 MB GLB. Good for offline renders and previews; decimate for
  real-time games.
