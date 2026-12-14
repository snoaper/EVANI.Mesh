# Evani Mesh notices

The plugin source is derived from [EVANI.Mesh at a79bf84](https://github.com/snoaper/EVANI.Mesh/tree/a79bf845675b96cb43ab3bbd608b02a0d59f647a), copyright 2026 Chris Pearson (snoaper). Its [MIT notice](LICENSE) is preserved. The same license applies to the new integration code.

## Included in the plugin

- [Three.js](https://github.com/mrdoob/three.js) 0.187.0 is bundled into the viewer. See [the full MIT license](web/dist/LICENSE-THREE.txt) and [bundle notices](web/dist/evani.js.LEGAL.txt).
- [Inter](https://rsms.me/inter/) is supplied by [Fontsource](https://fontsource.org/fonts/inter) as a Latin variable font. See the [SIL Open Font License 1.1](web/dist/LICENSE-INTER.txt).
- The procedural converter can use CoACD when separately installed. The original [CoACD license and attribution](backend/emesh/codegen/LICENSE-COACD.txt) are retained.
- The packaged biped templates include 202 converted motion tracks by Quaternius from [Universal Animation Library](https://quaternius.com/packs/universalanimationlibrary.html) and [Universal Animation Library 2](https://quaternius.com/packs/universalanimationlibrary2.html). Both source archives include a [CC0 1.0 dedication](https://creativecommons.org/publicdomain/zero/1.0/). The [checked inputs and processing steps](../../docs/templates.md) document conversion to 22-joint tracks. The source meshes are excluded. The remaining five recordings, three interaction presets and fitted Friendly wave use Evani’s own sample and motion solvers.
- Scout is an original example created for the plugin. Its source cutout was made with OpenAI image generation. The sample GLB was generated locally with the GGUF runtime and the portable projection step. Its motion example uses the plugin's own rigging and procedural clips, skin corrections and a Codex-authored greeting. The example files are provided under this repository's MIT terms to the extent rights are held by the contributor. They do not include model parameters or the original installation's private assets.

- Everyday is an original synthetic adult character. Its clothed references were created with OpenAI image generation and reconstructed locally with the GGUF runtime. The kit combines simplified geometry, textures, a custom skeleton and skin weights. Streetwear was modeled programmatically for this plugin. The kits use Evani and retargeted Quaternius motion from the library credited above. The contributor offers the examples under the repository's MIT terms to the extent they hold rights. The editable GLBs and build scripts are included. Recreating Everyday from scratch requires separate aligned source meshes.

## Downloaded separately

The plugin's license does not relicense third-party software or models. Review the upstream terms for the intended use before installation or redistribution. Avoid bundling local data folders into source archives or installers.

| Component | Origin and terms |
| --- | --- |
| Python libraries | uv installs the distributions specified in [pyproject.toml](pyproject.toml) and [uv.lock](uv.lock), including FastAPI, uvicorn, Pillow, NumPy, SciPy, NetworkX, trimesh and ONNX Runtime. Each retains its own terms. |
| Runtime | [trellis.cpp v0.8.1](https://github.com/pwilkin/trellis.cpp/releases/tag/v0.8.1) and its [MIT license](https://github.com/pwilkin/trellis.cpp/blob/v0.8.1/LICENSE). Upstream runtime archives may contain vendor libraries subject to additional terms. The Metal build uses a pinned [ggml fork](https://github.com/pwilkin/ggml). |
| Weights | [GGUF conversions](https://huggingface.co/ilintar/trellis2-gguf) list the license as “other”. Review the underlying components individually. |
| Geometry and texture models | Microsoft [TRELLIS.2-4B](https://huggingface.co/microsoft/TRELLIS.2-4B) and [TRELLIS-image-large](https://huggingface.co/microsoft/TRELLIS-image-large). |
| Image conditioning | [Meta DINOv3 License](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md). This separate agreement contains use and redistribution conditions. |
| Background removal | [BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet), MIT. |
| Rigging | Optional [Blender](https://www.blender.org/about/license/) runs in a separate process. Optional [OpenMMLab RTMPose](https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose) uses the [MMPose project license](https://github.com/open-mmlab/mmpose/blob/main/LICENSE). Review the model and training-data terms for your use. |

## Existing EVANI.Mesh installations

The optional existing-worker adapter runs code installed separately by the operator. [EVANI.Mesh's own notices](https://github.com/snoaper/EVANI.Mesh/blob/a79bf845675b96cb43ab3bbd608b02a0d59f647a/THIRD-PARTY-NOTICES.md) flag non-commercial components in its original NVIDIA setup, including nvdiffrast, nvdiffrec, a bundled revision of cubvh and RMBG-2.0. Review those terms before using that path. These components and the owner's Meshy animation library are omitted from this plugin and its GGUF installer. Local motion clips remain subject to the source license.
