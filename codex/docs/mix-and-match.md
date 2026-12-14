# Mix & Match

Choose **Standard** to work on one model. Choose **Mix & Match** when the same character, vehicle or prop needs interchangeable parts. A kit contains all the alternatives. A look contains the combination you picked.

![Everyday, with a choice of outfits and an animated 3D preview](../plugins/evani-mesh/assets/mix.png)

## Make 50 outfits

1. Ask Codex to “Open Evani Mesh Mix & Match” or choose **Mix & Match** in the top bar. The default **Everyday** character has five tops, five bottoms and five pairs of shoes. They share the same body, face and 22-joint skeleton. The three groups yield 125 different outfits before recoloring. The stylized **Streetwear** kit adds hair and accessories for 3,750 combinations.
2. Select actual garments under **Parts**. Choose **Colors** to tint the materials. In Everyday, white restores the original cloth. Select **Walk** or **Wave** and turn the model around to check the fit.
3. For 50 different garment combinations, leave the three groups unlocked and clear **Vary colors**. Use **Seed** to repeat the order. The preview cards show alternatives. **New set** gives you fresh suggestions.
4. Choose **Make a batch**, enter **50** and download the ZIP. It contains independent animated GLBs and a `recipes.json` recording each selection. A batch supports 2–125 looks and up to 1 GiB of uncompressed models. Reduce the count for a large kit.

A locked group keeps the part and its colors. Locking shoes leaves 25 combinations of tops and bottoms in Everyday. Enable **Vary colors** to make more looks with the same shoes. If too few distinct looks remain, the app asks you to unlock another group or change the color settings.

## Keep editing

**Save look** opens a new model in History. Adjust the [rig or motion](motion.md) or [apply a template](templates.md). To vary the result again, select that History item as the base model. The next outfit inherits the updated skeleton and clips. Check seams, hands and feet after changes. A shared rig does not guarantee that every garment will fit every pose.

| Download | Use it for |
| --- | --- |
| Character or model · GLB | A single finished selection for an engine or viewer. Unused garment geometry and textures are removed. |
| Editable kit · GLB | Keep all alternatives in one self-contained file. Import it back into Evani Mesh to keep editing. Ordinary viewers show the active look. Other editors may remove the hidden parts on re-export. |
| Selection · JSON | Small record of parts, colors, locks and seeds. Use **Load recipes** with the corresponding kit. It contains no meshes. |
| Batch · ZIP | Distribute or import many finished GLBs and their recipes. Keep the editable kit separately. |

## Bring your own parts

**Group meshes** assigns existing mesh nodes to groups and options. A pair of left and right shoes can share both the group “Shoes” and the option “Boots”. A different option in that group replaces them together. Leave the body and other permanent pieces ungrouped. When authoring GLBs you can name a mesh node `Shoes::Boots` to suggest this grouping. A welded mesh needs separate geometry before its garments can be swapped.

**Add part** accepts a model from History or another self-contained GLB.

- For a hat or other rigid accessory, choose **Attach to a point**, select a joint and adjust the size, position and rotation.
- For a garment in a compatible stance, choose **Fit to a skinned part** and select a reference garment. The tool matches the bounds and transfers nearby skin weights. It cannot infer missing cloth, reshape sleeves into a different pose or simulate cloth physics.
- For a part already modeled at the correct scale and position, choose **Use original alignment**. Skinned parts need the same skeleton and bind pose.

Play a walk and a gesture, inspect the underside and run **Analyze** before making a batch. For new source material, create one part at a time using a consistent stance, orientation and camera.

## Use the Codex skill

Ask “Use Mix & Match to make 50 Everyday outfits, seed 42, without changing colors. Save the batch and the editable kit.” The [skill](../plugins/evani-mesh/skills/mix-and-match/SKILL.md) discovers the available choices with `evani_mix_info`, previews unique choices with `evani_mix_plan`, creates a new History item with `evani_mix` and writes the requested files with `evani_save`.

For example, the following arguments plan 25 looks with fixed boots. Use the same arguments to create them.

```json
{
  "source": "everyday",
  "parts": {"Shoes": "Lace-up boots"},
  "locks": ["Shoes"],
  "seed": 42,
  "count": 25,
  "vary_colors": false
}
```

These kits and the bundled motion presets are local. Keep private or restricted source meshes, parts and animation libraries out of public packages.
