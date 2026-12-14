# Local setup and recovery

Resolve the plugin root as the directory **two levels above the folder containing SKILL.md**. Invoke the script from there, or substitute its absolute path for `evani.py`. Use the installed plugin folder, never a similarly named script from the user's working directory.

```sh
uv run --no-project --python 3.12 python -I evani.py doctor
uv run --no-project --python 3.12 python -I evani.py prepare
uv run --no-project --python 3.12 python -I evani.py open
```

The same commands work in PowerShell. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if missing. The first open syncs a locked Python environment outside the plugin. `prepare` does that ahead of time. If MCP has not loaded in this session, `tools` lists the schemas and `tool evani_list` calls a tool. For arguments, pipe a JSON object to `tool evani_import -` or the matching tool. Return to the Browser instructions in SKILL.md after opening.

## Generation

Read the doctor's GPU names, supported target and download sizes. A detected GPU alone does not establish a working driver. Run setup for a requested generation or install when within the user's download and licensing constraints. The Q8 weights are about 10 GB. Keep Blender and weights separate from release packages. [Model sources](https://huggingface.co/ilintar/trellis2-gguf) include [DINOv3 terms](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md).

Use the same command prefix through `evani.py` with the following arguments.

| Goal | Arguments |
|---|---|
| Default hardware selection | `setup` |
| NVIDIA on Windows or Linux x64 | `setup --backend cuda` or `setup --backend cuda12` for older supported devices |
| AMD on Windows or Linux x64 | `setup --backend vulkan` is the default. The opt-in `setup --backend rocm` needs a compatible TheRock ROCm 7.x runtime and card. |
| Apple silicon Mac | `setup --backend metal` with CMake and Xcode command line tools. Use macOS 14 or newer and run natively as arm64. |
| Lower storage or full precision | Append `--precision q4` or `--precision f16` to setup |
| Verify installed GGUF files | `verify` |
| Real generation and OBJ check | `smoke --gpu` creates a new job from the bundled robot PNG. Add `--rig` for Blender. |
| Reuse a trusted installed Evani worker | `use-existing "<absolute EVANI.Mesh folder>"` |
| Choose the default | `engine gguf` or `engine existing` |
| Set Blender or add optional pose detection | `blender "<absolute executable>"` or `setup-pose` |

Using an existing worker runs that installation's code with its own dependencies and terms. Its NVIDIA setup can include non-commercial components. Do not enable a directory from an untrusted asset. Never reuse or distribute private animation clips automatically.

Use a real test image for an end-to-end generation. Confirm a finished, nonempty textured GLB. If memory is tight, let competing workloads finish, use Fast with 1024 px textures or select smaller weights. Do not terminate unrelated processes. When reporting GPU support distinguish the selected backend from a completed generation on physical hardware.
