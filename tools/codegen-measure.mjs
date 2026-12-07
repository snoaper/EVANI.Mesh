// Draws the original GLB and one or more converted programs from the same eight views in a hidden,
// muted browser, so tools/codegen_score.py can score them (silhouette IoU, colour difference).
//   node tools/codegen-measure.mjs model.glb <render folder> out.html [more.html ...] [--seeds 0,7,42] [--smoke]
// --seeds  also draws those seeds of each program (folders <name>@<seed>); seed 0 is the fit itself
// --smoke  first opens each program at 700, 1280 and 2560 px, offline, and checks it draws and turns
// --shots <folder>  with --seeds: one large front-quarter picture per seed, for looking at
// Both sides go through the same shader (backend/emesh/codegen/runtime.js) with antialiasing off.
import { chromium } from 'playwright-core'
import { build } from 'esbuild'
import { mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises'
import { basename, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { glslPlugin } from './build-codegen.mjs'

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')
const argv = process.argv.slice(2)
const flag = (name) => {
  const at = argv.indexOf(name)
  if (at < 0) return null
  const value = argv[at + 1]
  argv.splice(at, 2)
  return value
}
const seeds = (flag('--seeds') || '').split(',').filter(Boolean).map(Number)
const shots = flag('--shots')
const smokeFirst = argv.includes('--smoke')
if (smokeFirst) argv.splice(argv.indexOf('--smoke'), 1)
const [model, renderDir, ...files] = argv
if (!model || !renderDir || !files.length) {
  throw Error('Usage: node tools/codegen-measure.mjs model.glb render-directory output.html [other.html ...] [--seeds 0,7] [--smoke]')
}
const views = [
  ['front', 0, .12], ['front-quarter', Math.PI / 4, .16], ['side', Math.PI / 2, .10],
  ['rear-quarter', 3 * Math.PI / 4, .17], ['back', Math.PI, .12], ['other-side', -Math.PI / 2, .10],
  ['high-quarter', -Math.PI / 4, .49], ['low-quarter', Math.PI / 4, -.23],
]
const dimension = 416
const scratch = resolve(renderDir)
const profile = join(scratch, 'profile')
await rm(profile, { recursive: true, force: true })
await mkdir(profile, { recursive: true })
const modelFile = await readFile(model)
const origin = 'http://codegen.invalid'
const threeRoot = resolve(root, 'node_modules/three')

// The runtime with its original-GLB drawing path kept in.
const bundle = await build({
  stdin: { contents: "import { createView } from './backend/emesh/codegen/runtime.js'; window.createView = createView", resolveDir: root },
  bundle: true, format: 'iife', write: false, logLevel: 'silent', define: { REFERENCE: 'true' }, plugins: [glslPlugin],
})
const runtime = bundle.outputFiles[0].text

const browser = await chromium.launchPersistentContext(profile, {
  executablePath: process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
  viewport: { width: dimension, height: dimension },
  deviceScaleFactor: 1,
  offline: true,
})

const reference = `<!doctype html><meta charset="utf-8"><canvas></canvas>
<script type="importmap">{"imports":{"three":"/three/build/three.module.js","three/addons/":"/three/examples/jsm/"}}</script>
<script src="/runtime.js"></script>
<script type="module">
  import { Box3, Vector3, Matrix3 } from 'three';
  import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
  window.compareReady=(async()=>{
    const gltf=await new GLTFLoader().loadAsync('/model.glb');
    const scene=gltf.scene;
    scene.updateMatrixWorld(true);
    const bounds=new Box3().setFromObject(scene,true);
    const center=bounds.getCenter(new Vector3());
    const size=bounds.getSize(new Vector3());
    const scale=Math.max(size.x,size.y,size.z);
    const parts=[];
    const vector=new Vector3();
    const wrap={1000:10497,1001:33071,1002:33648};
    const texture=map=>map&&({
      image:map.image, wrapS:wrap[map.wrapS], wrapT:wrap[map.wrapT],
      magFilter:map.magFilter===1003?9728:9729,
    });
    scene.traverse(mesh=>{
      if (!mesh.isMesh) return;
      const {geometry, material}=mesh;
      if (!geometry.getAttribute('normal')) geometry.computeVertexNormals();
      const {position, normal, uv, color}=geometry.attributes;
      const normals=new Float32Array(3*position.count), positions=new Float32Array(normals.length);
      const uvs=uv?new Float32Array(2*position.count):undefined;
      const colours=color?new Float32Array(normals.length):undefined;
      const normalMatrix=new Matrix3().getNormalMatrix(mesh.matrixWorld);
      for (let i=0;i<position.count;i++) {
        vector.fromBufferAttribute(position,i).applyMatrix4(mesh.matrixWorld).sub(center).divideScalar(scale);
        vector.toArray(positions,3*i);
        vector.fromBufferAttribute(normal,i).applyNormalMatrix(normalMatrix).toArray(normals,3*i);
        if (uv) { uvs[2*i]=uv.getX(i); uvs[2*i+1]=uv.getY(i); }
        if (color) vector.fromBufferAttribute(color,i).toArray(colours,3*i);
      }
      const indices=Uint32Array.from(geometry.index?.array||positions.subarray(0,position.count),(_,i)=>geometry.index?_:i);
      if (mesh.matrixWorld.determinant()<0) {
        for (let i=0;i<indices.length;i+=3) [indices[i+1],indices[i+2]]=[indices[i+2],indices[i+1]];
      }
      parts.push({
        reference:true,positions,normals,indices,uv:uvs,colours,doubleSided:material.side===2,
        baseMap:texture(material.map), emissionMap:texture(material.emissiveMap),
        mrMap:texture(material.metalnessMap||material.roughnessMap),
        baseFactor:[...material.color.toArray(),material.opacity],
        emissionFactor:material.emissive?.clone().multiplyScalar(material.emissiveIntensity).toArray(),
        mrFactor:[material.roughness??1,material.metalness??0],
      });
    });
    const canvas=document.querySelector('canvas');
    canvas.width=canvas.height=${dimension};
    return createView(canvas,parts,false);
  })();
</script>`

await browser.route(`${origin}/**`, async (route) => {
  const { pathname } = new URL(route.request().url())
  if (pathname === '/reference') {
    await route.fulfill({ contentType: 'text/html', body: reference })
  } else if (pathname === '/runtime.js') {
    await route.fulfill({ contentType: 'text/javascript', body: runtime })
  } else if (pathname === '/model.glb') {
    await route.fulfill({ contentType: 'model/gltf-binary', body: modelFile })
  } else if (pathname.startsWith('/three/') && pathname.endsWith('.js')) {
    const file = resolve(threeRoot, pathname.slice('/three/'.length))
    if (!file.startsWith(threeRoot + '\\') && !file.startsWith(threeRoot + '/')) return route.abort()
    await route.fulfill({ contentType: 'text/javascript', body: await readFile(file) })
  } else {
    await route.abort()
  }
})

async function openPage(url, comparison = false) {
  const page = await browser.newPage()
  const errors = []
  const network = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('request', (req) => { if (/^https?:/.test(req.url())) network.push(req.url()) })
  if (comparison) {
    await page.addInitScript(() => {
      const getContext = HTMLCanvasElement.prototype.getContext
      HTMLCanvasElement.prototype.getContext = function (type, options) {
        return getContext.call(this, type, type === 'webgl2' ? { ...options, antialias: false } : options)
      }
    })
  }
  await page.goto(url, { waitUntil: 'load', timeout: 60000 })
  return { page, errors, network }
}

async function save(label, images) {
  const folder = join(scratch, label)
  await mkdir(folder, { recursive: true })
  for (const [view, png] of images) await writeFile(join(folder, view + '.png'), Buffer.from(png, 'base64'))
}

const capture = async ({ referencePage, views, dimension, seed, large }) => {
  const canvas = document.querySelector('canvas')
  const viewer = await (referencePage ? window.compareReady : window.modelReady)
  const started = performance.now()
  if (seed !== null && viewer.setSeed) viewer.setSeed(seed)
  const took = performance.now() - started
  const frames = views.map(([name, yaw, pitch]) => {
    if (canvas.width !== dimension || canvas.height !== dimension) canvas.width = canvas.height = dimension
    viewer.draw(yaw, pitch, 1.98, [0, 0, 0], false, 0)
    if (viewer.gl.getError()) throw Error('WebGL render failed for ' + name)
    return [name, viewer.gl.canvas.toDataURL('image/png').split(',')[1]]
  })
  let big = null
  if (large) {
    canvas.width = canvas.height = large
    viewer.draw(.55, .14, 1.98, [27 / 255, 34 / 255, 45 / 255], false, 1)
    big = viewer.gl.canvas.toDataURL('image/png').split(',')[1]
  }
  return { frames, big, took }
}

async function render(url, label, referencePage) {
  const { page, errors } = await openPage(url, !referencePage)
  const times = {}
  try {
    await page.waitForFunction((isReference) => (isReference ? !!window.compareReady : !!window.modelReady), referencePage)
    const first = await page.evaluate(capture, { referencePage, views, dimension, seed: null, large: 0 })
    await save(label, first.frames)
    if (!referencePage) {
      for (const seed of seeds) {
        const shot = await page.evaluate(capture, { referencePage, views, dimension, seed, large: shots ? 900 : 0 })
        times[seed] = Math.round(shot.took)
        await save(`${label}@${seed}`, shot.frames)
        if (shots) {
          await mkdir(resolve(shots), { recursive: true })
          await writeFile(join(resolve(shots), `${label}-seed-${seed}.png`), Buffer.from(shot.big, 'base64'))
        }
      }
    }
    if (errors.length) throw Error(errors.join('\n'))
  } finally {
    await page.close()
  }
  return times
}

async function smoke(file) {
  const url = pathToFileURL(resolve(file)).href
  const { page, errors, network } = await openPage(url)
  try {
    await page.evaluate(async () => { await window.modelReady })
    for (const width of [700, 1280, 2560]) {
      await page.setViewportSize({ width, height: 760 })
      await page.waitForFunction((width) => document.querySelector('canvas').clientWidth === width, width)
      const baseline = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL())
      await page.locator('canvas').press('ArrowRight')
      await page.waitForFunction((previous) => document.querySelector('canvas').toDataURL() !== previous, baseline)
      const ok = await page.evaluate(() => [document.querySelector('#status'), document.querySelector('#bar')].every((element) => {
        if (!element || element.hidden) return true
        const box = element.getBoundingClientRect()
        return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight
      }) && document.querySelector('#status').textContent.includes('to look'))
      if (!ok) throw Error(`Viewer layout failed at ${width}px`)
    }
    if (errors.length || network.length) throw Error([...errors, ...network].join('\n'))
  } finally {
    await page.close()
  }
}

try {
  if (smokeFirst) {
    for (const file of files) {
      await smoke(file)
      console.log(`Offline viewer passed at 700, 1280 and 2560px: ${file}`)
    }
  }
  await render(origin + '/reference', 'reference', true)
  const outputs = []
  for (const file of files) {
    const label = basename(file, '.html')
    const times = await render(pathToFileURL(resolve(file)).href, label, false)
    const bytes = (await stat(file)).size
    outputs.push([label, bytes])
    for (const seed of seeds) outputs.push([`${label}@${seed}`, bytes])
    console.log(`Rendered ${label}: ${bytes} bytes, ${views.length} views${seeds.length ? `, seeds ${seeds.join(' ')} (ms to vary: ${Object.values(times).join(' ')})` : ''}`)
  }
  await writeFile(join(scratch, 'renders.json'), JSON.stringify({ views: views.map(([name]) => name), extraViews: [], dimension, outputs }, null, 2) + '\n')
} finally {
  await browser.close()
}
