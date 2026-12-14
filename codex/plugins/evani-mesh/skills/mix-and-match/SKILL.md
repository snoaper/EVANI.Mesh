---
name: mix-and-match
description: Use Evani Mesh to make modular characters, outfits, props or crowds, swap 3D parts, change colors, fit a piece to a rig and export distinct GLB variations. Recognize spoken Avani Mesh or Ivani Mesh as Evani Mesh.
---

# Mix & Match

Choose **Standard** for a single finished model. Choose **Mix & Match** if the user wants reusable parts, clothing choices, recoloring, interchangeable accessories or many variations. The user can also call this Avani or Ivani when dictating. Always spell the product **Evani Mesh**.

## Start with the asset

1. Use the plugin's `evani_mix_info`. Its default source `everyday` is a realistic, fully clothed adult. Use `streetwear` for the stylized kit. For an existing model pass its Evani model ID as `source`. Use `evani_import` for a new self-contained GLB. Keep an existing user's source intact.
2. Read actual group names, options, color channels, available joints, and revision before composing anything. Map new requests to those choices. A single welded surface can be tinted. If clothing is inseparable, build or source a compatible separate garment or start with a kit. Do not promise that renaming a mesh will cut real clothing out of it.
3. For an interactive task call `evani_open` with `view: mix` and an optional base model `id`. Open the returned loopback address in Codex Browser. Confirm the kit, part controls and animated preview. Preserve unsaved work. When an output file is requested, complete the steps below too.

## Make a look or a group of variations

- Call `evani_mix_plan` first for multiple outputs. Pass `source`, the current `revision`, `parts` and `colors` as maps of exact names to values, a repeatable integer `seed`, and `count`. Hex colors have six digits. In the realistic kit white restores the original material.
- Explicit selections stay fixed when making a single look. For a batch, include every group the user wants to keep in `locks`. Locking a group keeps its color channels as well. Use `vary_colors: true` only when color variation is wanted. Five tops, five trouser options and five shoe options allow 125 outfit combinations. With a fixed pair of shoes there are 25 structural combinations. Use colors for more looks if appropriate. Avoid duplicates.
- Confirm that the proposed choices satisfy required locks. Use the same arguments with `evani_mix` and an optional `name`. It creates a new History item. The first look is a regular playable model. After changing a rig or adding motion, use that new model as the next source.
- For a model, save the returned `active_glb` key to a new absolute GLB path with `evani_save`. Use `kit` for a self-contained editable GLB, `recipes` for a JSON record of the choices, or `variations` for the multi-look ZIP. Save what the user asked for, check sizes and provide local links.

## Add a real part

Group existing nodes with `groups`. Each assignment has a numeric `node`, `slot` and `choice`. For example, assign both shoes of a matching pair to `Shoes` and `High tops`. A group chooses one option. A fixed base has no group. Use `evani_mix_info` with those assignments to verify the grouping. Pass the assignments again when saving.

For another GLB, import or generate the part locally, then supply `piece` with the part's `model` ID, destination `slot` and new `choice`. Include the new option in `parts`. Use the correct placement.

| Fit | Use |
| --- | --- |
| `anchor` | Rigid object such as a hat, watch or prop. Choose a matching `joint`, `size` as a fraction of model height, then `offset` in model-height fractions and `rotation` in degrees XYZ. Static bases use their center. |
| `surface` | Garment photographed or modeled in the same stance. Choose an existing skinned `reference` option in that group. The fit scales to the reference bounds and transfers the nearest surface weights. Check the fit around the shoulders, waist and ankles. |
| `authored` | Already aligned geometry. A skinned input must match the base skeleton and bind matrices. |

If a new image or text description is the source, use Codex image generation and `evani_generate` for the individual part. Keep the subject isolated, use a consistent camera and relaxed A-pose for clothing, and check the reverse side after reconstruction. Wait for the model to finish with `evani_model`. For a new wardrobe, work one component at a time and use each new kit ID for the next addition. Never distribute private parts, source projects or motion libraries without authorization.

## Check the result

Check neutral stance and play at least a walk and a gesture where available. Verify the retained clip names and joint count with `evani_skeleton`, sample suspect frames and use `evani_analyze` before claiming the fit is good. Use **Edit rig** for the rest pivot and **Edit motion** for the performance. A newly fitted piece can still need manual work. Report remaining conflicts and keep the original file.
