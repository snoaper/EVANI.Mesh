# Hardware and verification

Run the commands here from `plugins/evani-mesh`. With Python 3.12 already available, `python evani.py` is shorthand for `uv run --no-project --python 3.12 python -I evani.py`. The workspace uses uv for its locked environment.

## Choose a backend

| Target | Command | Notes |
| --- | --- | --- |
| NVIDIA CUDA | `python evani.py setup --backend cuda` | Windows and Linux x64. A compatible NVIDIA driver is required. |
| Older NVIDIA | `python evani.py setup --backend cuda12` | The upstream CUDA 12.9 build targets older cards including Pascal and Volta. Vulkan is another option. |
| AMD Vulkan | `python evani.py setup --backend vulkan` | Use a working Vulkan driver. Also works on supported NVIDIA cards. |
| AMD ROCm | `python evani.py setup --backend rocm` | Experimental. Requires the matching TheRock ROCm 7.x libraries on PATH or LD_LIBRARY_PATH. Prefer Vulkan when the vendor runtime is unavailable. |
| Apple silicon | `python evani.py setup --backend metal` | Native arm64 on macOS 14+. Install CMake and Apple command line developer tools first. |

Auto selection prefers CUDA when it detects NVIDIA on x64, otherwise Vulkan. Apple silicon selects Metal. For a dual-GPU computer explicitly select a backend. The optional environment variable `EVANI_MESH_GPU` passes the device index to trellis.cpp. Its generic GPU path chooses the largest device for index zero. Stop and reopen the service after changing environment variables.

### Apple silicon

Use an arm64 terminal and uv. Check `uname -m`, `xcode-select -p`, `clang++ --version` and `cmake --version`. If needed, install the Command Line Tools for Xcode and [CMake](https://cmake.org/download/). The installer verifies the [trellis.cpp source](https://github.com/pwilkin/trellis.cpp/tree/c0bed38c1578f7e36e3e50c8ff1e38fa0d47583f) and corresponding [ggml submodule](https://github.com/pwilkin/ggml/tree/f8697b33795db2ee6a2569b40853ca6aaa69f9b9) before building the CLI with embedded Metal kernels. PNG output avoids the optional WebP build. The Metal command uses F16 attention for M1 compatibility.

The [upstream Metal report](https://github.com/pwilkin/trellis.cpp#performance) describes testing on an Apple M5. This project's own Mac build and GPU run must be verified separately. The optional GitHub workflow builds the Metal CLI without downloading weights.

### Memory and quality

All backends request actual GPU computation with `--require-gpu`. Some runtime stages, the portable projection step and other mesh tools use the CPU. Working memory varies with the subject, hardware, driver and resolution. A GPU name alone cannot predict completion.

| Weight set | Download in decimal GB | Selection |
| --- | ---: | --- |
| Q4 | 6.55 | `setup --precision q4` |
| Q8 | 10.00 | `setup --precision q8` |
| Full precision file set | 16.47 | `setup --precision f16` |

The Windows CUDA runtime archive is about 715 MB. Vulkan is about 14 MB. Files are pinned by revision, size and SHA-256 in [downloads.json](../plugins/evani-mesh/backend/emesh/downloads.json). Interrupted transfers resume where the server permits. The installer does not silently replace existing files whose digests differ. Move a mismatched file aside, then repeat setup. Switching weight sets uses separate folders. Runtime-only setup checks the CLI without changing the configured model.

Start at Fast (512, 8 steps, 1024 px texture). Standard uses a 1024 cascade and 12 steps. High requests a 1536 cascade and 12 steps. Texture resolution is independent. A detailed object can require more memory than a simple one at the same settings. Let competing work finish before retrying an out-of-memory job. Try a smaller atlas or Q4 when appropriate.

## Reproducible checks

```sh
python evani.py doctor
python evani.py setup --backend vulkan --runtime-only
python evani.py setup --backend vulkan
python evani.py verify
python evani.py smoke --gpu
```

Substitute the appropriate backend. `smoke` without `--gpu` imports the sample. With `--gpu`, it **generates a new mesh** at seed 42, checks the embedded base and metallic-roughness textures and tests the OBJ ZIP. Add `--rig` to validate the Blender rig, four clips and static and animated FBX. Tests create clearly named history entries. A successful result prints JSON with the measured output hash and counts. Keep your machine's directory paths out of public issue reports.

### Observations from the Windows test machine

The same original robot image was processed on an RTX 4060 Ti with 8 GB. The independent engine runs below were timed before the separate CPU projection pass. Times vary with machine load and include initial weight verification. Each GLB was checked with the Khronos validator.

| Runtime | Grid | Triangles | Time | Validator errors / warnings |
| --- | ---: | ---: | ---: | --- |
| Q8 CUDA Fast | 512 | 148,622 | 147 s | 0 / 0 |
| Q8 Vulkan Fast | 512 | 142,294 | 292 s | 0 / 0 |
| Q8 CUDA Standard | 1024 | 280,932 | 453 s | 0 / 0 |

The original EVANI.Mesh CUDA worker also completed offline with 140,930 triangles and a successful projection. Its GLB validated cleanly. The portable projection took about 10 s for Fast and 18 s for Standard in separate trials. The AMD hardware and Mac tests are outstanding. Please include the runtime version, OS, chip, memory, driver, command and sanitized result if contributing hardware results.

An independent preflight checked the SHA-256 values for both Metal source archives and the Linux and Windows Vulkan and ROCm packages. The locked Python packages resolved for Windows x64, Linux x64 and macOS 14 arm64. These are package checks. Only the Windows machine above ran the generator.
