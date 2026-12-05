# Robot regenerated in browser code

The converter fits a new surface and material field to an opaque GLB in its rest pose. The browser evaluates the fit, creates vertices at zero crossings, joins them into a surface and draws it with WebGL 2. Conversion and playback are deterministic programs. The emitted HTML has no runtime network dependencies.

The three source images are read during fitting. The material field represents local base colour, glow, roughness and metallic appearance. Its regions are defined in 3D space. The file carries quantized fitted coefficients and browser code. It includes no source vertices, triangle indices, UVs, image bytes, skeleton or clips.

## Sharper fits at 100, 250 and 500 kB

The source is 14,531,396 bytes. The offline programs at 100, 250 and 500 kB are about 145×, 58× and 29× smaller. Sizes use 1 kB = 1,000 bytes.

| Fit | HTML bytes | Silhouette IoU | Mean ΔE₀₀ | Pixels with ΔE₀₀ < 2 | Front mean ΔE₀₀ |
|---|---:|---:|---:|---:|---:|
| Previous 100 kB | 98,566 | 98.46% | 4.95 | 41.00% | 5.97 |
| [Sharpened 100 kB](robot.html) | **99,966** | **98.44%** | **4.78** | **42.33%** | **5.46** |
| Previous 250 kB | 235,306 | 99.04% | 3.56 | 52.76% | 4.23 |
| [Sharpened 250 kB](robot-250.html) | **249,796** | **99.04%** | **3.38** | **54.46%** | **3.58** |
| [Sharpened 500 kB](robot-500.html) | **499,680** | **99.41%** | **2.34** | **69.15%** | **2.15** |

The 100 kB fit makes the eye shapes, smile and dark screen rim clearer, with more definition around the badge and apron pockets. The 250 kB fit resolves the pupils, highlights, badge ring and thin apron details more clearly. Both still soften seams, tool edges and small highlights. The 100 kB fit shows more uneven shading on the screen and trim, and its silhouette overlap is 0.02 percentage points lower than before. The projected detail contributes most where the surface faces forward.

In the matched front face crop, mean ΔE₀₀ moved from 6.50 to 5.44 at 100 kB and from 4.48 to 3.07 at 250 kB. The share of face pixels below 2 went from 34.52% to 30.09% at 100 kB and from 44.74% to 55.53% at 250 kB. In the front apron crop, mean ΔE₀₀ moved from 6.35 to 6.06 and from 4.31 to 3.76, respectively. These crop measurements use the same 416 × 416 front view as the full scores.

- 100 kB. [Eight views](../../.evani/shots/pure-code/robot-v2/all-views.png) · [Face close-up](../../.evani/shots/pure-code/robot-v2/face-close-up.png)
- 250 kB. [Eight views](../../.evani/shots/pure-code/robot-v2/250-kb/all-views.png) · [Face close-up](../../.evani/shots/pure-code/robot-v2/250-kb/face-close-up.png)

The converter evaluates the source and rebuilt surfaces along +Z and fits their differences in colour, emission, material response and normals. It stores a three-level wavelet approximation of those differences. Overlapping focus rectangles keep the most detail around the face and give the apron and chest priority over less visible areas. The browser rebuilds the correction field, applies it to nearby front-facing surfaces and lights the result from the fitted materials. Splitting the shape into packed signs and distances at sign-changing edges freed space for 14,701 and 42,890 bytes of compressed front coefficients, respectively, before printable encoding.

| Detail test | Best tested 100 kB mean ΔE₀₀ | Tested 250 kB mean ΔE₀₀ |
|---|---:|---:|
| Absolute material in cosine-transform blocks | 6.29 | 4.22 |
| Absolute material with continuous wavelets | 6.58 | 4.35 |
| Wavelet residuals with face and apron priority | **4.78** | **3.38** |

The absolute block fit showed visible squares. Continuous wavelets removed the block edges. Fitting residuals kept the smooth areas from the base material and used the extra coefficients for front detail.

### Refining the 500 kB fit

The 500 kB fit uses a finer grid across the whole body and more samples around the face and apron. The projected residual encodes brightness and two colour differences, so a change shared by all three colour channels uses one coefficient. The browser decodes these into colour corrections and relights the reconstructed surface.

| Round | Change | HTML bytes | Silhouette IoU | Mean ΔE₀₀ | Pixels with ΔE₀₀ < 2 |
|---|---|---:|---:|---:|---:|
| 1 | Finer grid and denser front detail | 499,792 | 99.34% | 2.45 | 68.42% |
| 2 | Six projected fields | 499,920 | 99.28% | 2.64 | 64.91% |
| 3 | Six fields with a finer grid and more bytes for the front | 499,919 | 99.39% | 2.53 | 66.27% |
| 4 | Front field with more priority on the apron | 499,845 | 99.34% | 2.42 | 68.49% |
| 5 | Separate brightness and colour residuals on the same grid | 498,271 | 99.34% | 2.41 | 68.80% |
| 6 | Finer shape grid and coarser crossing distances. Selected fit. | 499,680 | 99.41% | 2.34 | 69.15% |
| 7 | Finer shape grid with fewer bytes for front detail | 499,901 | 99.42% | 2.32 | 69.04% |
| 8 | Intermediate grid with more bytes for front detail | 498,398 | 99.40% | 2.37 | 68.69% |

The six-field fits reduced some errors on the backpack and top of the head, while reducing the clarity of the eyes, screen rim and tools. Round 6 had the highest share of pixels below ΔE₀₀ 2. Round 7 lowered the eight-view mean by 0.02 and raised the face and apron crop means by 0.06 and 0.03. Round 6 also had lower error from the overhead and opposite front-quarter views.

| Front crop | 100 kB mean ΔE₀₀ | 250 kB mean ΔE₀₀ | 500 kB mean ΔE₀₀ |
|---|---:|---:|---:|
| Face | 5.44 | 3.07 | 2.04 |
| Apron | 6.04 | 3.81 | 2.10 |

The finer grid sharpened seams and trim around the whole body. The face still has faint grain and softer eye highlights, and the badge ring is slightly broader. Some pocket stitches, the narrow wrench edges, and the backpack and cuff seams remain softer.

[Eight views](../../.evani/shots/pure-code/robot-500/all-views.png) · [Other front quarter](../../.evani/shots/pure-code/robot-500/other-front-quarter.png) · [Top](../../.evani/shots/pure-code/robot-500/top.png) · [Face close-up](../../.evani/shots/pure-code/robot-500/face-close-up.png) · [Apron close-up](../../.evani/shots/pure-code/robot-500/apron-close-up.png) · [All rounds](../../.evani/shots/pure-code/robot-500/)

## Earlier size versus fidelity sweep

These are the results from the earlier programs at commits `829601a` and `dd5c27a`. The earlier 100 kB fit used 42,488 bytes of compressed shape coefficients and 25,442 bytes of compressed material. The 18,631-byte tiny program uses 3,984 bytes of compressed fit coefficients.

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

The 500 kB build spends more of its budget on the shape grid. The 1 MB build spends more on material detail, which improves colour and slightly reduces silhouette overlap in the chosen fit.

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

Open [robot.html](robot.html), [robot-250.html](robot-250.html), or [robot-500.html](robot-500.html) in a WebGL 2 browser. Drag or use the arrow keys to rotate. Scroll to zoom. [robot-tiny.html](robot-tiny.html) is the earlier 18.63 kB fit. All four run as local files with the network offline.

From the project directory, use Python 3.11 or newer with NumPy, SciPy and Pillow. The existing project virtual environment was used here.

```powershell
$source = '.evani/tabs/emesh/models/20261204-123102-4df4ef/model.glb'
$low = "$env:APPDATA/Evani.App/tools/run-low.mjs"
$env:TEMP = 'C:\VibeArea\EVANI.Mesh\.evani\tmp\codex\tmp'
$env:TMP = $env:TEMP
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$focus = @('--detail-focus', '.23', '.32', '.76', '.92', '--detail-focus', '.30', '.63', '.70', '.87')
node $low .\.venv\Scripts\python.exe experiments/pure-code/convert.py $source experiments/pure-code/robot.html --resolution 143 --palette 112 --precision 6 --seal .22 --detail-budget 100000 --detail-resolution 288 @focus
node $low .\.venv\Scripts\python.exe experiments/pure-code/convert.py $source experiments/pure-code/robot-250.html --resolution 206 --palette 160 --precision 31 --seal .22 --detail-budget 250000 --detail-resolution 376 @focus
node $low .\.venv\Scripts\python.exe experiments/pure-code/convert.py $source experiments/pure-code/robot-500.html --resolution 304 --palette 224 --precision 10 --seal .22 --detail-budget 500000 --detail-resolution 560 --detail-chroma @focus --detail-focus .33 .29 .69 .63
```

Convert another supported model by replacing the input and output paths. `--resolution` controls the shape grid. `--precision` controls distance quantization. `--palette` limits the fitted material colours, with `0` selecting direct region coefficients. `--material-step` groups adjacent regions to reduce size. `--seal` controls how much the fitting pass closes thin shells.

`--detail-budget` caps the entire HTML file in bytes and enables the +Z correction fit. `--detail-resolution` controls the density of that fit. `--detail-chroma` encodes brightness and colour differences separately. Each `--detail-focus` takes left, bottom, right and top coordinates from 0 to 1 in the normalized projection. Set the rectangles for the new model's features or omit them for uniform spatial priority. Overlapping rectangles increase their shared area's priority.

The converter supports ordinary opaque GLB triangle meshes with scene transforms and embedded PNG, JPEG or WebP textures. Input with sparse accessors, compressed geometry, translucent surfaces or custom material shaders is outside this experiment. Very thin parts can disappear at coarse resolutions. Conversion uses the rest geometry and ignores the animation clips.

The rigged source has Idle, Jump, Walk and Wave. These fits use the rest pose.

## Comparison method

The test loaded the original GLB with Three.js and rendered the fitted program directly as a local HTML file in muted, offline headless Chrome. Both used the same camera, neutral studio shader and 416 × 416 image size with antialiasing disabled for measurement. The test shader uses the original base colour, emissive, roughness and metallic maps as the reference. These numbers characterize this shared lighting setup.

Silhouette IoU is the number of pixels where both models appear divided by the number where either appears. Mean, maximum and the share below 2 use CIEDE2000 colour difference across that same foreground union. If only one model appears at a pixel, its colour is compared with the backdrop. This gives outline errors a measurable cost without counting the large matching background. The visual assessment uses the eight aligned views at the same display scale. [Sharma, Wu and Dalal, CIEDE2000 reference](https://www.hajim.rochester.edu/ece/sites/gsharma/ciede2000/)

## Reproduce the comparison

The existing Node dependencies provide Three.js and Playwright. Set `CHROME` to a different Chrome executable if needed. The comparison intercepts its local test URLs inside Playwright and needs no server.

```powershell
$env:PURE_CODE_SMOKE = '1'
$env:PURE_CODE_CLOSEUP = '1'
$renders = '.evani/tmp/pure-code/robot-v2/recheck'
$shots = '.evani/shots/pure-code/robot-v2'
node $low node experiments/pure-code/measure.mjs $source $renders experiments/pure-code/robot.html experiments/pure-code/robot-250.html
node $low .\.venv\Scripts\python.exe experiments/pure-code/score.py $renders --pictures $shots --selected robot --close-up .345 .175 .674 .41
node $low .\.venv\Scripts\python.exe experiments/pure-code/score.py $renders --pictures "$shots/250-kb" --selected robot-250 --close-up .345 .175 .674 .41
```

Pass additional HTML files to `measure.mjs` to score them alongside the committed fits. Omit `PURE_CODE_SMOKE` to skip the three viewport checks for intermediate fits.

Set `PURE_CODE_EXTENDED=1` to add the other front quarter and a directly overhead view. They are reported individually, so the aggregate remains comparable with the earlier eight-view scores. With `PURE_CODE_CLOSEUP=1`, the larger front capture supplies both close-ups. The crop scores use matching regions of the standard 416 × 416 renders.

```powershell
$env:PURE_CODE_EXTENDED = '1'
$renders = '.evani/tmp/pure-code/robot-500/recheck'
$shots = '.evani/shots/pure-code/robot-500'
node $low node experiments/pure-code/measure.mjs $source $renders experiments/pure-code/robot-500.html
node $low .\.venv\Scripts\python.exe experiments/pure-code/score.py $renders --pictures $shots --selected robot-500 --close-up .345 .175 .674 .41 --apron-close-up .34 .419 .674 .693
```

The prior sweep also used the default seed and a material step of 1. These are the remaining settings for the listed historical builds.

| Actual HTML | Resolution | Precision | Palette | Seal |
|---|---:|---:|---:|---:|
| 47.98 kB | 90 | 23 | 72 | 0.25 |
| 235.31 kB | 206 | 31 | 160 | 0.22 |
| 493.80 kB | 291 | 31 | 224 | 0.22 |
| 1,010.23 kB | 261 | 31 | 0 | 0.22 |
| 1,563.69 kB | 324 | 31 | 0 | 0.22 |
| 1,968.28 kB | 364 | 31 | 0 | 0.22 |

At its recorded revision, each sharpened program regenerated to the same SHA-256 hash as its saved build and passed offline keyboard and layout checks at 700, 1280 and 2560 pixels. The scoring implementation matched all 34 published CIEDE2000 reference pairs in the earlier run within 0.0001. Direct conversion, offline browser rendering and the eight-view comparisons served as the checks for this experiment. [Published colour-difference test data](https://hajim.rochester.edu/ece/sites/gsharma/ciede2000/dataNprograms/ciede2000testdata.txt)

A separate two-node fixture with a translated part and vertex colours converted to 15.34 kB and reached 96.71% silhouette IoU across the same views. This checks the scene transform and colour paths on a model independent of the robot.

## Prior art

Signed-distance primitive code is compact for regular geometry. An implicit field can fit irregular parts at a range of resolutions and lets the browser create fresh geometry. This experiment fits a grid of signed distance coefficients, sparsifies it around sign changes and extracts a surface with averaged edge crossings. [Inigo Quilez, Distance Functions](https://iquilezles.org/articles/distfunctions/) · [Kazhdan, Bolitho and Hoppe, Poisson Surface Reconstruction](https://www.cs.jhu.edu/~misha/MyPapers/SGP06.pdf)

The previous exact-copy experiment produced a 20.3 MB WASM with the source asset data inside it. Draco is shipped under Apache 2.0 and likewise encodes existing mesh connectivity and attributes for playback. The Evani library search returned no comparable Code Pack. [Previous pipeline results](../meshy-wasm-pipeline/RESULTS.md) · [Google Draco repository](https://github.com/google/draco)
