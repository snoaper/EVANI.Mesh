# Robot regenerated in browser code

The converter fits a new surface and material field to an opaque GLB in its rest pose. The browser evaluates the fit, creates vertices at zero crossings, joins them into a surface and draws it with WebGL 2. Conversion and playback are deterministic programs. The emitted HTML has no runtime network dependencies.

The three source images are read during fitting. The material field represents local base colour, glow, roughness and metallic appearance. Its regions are defined in 3D space. The file carries quantized fitted coefficients and browser code. It includes no source vertices, triangle indices, UVs, image bytes, skeleton or clips.

The source is 14,531,396 bytes (14.53 MB). The main program is **98,566 bytes (98.57 kB)**, about **147× smaller**. Its compressed fit is 42,488 bytes of shape coefficients and 25,442 bytes of material coefficients before printable encoding. The **18,631-byte** tiny program uses **3,984 bytes of compressed fit coefficients** before printable encoding. The remaining bytes in each file cover printable encoding, the fit settings and the viewer.

## Size versus fidelity

| Target | Actual HTML | Silhouette IoU | Mean ΔE₀₀ | Max ΔE₀₀ | Pixels with ΔE₀₀ < 2 |
|---|---:|---:|---:|---:|---:|
| Tiny | 18.63 kB | 93.62% | 15.99 | 85.75 | 4.43% |
| 50 kB | 47.98 kB | 96.80% | 7.11 | 69.01 | 29.84% |
| 100 kB | **98.57 kB** | **98.46%** | **4.95** | **85.75** | **41.00%** |
| 250 kB | 235.31 kB | 99.04% | 3.56 | 71.12 | 52.76% |
| 500 kB | 493.80 kB | 99.39% | 2.78 | 85.00 | 60.40% |
| 1 MB | 1,010.23 kB | 99.32% | 2.10 | 85.00 | 79.06% |
| First close visual match at a glance | **1,563.69 kB** | **99.47%** | **1.65** | **71.72** | **83.98%** |
| 2 MB | 1,968.28 kB | 99.52% | 1.49 | 85.00 | 85.96% |

```mermaid
xychart-beta
    title "Share of model pixels below a colour difference of 2"
    x-axis "HTML size in kB, measured tiers" ["18.6", "48.0", "98.6", "235.3", "493.8", "1010.2", "1563.7", "1968.3"]
    y-axis "Share (%)" 0 --> 100
    line [4.43, 29.84, 41.00, 52.76, 60.40, 79.06, 83.98, 85.96]
```

All rows use the final fitter. The 500 kB build spends more of its budget on the shape grid. The 1 MB build spends more on material detail, which improves colour and slightly reduces silhouette overlap in the chosen fit.

Two candidates under 100 kB were tested. The 94.70 kB fit scored 98.06% IoU, mean ΔE₀₀ 5.32 and 39.96% below 2. The 98.57 kB fit leaves more grid cells for the face and fine geometry, and scored higher on overlap and colour.

The 98.57 kB fit preserves the outline and large colour areas. The face, narrow panel edges, small markings and reflections are visibly softer. Just 0.12% of the foreground union matched all three RGB channels exactly. An identical image would require preserving substantially more appearance and surface detail.

**At a glance, 1.56 MB was the smallest tested fit that looked essentially the same** in the eight-view contact sheet. On close inspection at full capture size, the face rim, panel sheen and small markings still differ, even at 1.97 MB. No fit was pixel-identical. [1.56 MB contact sheet](../../.evani/shots/pure-code/robot/1-56mb-all-views.png) · [1.97 MB front comparison](../../.evani/shots/pure-code/robot/2mb-front.png)

### Views at 98.57 kB

| View | Silhouette IoU | Mean ΔE₀₀ | Max ΔE₀₀ | Pixels with ΔE₀₀ < 2 |
|---|---:|---:|---:|---:|
| Front | 98.23% | 5.97 | 75.38 | 31.33% |
| Front quarter | 98.72% | 5.62 | 69.79 | 35.44% |
| Side | 98.34% | 4.58 | 69.01 | 45.51% |
| Rear quarter | 98.50% | 3.77 | 62.67 | 51.41% |
| Back | 98.11% | 3.68 | 85.75 | 54.09% |
| Other side | 98.56% | 5.15 | 66.32 | 39.55% |
| High quarter | 98.79% | 5.76 | 63.55 | 31.46% |
| Low quarter | 98.50% | 5.30 | 64.67 | 37.63% |

Each comparison shows original, pure code and difference. Pink marks original-only pixels and blue marks fit-only pixels. Brighter orange means a larger colour difference on the overlap. [All eight views](../../.evani/shots/pure-code/robot/all-views.png)

## Run it

Open [robot.html](robot.html) in a recent WebGL 2 browser. Drag or use the arrow keys to rotate. Scroll to zoom. [robot-tiny.html](robot-tiny.html) is the fit with the smaller parameter budget. Both work as local files with the network offline.

From the project directory, use Python 3.11 or newer with NumPy, SciPy and Pillow. The existing project virtual environment was used here.

```powershell
$source = '.evani/tabs/emesh/models/20261204-123102-4df4ef/model.glb'
$low = "$env:APPDATA/Evani.App/tools/run-low.mjs"
$env:TEMP = 'C:\VibeArea\EVANI.Mesh\.evani\tmp\codex\tmp'
$env:TMP = $env:TEMP
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
node $low .\.venv\Scripts\python.exe experiments/pure-code/convert.py $source experiments/pure-code/robot.html --resolution 143 --palette 104 --precision 11 --seal .22
node $low .\.venv\Scripts\python.exe experiments/pure-code/convert.py $source experiments/pure-code/robot-tiny.html --resolution 46 --material-step 3 --palette 28 --precision 15 --seal .25
```

Convert another supported model by replacing the input and output paths. `--resolution` controls the shape grid. `--precision` controls distance quantization. `--palette` limits the fitted material colours, with `0` selecting direct region coefficients. `--material-step` groups adjacent regions to reduce size. `--seal` controls how much the fitting pass closes thin shells.

The converter supports ordinary opaque GLB triangle meshes with scene transforms and embedded PNG, JPEG or WebP textures. Input with sparse accessors, compressed geometry, translucent surfaces or custom material shaders is outside this experiment. Very thin parts can disappear at coarse resolutions. Conversion uses the rest geometry and ignores the animation clips.

The rigged source has Idle, Jump, Walk and Wave. To reproduce Idle and Walk, a follow-up would fit the reconstructed surface to the bind-pose joints, fit compact joint tracks and measure the deforming surface at several points in each clip. For a closer still image at the same budget, the next fit could spend more coefficients around high-contrast markings such as the eyes and use coarser fits on even-coloured panels.

## Comparison method

The test loaded the original GLB with Three.js and rendered the fitted program directly as a local HTML file in muted, offline headless Chrome. Both used the same camera, neutral studio shader and 416 × 416 image size with antialiasing disabled for measurement. The test shader uses the original base colour, emissive, roughness and metallic maps as the reference. These numbers characterize this shared lighting setup.

Silhouette IoU is the number of pixels where both models appear divided by the number where either appears. Mean, maximum and the share below 2 use CIEDE2000 colour difference across that same foreground union. If only one model appears at a pixel, its colour is compared with the backdrop. This gives outline errors a measurable cost without counting the large matching background. The visual assessment uses the eight aligned views at the same display scale. [Sharma, Wu and Dalal, CIEDE2000 reference](https://www.hajim.rochester.edu/ece/sites/gsharma/ciede2000/)

## Reproduce the comparison

The existing Node dependencies provide Three.js and Playwright. Set `CHROME` to a different Chrome executable if needed. The comparison intercepts its local test URLs inside Playwright and needs no server.

```powershell
$env:PURE_CODE_SMOKE = '1'
node $low node experiments/pure-code/measure.mjs $source .evani/tmp/pure-code/recheck experiments/pure-code/robot.html experiments/pure-code/robot-tiny.html
node $low .\.venv\Scripts\python.exe experiments/pure-code/score.py .evani/tmp/pure-code/recheck --pictures .evani/shots/pure-code/robot --selected robot
```

Pass additional HTML files to `measure.mjs` to score them alongside the committed fits. Omit `PURE_CODE_SMOKE` to skip the three viewport checks for intermediate fits.

The benchmark fits also used the default seed and a material step of 1. These are the remaining settings for each point.

| Actual HTML | Resolution | Precision | Palette | Seal |
|---|---:|---:|---:|---:|
| 47.98 kB | 90 | 23 | 72 | 0.25 |
| 235.31 kB | 206 | 31 | 160 | 0.22 |
| 493.80 kB | 291 | 31 | 224 | 0.22 |
| 1,010.23 kB | 261 | 31 | 0 | 0.22 |
| 1,563.69 kB | 324 | 31 | 0 | 0.22 |
| 1,968.28 kB | 364 | 31 | 0 | 0.22 |

Both committed programs regenerated to identical SHA-256 hashes. The local-file viewer passed keyboard and layout checks at 700, 1280 and 2560 pixels with networking disabled. The scoring implementation matched all 34 published CIEDE2000 reference pairs within 0.0001. The repository has no `test:quick` script. Direct conversion, offline browser rendering and the eight-view comparisons served as the relevant checks. [Published colour-difference test data](https://hajim.rochester.edu/ece/sites/gsharma/ciede2000/dataNprograms/ciede2000testdata.txt)

A separate two-node fixture with a translated part and vertex colours converted to 15.34 kB and reached 96.71% silhouette IoU across the same views. This checks the scene transform and colour paths on a model independent of the robot.

## Prior art

Signed-distance primitive code is compact for regular geometry. An implicit field can fit irregular parts at a range of resolutions and lets the browser create fresh geometry. This experiment fits a grid of signed distance coefficients, sparsifies it around sign changes and extracts a surface with averaged edge crossings. [Inigo Quilez, Distance Functions](https://iquilezles.org/articles/distfunctions/) · [Kazhdan, Bolitho and Hoppe, Poisson Surface Reconstruction](https://www.cs.jhu.edu/~misha/MyPapers/SGP06.pdf)

The previous exact-copy experiment produced a 20.3 MB WASM with the source asset data inside it. Draco is shipped under Apache 2.0 and likewise encodes existing mesh connectivity and attributes for playback. The Evani library search returned no comparable Code Pack. [Previous pipeline results](../meshy-wasm-pipeline/RESULTS.md) · [Google Draco repository](https://github.com/google/draco)
