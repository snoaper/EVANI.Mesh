# Motion and diagnostics

## Find or reuse a template

1. Read `evani_skeleton` on the target biped. Call `evani_templates` with `query`, optional `category` or `source`, and `offset` for the next page. It returns up to 40 entries by default. Use the exact returned key. Identical names may refer to different collections.
2. Apply it with `evani_template`. Supply `id`, `revision`, `key` and optionally a fresh `name`, `speed` from 0.5 to 2, `mirror` and `in_place`. Fitted interactions require travel. Save the resulting active GLB. The original clip remains selectable. When a pending motion request must be fulfilled using its request ID, use `evani_motion` or `evani_interaction` as described below.
3. Use `evani_save_template` with the source character’s `id`, `revision`, `source` clip name and optional template `name`. This creates a personal motion under **My templates**. Apply its returned key to another biped. No geometry or account files are copied. Verify original and fitted clips and inspect foot placement. Avoid publishing personal motion files.

## Make a clip

1. Inspect `evani_model` and `evani_skeleton`. Use the real bone names, rest positions, source clip duration and revision. If the source has no skeleton, run `evani_rig` on an appropriate character and wait for completion. Imported rigs with one skin are supported.
2. Use `evani_motion` for custom actions. Codex authors key poses, timing, easing and root travel. Choose a new clip name. Use `source: Rest` to animate from scratch, or specify an existing clip to add offsets. Match contact poses, prepare the movement, follow through and settle. Keep joint lengths unchanged. For loops, match first and last poses.
3. Each rotation track has `bone`, `space` and `keys`. Each key is [seconds, X degrees, Y degrees, Z degrees]. Use strictly increasing times. `model` uses global axes after parent motion. `local` rotates about the bone's own axes. All rotations are relative to the sampled base pose. An optional `travel` track takes [seconds, X, Y, Z] in fractions of skeleton height. On an Evani biped, Y is up and +Z is forward. Bend the elbow with the forearm bone. Move the elbow itself by swinging its upper arm.
4. Sample the resulting clip with `evani_skeleton` using `clip` and `seconds`. Compare world joint positions in `pose` and local quaternion rotations in `local_rotations_xyzw` for gestures like a nod that rotate a joint in place. Run `evani_analyze` with the clip name and inspect playback. If an arm pulls out the torso, check its weights before changing the motion. Share the latest GLB or scene when requested.

For example, after checking the actual skeleton and revision, a short nod on a rig with a Head bone could use this payload. Substitute the current model ID and revision.

```json
{
  "id": "scout", "revision": 0, "source": "Rest",
  "name": "Soft nod", "seconds": 1.4,
  "tracks": [
    {"bone": "Head", "space": "model", "keys": [
      [0,0,0,0], [0.18,-3,0,0], [0.47,12,0,0],
      [0.68,15,0,0], [1.12,-2,0,0], [1.4,0,0,0]
    ]}
  ]
}
```

## Stair and door actions

Use `evani_interaction` on a standing Evani or Mixamo-style biped with named three-joint arms and legs. The tool fits a generated reference prop. It cannot infer contact geometry from an arbitrary environment. Choose `kind` and a unique `name`, then add optional dimensions only when needed. State which hand or foot is leading.

- `stairs` uses `steps`, `rise`, optional `depth`, and `gait` of `auto`, `together` or `alternate`. Choose auto first. The solver rejects a tread shorter than the shoe and switches short legs to step together.
- `door` accepts `direction` of `pull` or `push`, `angle` in degrees, optional `handle_height`, `reach`, and `side` of `right` or `left`. `car_door` pulls outward. Dimensions are fractions of model height. A rise of 0.075 means 7.5 percent. Seconds set the duration.
- The latest character model contains the skeletal clip. For a synchronized door, car panel or stairs in other software, save the named scene key in `result.scenes`. The scene GLB contains the selected motion only. Validate hand clearance and planted feet through the swing. A solved hand target does not prove that the entire mesh clears the prop.

## Fix or hand off a correction

Use `evani_analyze` before and after repair. It checks welded topology, cross-limb skinning, edge growth and penetration relative to the original floor. The clip summary includes the worst sampled frame. The first 16 clips are scanned by default. Select a named clip to check others. Separate components, open borders and small amounts of stretch can be intentional.

`evani_repair` with `weights: true` isolates clearly separated feet and hands. Outline-fitted bipeds also get shoulder blending and ankle calibration when needed. Choose `floor: true` for unintended floor crossings. For floor-only repair set `weights: false`. These actions keep the source GLB and save a new revision. Avoid floor correction on intentional changes of ground level or around external interaction constraints. Recheck the relevant frames. Do not promise collision-free motion on untested poses.

For manual adjustment, open **Edit motion**, scrub to the issue and drag a handle. Use **Move** arrows and **Rotate** rings in model or local axes, or drag the center freely. A single **Whole clip** key keeps an adjustment across the motion. For a short fix use **Nearby frames**, **Frame range** or **From this frame**. Turn on **Keep wrist in place** before the elbow drag to preserve the hand path. The equivalent control at the knee preserves the ankle.

**Simple** shows the user's keys. **Advanced** shows individual joint rows with source samples, inherited motion and user changes. Drag an orange key, drag a point in the blue movement to retime it, or shift the row using the double arrow. Retiming a parent also affects its children. **Stretch** shows current deformation. **Weights** reveals the selected bone's influence. Compare with **Original**, then choose **Save clip → Save and replay**.
