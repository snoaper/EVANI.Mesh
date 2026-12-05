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
| 250 kB, early fit | 253.02 kB | 97.50% | 8.18 | 97.80 | 30.83% |
| 500 kB, early fit | 526.36 kB | 99.14% | 3.88 | 85.00 | 46.59% |
| 1 MB, early fit | 1,001.21 kB | 98.58% | 4.82 | 85.75 | 53.55% |
| 2 MB, early fit | 2,034.55 kB | 99.47% | 2.32 | 85.00 | 72.21% |

```mermaid
xychart-beta
    title "Share of model pixels below a colour difference of 2"
    x-axis "HTML size in kB, measured tiers" ["18.6", "48.0", "98.6", "253.0", "526.4", "1001.2", "2034.6"]
    y-axis "Share (%)" 0 --> 100
    line [4.43, 29.84, 41.00, 30.83, 46.59, 53.55, 72.21]
```

The three smaller points use the final shell-repaired fitter. The four larger points use earlier browser programs fitted by ray parity before shell repair and measured with the same renderer and camera views. The table shows both fitting changes and file size effects. A larger sweep using the final fitter was held while shared RAM use stayed above the 80% budget. The earlier programs used grids of 181, 248, 214 and 292 cells along the longest axis. The first two used palettes of 160 and 224 entries. The 1 MB and 2 MB points used direct material values.

Two candidates under 100 kB were tested. The 94.70 kB fit scored 98.06% IoU, mean ΔE₀₀ 5.32 and 39.96% below 2. The 98.57 kB fit leaves more grid cells for the face and fine geometry, and scored higher on overlap and colour.

The 98.57 kB fit preserves the outline and large colour areas. The face, narrow panel edges, small markings and reflections are visibly softer. Just 0.12% of the foreground union matched all three RGB channels exactly. An identical image would require preserving substantially more appearance and surface detail.

**Visually indistinguishable size: none observed.** The 2.03 MB example is closest at this scale. The surface sheen and the detail around the eyes still differ side by side. [2.03 MB comparison](../../.evani/shots/pure-code/robot/2mb-front.png)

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

Both committed programs regenerated to identical SHA-256 hashes. The local-file viewer passed keyboard and layout checks at 700, 1280 and 2560 pixels with networking disabled. The repository has no `test:quick` script. The direct conversion, offline render, CIEDE2000 reference pair and eight-view screenshot comparisons were used as the relevant checks.

## Prior art

Signed-distance primitive code is compact for regular geometry. An implicit field can fit irregular parts at a range of resolutions and lets the browser create fresh geometry. This experiment fits a grid of signed distance coefficients, sparsifies it around sign changes and extracts a surface with averaged edge crossings. [Inigo Quilez, Distance Functions](https://iquilezles.org/articles/distfunctions/) · [Kazhdan, Bolitho and Hoppe, Poisson Surface Reconstruction](https://www.cs.jhu.edu/~misha/MyPapers/SGP06.pdf)

The previous exact-copy experiment produced a 20.3 MB WASM with the source asset data inside it. Draco is shipped under Apache 2.0 and likewise encodes existing mesh connectivity and attributes for playback. The Evani library search returned no comparable Code Pack. [Previous pipeline results](../meshy-wasm-pipeline/RESULTS.md) · [Google Draco repository](https://github.com/google/draco)
