# Work with Evani Mesh

## Viewer and history

Open the workspace through the skill or run `evani.py open`. It starts the local server only when needed. The web page title is **Evani Mesh**. Opening a returned link with a model ID selects that job. The initial Scout sample is marked **Sample** and can be inspected without downloading a generator.

Drag to orbit, scroll to zoom, and right-drag to pan. **F** frames the mesh. The lower toolbar toggles the turntable, floor grid and expanded view. **Esc** returns to the workspace. The 3D viewer requires WebGL 2. The remaining tools still work when hardware rendering is unavailable.

Switch to **History** to revisit a model or check progress. One generation at a time uses the GPU. A separate queue handles conversions, rigging and exports. A cancelled job keeps its existing successful files. Stopping the service leaves completed models on disk. A task interrupted by an unexpected shutdown is marked failed on the next launch.

## Images and existing models

Choose an image, drop it on the page, click Paste or use Ctrl+V / ⌘V. When clipboard permission is unavailable, the keyboard shortcut still accepts an image paste event. Use one well-lit subject with room around it. Transparent edges or a simple background work best. PNG, JPEG and WebP files may be up to 25 MiB and 32 megapixels per view. The optional original EVANI.Mesh worker can combine one main image with three other angles of the same subject. The GGUF engine takes one picture.

In **Text**, describe your model, choose the quality and select **Create with Codex**. Ask Codex to use the pending Evani Mesh request in this chat, copy the request into a chat, or use **Open Codex draft**. The [official desktop link](https://learn.chatgpt.com/docs/app/commands) pre-fills a new composer. You send it. Some browsers restrict desktop links, so the copy button remains available. The tool reads the matching local request, uses available Codex image generation and passes its result to the local GPU job. Keep the same data folder in both sessions. No API key is stored by Evani Mesh. [Codex plan usage](https://learn.chatgpt.com/docs/pricing) applies to images and AI-authored moves. Local mesh processing is separate.

The default projection fits the model's outline and colours to the source before applying detail to visible surfaces. A poor match leaves the bake unchanged. Fine graphics may drift around silhouettes or occlusions. Disable **Project details from the source image** in Settings if the bake is preferable.

**Import GLB** accepts self-contained glTF 2.0 binaries up to 128 MiB with at most five million triangles. Export uncompressed geometry with embedded PNG or JPEG textures for the best interoperability. External resources, Draco, meshopt and KTX2 are unsupported. An import copies the model into a new job. It never writes to the original.

## Outputs

| File key | Description |
| --- | --- |
| `glb` | Original imported or generated model |
| `obj` | ZIP with geometry, materials and available textures |
| `fbx` | FBX through Blender |
| `rigged`, `rigfbx` | Animated GLB and FBX |
| `edited`, `editfbx` | Latest animated revision and its FBX |
| `web`, `mobile` | Smaller GLBs with up to 1024 px or 512 px textures |
| `scene_N` | One synchronized interaction scene, selected by clip name in `result.scenes` |
| `rigjoints` | Joint overlay where available |
| `riglib`, `riglibfbx` | Animated model with selected local library clips |
| `code_low`, `code_standard`, `code_high` | Self-contained HTML conversion |
| `ply`, `base` | GGUF runtime's PLY and pre-projection texture, where present |

Open **Export** and choose a format. A file marked **Create** is built first. Select the completed file to download it. In Codex, call `evani_save` with a key from the model's file list and a new absolute destination. This action never overwrites an existing file. For the latest character use the value of `active_glb`.

The size beside the model name is the current GLB's byte count in binary units. Choose it to see versions. In the editor, ≈ includes the projected cost of unsaved keys. The Web copy keeps geometry, compresses textures and packs compatible UVs. Compact tries to reduce the triangle count to 35% with Blender, checks the rig and animation names, and otherwise retains the mesh. It can soften texture detail. The model's original is always available. Smaller variants must be rebuilt after a new revision.

**Rig & animate** fits a standing biped or four-legged animal with separate feet. The skeleton is estimated and may need editing. Review the joint overlay and play each clip. Bipeds include Idle, Walk, Wave and Jump. Quadrupeds use their own generated gaits. Skinned models imported with animations already support playback. For an original unrigged source use the rig command. Look for intersections on stylized characters and unusually long limbs.

**Convert to code** creates a compact approximation, including a viewer and seed control. It does not preserve every feature of the original mesh. Open the saved file in a WebGL 2 browser. The low, standard and high budgets are 100,000, 250,000 and 500,000 bytes. Use seed zero for the base fit. Nonzero seeds can produce mild variations.

## CLI and local paths

Run from the plugin root with Python 3.12, or use `uv run --no-project --python 3.12 python -I evani.py` in place of `python evani.py`.

```sh
python evani.py status
python evani.py open --id scout
python evani.py tools
python evani.py tool evani_list
python evani.py tool evani_model '{"id":"scout"}'
python evani.py tool evani_export '{"id":"scout","format":"obj"}'
python evani.py tool evani_model '{"id":"scout","wait":20}'
python evani.py stop
```

The example JSON quoting works in Bash and PowerShell 7.3+. You can also pipe a JSON object to `python evani.py tool evani_model -`. Use `evani_model` repeatedly until the task settles. A returned job ID alone does not mean that export has finished.

| System | Default data location |
| --- | --- |
| Windows | `%LOCALAPPDATA%\Evani Mesh` |
| macOS | `~/Library/Application Support/Evani Mesh` |
| Linux | `$XDG_DATA_HOME/evani-mesh` or `~/.local/share/evani-mesh` |

`EVANI_MESH_HOME` selects a different private data directory. `EVANI_MESH_PORT` selects a preferred port. Set these before launching both Codex and any independent CLI. The `jobs` folder contains inputs, output files and metadata. The other folders hold runtime files, models, the Python environment, downloads and logs. Back up your jobs before changing installation locations. Removing the plugin does not erase the data.

### Existing installations and local motion

`python evani.py use-existing "PATH"` links a trusted, fully installed EVANI.Mesh checkout. It runs that checkout's worker and projection scripts in its own virtual environment. The plugin writes its own jobs, leaves the original job history alone, and can reuse Blender and RTMPose. Choose `python evani.py engine gguf` or `python evani.py engine existing` to change the default. The page's Settings selector applies to the current session.

To configure Blender, use `python evani.py blender "PATH_TO_BLENDER_EXECUTABLE"` or set `EVANI_MESH_BLENDER`. For an optional compatible animation collection use `python evani.py library "FOLDER"`. This expects an EVANI.Mesh-format `manifest.json` and local GLB clips you have rights to use. A configured EVANI.Mesh checkout supplies its existing biped collection automatically. No remote clips or preview images are fetched. See [animation templates](templates.md) for bundled and user-saved motions. Four-legged models currently use built-in gaits only.
