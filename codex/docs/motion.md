# Editing motion and diagnosing deformation

Open a rigged GLB or start with **Scout → Edit motion**. The included sample already has a skeleton and five animations. Rigging a new character and exporting FBX use Blender. Editing, diagnostics, smaller Web downloads and interaction previews work on a compatible rig without a model download.

## Adjust the rig before or after animation

If the elbow bends at the wrong place on the arm across several motions, change its pivot. If it bends in the right place but hits the body during one wave, use a motion correction on that clip.

![Evani Mesh rig editor with the joint controls and a bend test](../plugins/evani-mesh/assets/rig.png)

1. For a standing biped without a skeleton, choose **Set up rig**. Local Blender fits the skeleton and skin first. For an existing compatible rig, choose **Edit rig**. The quadruped fitter includes its gait when it builds the rig.
2. Select a joint on the body or from the list. Drag the center or an axis arrow, or enter X, Y and Z in model units. Other pivots stay in place by default. **Move children too** carries the connected chain along. **Mirror left and right** reflects the adjustment across the model's X axis for paired joints.
3. Use **Bend test** and choose a rotation axis. Scrub or play an existing clip to check the moving mesh. Compare with **Original**, inspect **Weights** or **Stretch**, and undo or reset the pivot as needed. The test bend is temporary.
4. Choose **Save rig copy**. On a new biped, **Add starter clips on save** adds Idle, Jump, Walk and Wave. Clear it to start with just the fitted skeleton. Apply a template or open the motion editor on the new copy.

The editor updates inverse bind matrices to preserve the resting surface. It retains joint rotations and offsets existing translation tracks. Skin weights stay attached to the same joints. If a torso point follows a moving arm or one boot drags the other, inspect the weights separately. After a change in limb length, review foot plants and door handles. For an interaction that needs refitting, create a new interaction on the adjusted rig.

In Codex, call `evani_rig` with `setup_only: true` for the first fit. Wait for `evani_model` to finish. Use `evani_skeleton` on either a new or animated model. Read the actual node numbers, rest coordinates and revision. Pass `evani_rig_edit` the source `id`, that `revision` and a list of `joints`, each with its numeric `node` and absolute three-component `position`. Include both sides for mirrored edits. The result has a new model ID. Use that ID to preview, animate or save.

## Fix an elbow during a wave

If the whole arm reaches overhead and the hand points sideways, open **Templates → Friendly wave → Push to character**. At 1× speed, the fitted two-second wave has a single held elbow move, forearm turns, wrist follow-through and a small head movement. Use **Mirror** to switch hands. This is also the Wave preset on newly fitted Evani bipeds. The original Scout recording remains in the library.

If the hand path is right but the inside of the elbow folds into a point, play that clip and choose **Analyze**. The elbow check looks for triangles that turn inward or shrink below a quarter of their resting area. Click **Inspect right elbow** or **Inspect left elbow** to zoom to the flagged triangles. Return to **Analyze** to review repair options. When the test finds a better weight blend, choose **Smooth elbow bends → Save repaired copy**. This changes the shared skin without moving joints or replacing animation keys. Inspect the result from both sides, then check other clips that use this rig. You can still select the previous version.

To adjust the hand or elbow position yourself, use the steps below.

1. Play the clip. Pause where the elbow collides and choose **Edit motion**. The frame ruler uses 30 frames per second.
2. Select **Right elbow**. Leave **Apply to** on **Whole clip**. Drag the orange center to swing the upper arm around the shoulder. One drag creates a key. The correction stays active while the original wave continues. A second whole-clip key smoothly changes the amount between the two frames.
3. If you like the hand path, turn on **Keep wrist in place** before the drag. The elbow swivels around the shoulder-to-wrist line. That line is recalculated at each frame to preserve hand position and orientation along the original path. A straight arm has no room to swivel. Knees have an ankle option.
4. Choose **Original** to compare. Play, undo or redo as needed. Arrow keys move by one frame when a control is not focused. Choose **Save clip → Save and replay**. The source remains available. Reopening the new GLB in Evani Mesh restores the correction keys and timing points.

### Choose the duration

| Apply to | What happens |
| --- | --- |
| Whole clip | The joint receives the same relative correction before and after a single key. The rest of the animation keeps playing. |
| From this frame | The adjustment starts at the key and holds to the end. Optional ease-in affects preceding frames. |
| Frame range | Hold between the first and last frames. Scrub and use the small arrows beside the frame numbers to set either end. The range includes its key. Optional easing happens outside the chosen interval. |
| Nearby frames | A short correction. The original eight-frame fade is the default in this mode. |

Select an orange diamond to adjust its duration. The key number next to **Apply to** takes you back to that key. **Add key** records the current adjustment. **Remove key** removes the active control at this frame. For a looping clip, compare the first and last poses if you use several keys.

### Move or rotate along an axis

Choose **Move** for arrows or **Rotate** for rings. Red X, green Y and blue Z use the model axes. The **XYZ** menu switches to local joint axes or hides the handles. Hold Shift to make smaller adjustments. Focus a letter cap and press an arrow key for a small step. The rotation sliders always show local angles. During playback the handles are hidden.

A wrist or ankle can use both connected bones to reach an axis target. An elbow on a rig with a clavicle can also use two bones. A single link pivots at its parent. Out-of-reach targets stop at the available length. With the wrist or ankle pinned, the target is projected onto the permitted bend. Moving the root translates the body. Rotating a joint turns its children as in the original rig.

### Simple and Advanced timelines

Changing the layout keeps the selected clip, frame, joint, edits and undo history. The browser remembers the layout. **Simple** shows a single ruler with your keys. **Advanced** lists every joint below a shared ruler. Drag the divider to resize. Use the expand button, the row filter and **1×** zoom to see more detail.

- Pale ticks show source samples. Blue shows motion on this joint. Dashes indicate motion inherited from a parent. For example, a waving hand may follow an animated forearm without any rotation on the wrist itself.
- Select a row to pick its joint. Drag an orange diamond to retime that adjustment. The band shows the held span. Keys on other rows stay in place.
- Drag on the blue line to move a moment in the original performance. The mint square is a timing point. Motion stretches on either side up to the nearest timing points or clip ends. Timing points cannot cross.
- Drag the double arrow beside the name or use **Shift motion** to shift the joint’s source channels by a number of frames. Outside the source, the closest pose is held. Motion outside the clip is trimmed. Adjustments stay in display time. Child joints still follow their parents.
- Use the arrow keys to nudge a focused diamond or timing point. Delete removes it. **Reset timing** clears just that row’s timing. Check contact against the props after retiming.

The editor bakes a standard animation into a new GLB revision and keeps optional editing data in the clip’s extras. Other tools can play the baked motion. Re-exporting through another program may strip editing data. Earlier GLBs still open with their baked keys. If another revision is saved while a draft is open, a stale save is rejected. Parts of highly constrained or multi-skeleton rigs may need a DCC application.

## Ask Codex to animate

In the editor choose **Codex**. Start from the rest pose or a source clip. Describe the movement, timing, contacts and desired end pose. Send the prepared request in Codex. The skill inspects the actual skeleton and authors keyed rotations and optional root travel for this character. Preview the returned animation and adjust it by hand. This uses the user's Codex chat and the local tools, with no background agent and no separate motion API.

Example request — “Make a 3.2-second friendly greeting. Lift the right arm, wave twice, nod slightly, and return to rest with planted boots.”

## Fit a scene interaction

**Interact** requires a standing Y-up biped facing +Z with Evani or Mixamo-style bone names. Choose a preset. Select **Preview motion** before saving. Choose **Adjust** for manual keys on the preview. Save the clip to add it to the character and produce a separate scene file.

| Preset | Adjustable parameters | How it works |
| --- | --- | --- |
| Climb stairs | Step count, rise, tread depth, duration, lead foot and gait | Fits the tread to both shoes. Each moving foot lifts before advancing. Auto chooses alternating steps only when both legs can reach. Short legs use a step-together gait. |
| Open a door | Hand, handle height, reach, angle, duration and push or pull | Uses a palm point and rotating hinge. The body turns with the door and alternates support feet. |
| Open a car door | Hand, handle height, reach, angle and duration | Pulls a hinged reference car door outward, using a lower default grip and the same two-bone reach solver. |

Lengths in the panel are percentages of model height. Leave optional fields blank for automatic sizing. Codex tool arguments use fractions instead, so 7.5% is 0.075. The door scene is an adjustable example prop. It does not import an arbitrary building or vehicle or simulate a latch. The solver rejects unreachable targets. Inspect collisions after any manual adjustment.

The character-only GLB includes the motion and lightweight preview metadata. To play a synchronized scene outside Evani Mesh use the size menu and download the **scene GLB** for the clip. The animated prop is real geometry with a hinge track. A staircase is static geometry. The standalone scene contains the selected clip. FBX and smaller GLBs are character exports.

## Analyze and repair

**Analyze** lists welded topology counts, weight problems and per-clip motion statistics. Select a row to pause at its worst sampled frame. **View from underneath** hides the floor and highlights suspect skin assignments. Close inspection to restore the normal view.

- **Stretch** in the motion editor updates while scrubbing or playing. Cool surfaces are stable. Yellow through red indicates increasing edge growth. A severe edge is longer than 2.5 times its original length and grew by more than 0.8% of the character's height.
- **Weights** colors the influence of the selected bone. Red marks fully weighted vertices. For instance, inspect an elbow for unexpected influence on the chest.
- **Correct weights** checks separated soles, hands and torso regions for unintended influence. On a single-piece, 22-joint Evani biped with relaxed arms, the solver measures the gap on each side and smooths across connected triangles. Newly fitted bipeds can also receive wrist and elbow depth corrections before animation. Imported pivots remain intact during weight repair.
- **Smooth elbow bends** needs named, connected upper arm, forearm and hand bones on a single skinned surface. The check compares a set of poses including the deepest bend. It can miss folds between samples or skip ambiguous regions and heavily twisted motions. A zero stretch count alone does not rule out compression.
- **Lift this clip** offsets the biped root when the soles pass below the original floor. Leave it off for deliberate motion below ground level. For models with more than 16 clips, choose the desired clip before clicking **Analyze**.
- Use **Save repaired copy** to keep a revision and scan it again. The tool does not delete topology, close holes, rebuild UVs or guarantee physically perfect contact.

An analysis covers triangle primitives of up to one million faces each. The report samples at most 100 poses per clip, fewer on dense assets, and up to 16 clips by default. In Codex specify one clip name to inspect another. The live overlay supports skinned parts up to 550,000 vertices with four joint influences. Counts are diagnostic clues. Seams, accessories and stylized bends can be intentional.
