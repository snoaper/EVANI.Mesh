// Side-by-side picture of several models from the same camera, in E.Mesh's own viewer (hidden, muted Chrome).
//   node tools/compare-models.mjs <out.png> "<label>=<model.glb>[@<turn degrees>]" ... [--views=3q,side,front] [--size=560]
// Each model is scaled to the same size, stood on the ground and turned by its own degrees first (TRELLIS.2 does not
// always face a model the same way), then drawn from each view, textured and in clay (shape only).
// Rows: one per view and mode; columns: one per model.
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const args = process.argv.slice(2)
const flag = (name, def) => (args.find((a) => a.startsWith(`--${name}=`)) || `--${name}=${def}`).split('=')[1]
const out = args.find((a) => !a.startsWith('--') && a.endsWith('.png'))
const models = args.filter((a) => a.includes('=') && !a.startsWith('--')).map((a) => {
  const [label, rest] = [a.slice(0, a.indexOf('=')), a.slice(a.indexOf('=') + 1)]
  const at = rest.lastIndexOf('@')
  const file = at > 2 ? rest.slice(0, at) : rest
  return { label, file, turn: at > 2 ? Number(rest.slice(at + 1)) : 0 }
})
if (!out || !models.length) {
  console.error('Usage: node tools/compare-models.mjs <out.png> "<label>=<model.glb>[@<degrees>]" ...')
  process.exit(2)
}
// view: [camera direction, zoom (1 = whole model), aim point as a share of the model's size from its centre]
const VIEWS = {
  '3q': [[0.55, 0.32, 0.77], 1, [0, 0, 0]], side: [[0, 0.12, 1], 1, [0, 0, 0]], front: [[1, 0.15, 0], 1, [0, 0, 0]],
  top: [[0.15, 1, 0.25], 1, [0, 0, 0]], broadside: [[1, 0.15, 0], 1, [0, 0, 0]],
  back3q: [[-0.55, 0.32, -0.77], 1, [0, 0, 0]], // the side a three-quarter picture can't show
  close: [[1, 0.25, 0.35], 0.4, [0, 0.12, 0.18]], // a close look at the upper middle (rigging, sails, rails)
}
const NAMES = { '3q': 'three-quarter', back3q: 'back three-quarter', close: 'close-up' }
const views = flag('views', '3q,side').split(',')
const size = Number(flag('size', 560))

const bundle = await build({
  stdin: { contents: "import { Viewer } from './web/src/viewer.js'; import * as THREE from 'three'; window.Viewer = Viewer; window.THREE = THREE", resolveDir: REPO },
  bundle: true, format: 'iife', write: false, logLevel: 'silent',
})
const PAGE = `<!doctype html><meta charset="utf-8"><body style="margin:0;background:#15181d"><div id="v" style="width:${size}px;height:${size}px;position:relative"></div><script src="v.js"></script>`
const server = http.createServer((req, res) => {
  if (req.url === '/v.js') { res.writeHead(200, { 'content-type': 'text/javascript' }); return res.end(bundle.outputFiles[0].contents) }
  const m = /^\/m\/(\d+)$/.exec(req.url)
  if (m) { res.writeHead(200, { 'content-type': 'model/gltf-binary' }); return res.end(fs.readFileSync(models[Number(m[1])].file)) }
  res.writeHead(200, { 'content-type': 'text/html' })
  res.end(PAGE)
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const url = `http://127.0.0.1:${server.address().port}/`

const profile = path.join(REPO, '.evani/tmp/ship-quality/compare-profile')
fs.mkdirSync(profile, { recursive: true })
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
  viewport: { width: size, height: size },
})
try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  await page.goto(url, { waitUntil: 'load' })
  await page.evaluate(() => {
    window.viewer = new window.Viewer(document.getElementById('v'))
    window.viewer.grid.visible = false
  })
  const cells = [] // [row][col] data URLs
  for (let i = 0; i < models.length; i++) {
    const info = await page.evaluate(async ({ i, turn }) => {
      const buf = await (await fetch(`/m/${i}`)).arrayBuffer()
      const stats = await window.viewer.loadArrayBuffer(buf)
      window.viewer.root.rotation.y = (turn * Math.PI) / 180
      return { triangles: stats.triangles }
    }, { i, turn: models[i].turn })
    models[i].triangles = info.triangles
    models[i].mb = (fs.statSync(models[i].file).size / 1048576).toFixed(1)
    let row = 0
    for (const v of views) {
      for (const mode of ['textured', 'clay']) {
        const [dir, zoom, aim] = VIEWS[v]
        const shot = await page.evaluate(async ({ dir, zoom, aim, mode }) => {
          const V = window.viewer
          const T = window.THREE
          V.setMode(mode)
          const box = new T.Box3().setFromObject(V.root)
          const sz = box.getSize(new T.Vector3())
          const c = box.getCenter(new T.Vector3()).add(new T.Vector3(aim[0] * sz.x, aim[1] * sz.y, aim[2] * sz.z))
          const r = Math.max(sz.length() / 2, 0.1)
          const dist = (r / Math.sin((V.camera.fov * Math.PI) / 360)) * zoom
          V.camera.position.copy(c).addScaledVector(new T.Vector3(...dir).normalize(), dist)
          V.controls.target.copy(c)
          V.camera.near = dist / 100
          V.camera.far = dist * 100
          V.camera.updateProjectionMatrix()
          V.controls.update()
          await new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res)))
          V.renderer.render(V.scene, V.camera)
          return V.renderer.domElement.toDataURL('image/png')
        }, { dir, zoom, aim, mode })
        cells[row] = cells[row] || []
        cells[row][i] = { shot, caption: `${NAMES[v] || v} · ${mode}` }
        row++
      }
    }
  }
  // Compose: a header per column, one row per view and mode.
  const W = Math.min(size, 480)
  const html = `<!doctype html><meta charset="utf-8"><style>
    body{margin:0;background:#15181d;color:#e8ebf0;font:14px system-ui,'Segoe UI',sans-serif}
    table{border-collapse:collapse} td,th{padding:4px;vertical-align:top}
    th{font-size:15px;text-align:left;padding:10px 6px 4px} th small{display:block;font-weight:400;color:#9aa3b2;font-size:12px}
    img{width:${W}px;height:${W}px;display:block;border-radius:6px;background:#1f232b}
    .cap{color:#9aa3b2;font-size:12px;padding:2px 2px 0}
  </style><table><tr>${models.map((m) => `<th>${m.label}<small>${m.triangles.toLocaleString()} triangles · ${m.mb} MB</small></th>`).join('')}</tr>
  ${cells.map((row) => `<tr>${row.map((c) => `<td><img src="${c.shot}"><div class="cap">${c.caption}</div></td>`).join('')}</tr>`).join('')}</table>`
  const comp = await ctx.newPage()
  await comp.setViewportSize({ width: models.length * (W + 8) + 8, height: 400 })
  await comp.setContent(html, { waitUntil: 'load' })
  fs.mkdirSync(path.dirname(path.resolve(out)), { recursive: true })
  await comp.screenshot({ path: out, fullPage: true })
  console.log(`saved ${out}`)
  for (const m of models) console.log(`${m.label}: ${m.triangles} triangles, ${m.mb} MB`)
} finally {
  await ctx.close()
  server.close()
}
