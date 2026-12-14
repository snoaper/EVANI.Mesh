# Evani Mesh for Codex

Turn a picture into a textured 3D model on your computer. Inspect it in Codex Browser, make a rig and animations in Blender, or turn the shape into a small interactive HTML file.

Evani Mesh packages the viewer, model processing, rigging, animation and code export tools from [EVANI.Mesh](https://github.com/snoaper/EVANI.Mesh). The plugin includes two Codex skills, 27 local MCP tools, a prebuilt browser client, two interchangeable outfit kits and 211 biped animation templates. You can try the samples, vary their parts and edit their motion without downloading a generation model or installing Evani.App.

![Evani Mesh showing the included Scout model and its mesh controls](plugins/evani-mesh/assets/workspace.png)

## Install in Codex

Use a recent [Codex desktop app or CLI](https://developers.openai.com/plugins/build/plugins) with local marketplace support. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) on PATH. It supplies Python 3.12 and creates an isolated environment from the lock file. You only need Node to develop the viewer.

Run these commands in a terminal with the Codex CLI installed.

```sh
codex plugin marketplace add snoaper/EVANI.Mesh
codex plugin add evani-mesh@evani
codex plugin list --marketplace evani
```

For a versioned copy, download the **Evani-Mesh-Codex** ZIP from [Releases](https://github.com/snoaper/EVANI.Mesh/releases), extract it and open the `evani-mesh-codex` directory. Replace the first command with `codex plugin marketplace add .` and keep that directory for updates. The commands below assume this directory, or the `codex` folder of a full checkout.

Start a new Codex chat and ask **“Open Evani Mesh in Codex Browser.”** The first launch installs the Python libraries. If your desktop app was already open, refresh its plugin list or restart it to pick up the new installation. The app runs on the loopback interface and prints its URL. If the default port is busy it chooses a free one.

Try orbiting **Scout**, selecting **Wave** and choosing **Edit motion**. The plugin ships with a real reconstruction of the [included source image](plugins/evani-mesh/assets/scout.png) and five editable sample clips. Click the file size by the model name for full, Web and Compact versions. Use **Import GLB** for your own self-contained file.

## Create, animate and review

![Mix and Match showing the Everyday kit with five suggested outfits](plugins/evani-mesh/assets/mix.png)

- Use **Standard** for one model or **Mix & Match** for interchangeable parts. Try five tops, five bottoms and five pairs of shoes on the realistic **Everyday** character, or try **Streetwear** for stylized characters. Lock choices, preview motion, add your own parts and export distinct looks as a ZIP. [Build a kit or a crowd](docs/mix-and-match.md).
- **Set up rig** lets you check a new biped before adding its first animation. On a rigged GLB, choose **Edit rig**. Move a joint, mirror the adjustment, test a bend or play an existing clip, and save a separate copy. [Adjust the skeleton](docs/motion.md#adjust-the-rig-before-or-after-animation).

- **Image** accepts a drop, file selection, the **Paste** button or Ctrl+V / ⌘V. **Text** creates a local request for Codex image generation. Send the prepared draft in Codex and the plugin builds a mesh from the returned image.
- **Templates** shows a grid of motions on your own rig. Hover or tap to play, then select **Push to character**. Save your own motions to reuse on another biped. [Browse the library guide](docs/templates.md).
- **Edit motion** lets you drag joints, optionally pin the wrist or ankle, use X/Y/Z arrows and rotation rings, then save an editable copy. A single correction lasts across the clip by default. Choose **Simple** for one timeline or **Advanced** to retime an individual joint. **Codex** prepares a prompt for an AI-authored clip.
- **Interact** fits a stair climb, hinged door or car door opening to a standing biped. Adjust dimensions and preview before saving. Download a synchronized scene GLB if you want the prop as well as the character.
- **Analyze** checks for stretched edges, elbow folds, stray skin weights and floor crossings. **Smooth elbow bends** changes the weight blend around a pinched elbow while keeping the motion keys. Try [Friendly wave](docs/motion.md#fix-an-elbow-during-a-wave) for an upright palm and a steady elbow.

![Preview motion templates on Scout](plugins/evani-mesh/assets/templates.png)

![Manual elbow editing and the advanced joint timeline](plugins/evani-mesh/assets/motion.png)

### Run without Codex

The commands below run from the plugin directory. Use the same directory for the remaining setup commands on this page.

```sh
cd plugins/evani-mesh
uv run --no-project --python 3.12 python -I evani.py open
```

Open the returned URL in a WebGL 2 browser. It is usually [Evani Mesh on port 8933](http://127.0.0.1:8933/app/). No public endpoint, remote account or API key is needed for local 3D work.

## Enable image-to-3D generation

Run `doctor` first to see the detected hardware and sizes. Review the [software and model terms](plugins/evani-mesh/THIRD-PARTY-NOTICES.md) before downloading. The default setup uses [trellis.cpp v0.8.1](https://github.com/pwilkin/trellis.cpp/releases/tag/v0.8.1) and Q8 GGUF files downloaded separately from [Hugging Face](https://huggingface.co/ilintar/trellis2-gguf). Allow about 10 GB for Q8 weights, plus the runtime, Python environment, working space and outputs. No model weights are in the Git repository.

```sh
uv run --no-project --python 3.12 python -I evani.py doctor
uv run --no-project --python 3.12 python -I evani.py setup
uv run --no-project --python 3.12 python -I evani.py verify
uv run --no-project --python 3.12 python -I evani.py smoke --gpu
```

| Hardware | Generation backend | What has been checked |
| --- | --- | --- |
| NVIDIA on Windows or Linux x64 | CUDA, with CUDA 12 and Vulkan alternatives | Real CUDA and Vulkan generations on a Windows RTX 4060 Ti with 8 GB. Linux dependencies resolved. |
| AMD on Windows or Linux x64 | Vulkan by default. ROCm is opt-in. | Routing and the Vulkan pipeline tested. A physical Radeon and ROCm runtime still need verification. |
| Apple silicon, macOS 14+ | Native arm64 Metal build, with CMake and Xcode command line tools | Package resolution, source hashes and build arguments checked. This plugin still needs a physical Mac run. |
| No configured AI engine | WebGL 2 viewer, OBJ and HTML, optional Blender | Sample, imports, conversions and exports tested on Windows. |

See the [hardware guide](docs/hardware.md) for backend overrides, older cards, model sizes, Apple builds and the hardware test procedure. An installed backend is not evidence that the driver can run inference. The smoke command generates a new model from a real PNG and checks the result.

## Use it in Codex

- “Use Evani Mesh to turn this PNG into a GLB at Fast quality and open it.”
- “Import this GLB in Evani Mesh, report the triangle count and save an OBJ with textures.”
- “Rig this standing character and save an animated GLB and FBX.”
- “Open Mix & Match. Make 50 Everyday outfits with seed 42. Export the animated GLBs in a ZIP.”
- “Move the right elbow pivot inward, mirror it on the left and let me compare the wave on the new rig.”
- “Convert this mesh into a standalone HTML model under 100 kB. Use variant seed 18.”
- “Make Scout climb three steps, starting with the right foot. Include the steps in the GLB.”
- “Find dance templates, push one onto Scout at 75% speed, then open it for editing.”
- “Save my edited wave as a template and try it on my other biped.”
- “Inspect my walk cycle for stretched soles. Fix the skinning on a copy and compare the results.”

The [Evani Mesh skill](plugins/evani-mesh/skills/evani-mesh/SKILL.md) describes the tools, output keys and recovery commands. The [Mix & Match skill](plugins/evani-mesh/skills/mix-and-match/SKILL.md) covers grouping, fitting and variation. The [workflow guide](docs/workflows.md) covers the viewer, reproducible jobs, local clips, data locations and CLI examples. See the [motion guide](docs/motion.md) for pose editing and scene exports.

**Blender is optional.** For rigging and FBX use Blender 4.5 LTS on PATH or point `evani.py blender` at its executable. Optionally install RTMPose with `evani.py setup-pose`. Outline fitting, motion templates and editing work without that model. The template grid can also read a compatible local library.

**Already have EVANI.Mesh?** From the plugin directory, run `uv run --no-project --python 3.12 python -I evani.py use-existing "PATH_TO_YOUR_INSTALL"` for a trusted, configured checkout. This enables its original worker, including up to four input views. Choose **Settings** to switch between installed engines. Its dependencies have their own licensing limits.

## Development and licensing

The [contribution guide](CONTRIBUTING.md) covers reproducible builds, tests, and preparing a GitHub release. See [SECURITY.md](SECURITY.md) for local access and reporting. The plugin code is [MIT licensed](LICENSE). Bundled dependencies retain their notices. The optional model and runtime downloads have independent terms, including [Meta’s DINOv3 license](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md).
