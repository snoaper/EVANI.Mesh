# Animation templates

Select a rigged biped and choose **Templates** beside **Edit motion**. The editor has the same button beside the clip selector. The preview grid renders your character locally. It works with a compatible imported GLB, including a character with a skeleton and no existing animation.

In Codex, ask “Open Scout's animation templates.” The equivalent local command from the plugin directory is `uv run --no-project --python 3.12 python -I evani.py open --id scout --view templates`. Use `--view motion --clip Wave` to open a particular clip.

1. Search for a movement or filter by category and collection. Star a card to keep it in Favorites on this browser.
2. Hover, tap or focus the preview to play the motion. One card plays at a time. The rest are still previews.
3. **Mirror** swaps sides. **In place** removes horizontal travel while retaining height changes. **Speed** adjusts duration. The stairs and doors keep their fitted travel and props.
4. Choose **Push to character**. The new clip plays automatically. If that name already exists, the app picks a new one. The original model and its other clips remain available.
5. Choose **Edit motion** to fine-tune joints and timing. Save open edits before pushing another template. Download the latest version from the file size by the model name. For an interaction, choose its scene GLB to include the prop.

## Collections

| Collection | Contents |
| --- | --- |
| Evani | Five sample motions, a fitted Friendly wave and three interactions for stair climbing, opening a room door and opening a car door |
| Quaternius | 202 motions derived from the [Universal Animation Library](https://quaternius.com/packs/universalanimationlibrary.html) and [Universal Animation Library 2](https://quaternius.com/packs/universalanimationlibrary2.html). Both source packs carry the [CC0 dedication](https://creativecommons.org/publicdomain/zero/1.0/). |
| Local library | Compatible biped clips already on this computer in an EVANI.Mesh-format collection |
| My templates | Clips you have saved for reuse on this computer |

To save your own template, play a saved clip, open **Templates** and choose **Save current clip**. Give it a name. Select another rig and filter by **My templates**. The app stores motion, joint rest positions and a label in the local data folder. Meshes, textures, scene props and working editor keys remain with the source model. The saved template is a snapshot of the motion.

To use a separate local collection, set it up with the command below in the plugin directory. Use a folder with a supported manifest and clips you have permission to use. If you have enabled a trusted EVANI.Mesh checkout, its existing biped library is discovered automatically when no other library is configured.

```sh
uv run --no-project --python 3.12 python -I evani.py library "PATH_TO_COLLECTION"
```

The grid reads existing files. It does not sign in to a library provider, request new clips, buy credits, load remote thumbnails or send the character to a server. Keep local collections out of source control. Source terms still apply to clips saved as templates or incorporated into exports.

## Rigs and fitting

Use one upright Y-up skeleton with the character facing +Z. Matching recognizes common Evani, Mixamo, Meshy and Unreal-style names. The solver needs hips, head, upper and lower arms, hands, upper and lower legs, and feet. Spine segments, clavicles, neck and toes are included when recognized. The interaction presets require an Evani or Mixamo-style biped with straight parent-child chains. Quadrupeds use their own gaits.

The template stores up to 22 major joint rotations as changes from the source bind pose, and a hip path. Fitting aligns limb directions, scales travel by leg length and preserves the receiving character’s proportions. Foot clearance uses sample points from skinned soles on compatible meshes. Finger articulation, facial expression and arbitrary props are outside this mapping. Check the hands, floor and joint stretching after fitting, especially across different proportions. The three dedicated interactions fit their reference geometry. Other library clips play without props.

## Rebuild the public pack

The public release includes the processed tracks, a catalog and the [conversion script](../tools/build_templates.py). No source mesh or account collection is needed at runtime. The script accepts the two in-place Unreal-Godot GLBs. It verifies the SHA-256 values before processing. The [source mirror at the checked revision](https://github.com/tilakpatell/tilakverse-assets/tree/85064399bbdacc0e8cc50807179490314bc4ff1c/quaternius) holds the two files and the original CC0 notices.

| Input | SHA-256 |
| --- | --- |
| `universal-animation-library/Unreal-Godot/UAL1.glb` | `d1cb4537efa4c06a953ca951e5935062f88c2580ac68e45045592d587bddb43d` |
| `universal-animation-library-2/Unreal-Godot/UAL2.glb` | `ad3ae049c7d3d4846133b59dba6218fdabebe05d3aec646caef6665f6c540684` |

Run from the root of the repository.

```sh
uv run --project plugins/evani-mesh --frozen python -I tools/build_templates.py UAL1.glb UAL2.glb
uv run --project plugins/evani-mesh --frozen python -m pytest -q tests/test_templates.py
```
