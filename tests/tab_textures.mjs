// Regression test: models keep their textures in the Evani tab's viewer.
//   node tests/tab_textures.mjs [extra.glb ...]
// The Evani tab runs in a frame whose security policy allows no fetch() at all (connect-src 'none'), while
// pictures may come from blob: addresses (img-src blob:). three.js' GLTFLoader reads a GLB's embedded textures
// with fetch(blob:) by default, so in the tab every model showed plain white (Dec 2026). This test serves the
// viewer under that same policy in a hidden, muted Chrome and loads a textured still model and a rigged
// (skinned, animated) copy of it, plus any GLB paths given, and checks each one ends up with its base-colour
// texture decoded and visibly drawn (the view differs from the same model drawn without it). Exits 1 on the first failure.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
// The same rules as Evani.App's customTabCsp() for a tab with no network.
const TAB_CSP = [
  "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
  "font-src 'self' data:", "media-src 'self' data: blob:", "connect-src 'none'", "worker-src 'none'", "object-src 'none'",
].join('; ')

// ---- a rigged copy of a GLB: one joint, every vertex weighted to it, one short clip ----
function readGlb(buf) {
  const jsonLen = buf.readUInt32LE(12)
  const json = JSON.parse(buf.subarray(20, 20 + jsonLen).toString('utf8'))
  const binStart = 20 + jsonLen + 8
  const bin = buf.subarray(binStart, binStart + buf.readUInt32LE(20 + jsonLen))
  return { json, bin }
}
function writeGlb(json, bin) {
  const pad = (b, fill) => Buffer.concat([b, Buffer.alloc((4 - (b.length % 4)) % 4, fill)])
  const j = pad(Buffer.from(JSON.stringify(json), 'utf8'), 0x20)
  const b = pad(bin, 0)
  const head = Buffer.alloc(12)
  head.write('glTF', 0); head.writeUInt32LE(2, 4); head.writeUInt32LE(12 + 8 + j.length + 8 + b.length, 8)
  const chunk = (len, type) => { const c = Buffer.alloc(8); c.writeUInt32LE(len, 0); c.write(type, 4); return c }
  return Buffer.concat([head, chunk(j.length, 'JSON'), j, chunk(b.length, 'BIN\0'), b])
}
export function rigged(glb) {
  const { json, bin } = readGlb(glb)
  const parts = [bin]
  let size = bin.length
  const add = (data, accessor) => {
    while (size % 4) { parts.push(Buffer.alloc(1)); size += 1 }
    json.bufferViews.push({ buffer: 0, byteOffset: size, byteLength: data.length })
    parts.push(data); size += data.length
    json.accessors.push({ bufferView: json.bufferViews.length - 1, ...accessor })
    return json.accessors.length - 1
  }
  const meshNode = json.nodes.findIndex((n) => n.mesh !== undefined)
  const prim = json.meshes[json.nodes[meshNode].mesh].primitives[0]
  const count = json.accessors[prim.attributes.POSITION].count
  const weights = new Float32Array(count * 4)
  for (let i = 0; i < count; i++) weights[i * 4] = 1
  prim.attributes.JOINTS_0 = add(Buffer.alloc(count * 4), { componentType: 5121, count, type: 'VEC4' })
  prim.attributes.WEIGHTS_0 = add(Buffer.from(weights.buffer), { componentType: 5126, count, type: 'VEC4' })
  const ibm = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
  json.nodes.push({ name: 'Hips' })
  const joint = json.nodes.length - 1
  json.scenes[json.scene || 0].nodes.push(joint)
  json.skins = [{ joints: [joint], inverseBindMatrices: add(Buffer.from(ibm.buffer), { componentType: 5126, count: 1, type: 'MAT4' }) }]
  json.nodes[meshNode].skin = 0
  const times = add(Buffer.from(new Float32Array([0, 1]).buffer), { componentType: 5126, count: 2, type: 'SCALAR', min: [0], max: [1] })
  const s = Math.sin(0.2)
  const rots = add(Buffer.from(new Float32Array([0, 0, 0, 1, 0, s, 0, Math.cos(0.2)]).buffer), { componentType: 5126, count: 2, type: 'VEC4' })
  json.animations = [{ name: 'Idle', samplers: [{ input: times, output: rots }], channels: [{ sampler: 0, target: { node: joint, path: 'rotation' } }] }]
  const out = Buffer.concat(parts)
  json.buffers = [{ byteLength: out.length }]
  return writeGlb(json, out)
}

// ---- the page: the real viewer, alone, under the tab's policy ----
const bundle = await build({
  stdin: { contents: "import { Viewer } from './web/src/viewer.js'; window.Viewer = Viewer", resolveDir: REPO },
  bundle: true, format: 'iife', write: false, logLevel: 'silent',
})
const PAGE = '<!doctype html><meta charset="utf-8"><body style="margin:0"><div id="v" style="width:512px;height:512px;position:relative"></div><script src="v.js"></script>'
const server = http.createServer((req, res) => {
  const body = req.url === '/v.js' ? bundle.outputFiles[0].contents : PAGE
  res.writeHead(200, { 'content-type': req.url === '/v.js' ? 'text/javascript' : 'text/html', 'content-security-policy': TAB_CSP })
  res.end(body)
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const url = `http://127.0.0.1:${server.address().port}/`

const base = fs.readFileSync(path.join(REPO, 'tests/data/mannequin.glb'))
const models = [['still model', base], ['rigged model', rigged(base)]]
for (const p of process.argv.slice(2)) models.push([path.basename(path.dirname(p)) + '/' + path.basename(p), fs.readFileSync(p)])

const profile = path.join(REPO, '.evani/tmp/texture-bug/chrome-profile-test')
fs.rmSync(profile, { recursive: true, force: true })
fs.mkdirSync(profile, { recursive: true })
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
  viewport: { width: 512, height: 512 },
})
let failed = false
try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  await page.goto(url, { waitUntil: 'load' })
  await page.evaluate(() => { window.viewer = new window.Viewer(document.getElementById('v')) })
  // The page really is as strict as the tab: fetching a blob: address must fail here.
  const blocked = await page.evaluate(async () => {
    const u = URL.createObjectURL(new Blob(['x']))
    try { await fetch(u); return false } catch { return true }
  })
  assert.equal(blocked, true, "the test page should block fetch() like the tab's frame")
  console.log('ok   test page blocks fetch() like the Evani tab')
  for (const [name, buf] of models) {
    try {
      const r = await page.evaluate(async (b64) => {
        const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
        const stats = await window.viewer.loadArrayBuffer(bytes.buffer)
        const maps = []
        window.viewer.root.traverse((o) => {
          if (!o.isMesh) return
          const m = o.material
          maps.push({ skinned: !!o.isSkinnedMesh, w: m.map && m.map.image ? m.map.image.width : 0 })
        })
        if (window.viewer.clips.length) window.viewer.play(window.viewer.clips[0].name)
        await new Promise((r) => setTimeout(r, 400))
        // What the texture adds on screen: the same view drawn with and without the base-colour pictures.
        // With the bug the two were the same (plain white); a dark model still differs a lot from white.
        const c = document.createElement('canvas')
        c.width = 128; c.height = 128
        const g = c.getContext('2d', { willReadFrequently: true })
        const grab = () => {
          window.viewer.renderer.render(window.viewer.scene, window.viewer.camera)
          g.clearRect(0, 0, 128, 128)
          g.drawImage(window.viewer.renderer.domElement, 0, 0, 128, 128)
          return g.getImageData(0, 0, 128, 128).data
        }
        const px = grab()
        const shot = c.toDataURL()
        const mats = []
        window.viewer.root.traverse((o) => { if (o.isMesh && o.material.map) { mats.push([o.material, o.material.map]); o.material.map = null; o.material.needsUpdate = true } })
        const plain = grab()
        for (const [m, map] of mats) { m.map = map; m.needsUpdate = true }
        let sat = 0, diff = 0, n = 0
        for (let i = 0; i < px.length; i += 4) {
          if (px[i + 3] < 200 && plain[i + 3] < 200) continue
          const mx = Math.max(px[i], px[i + 1], px[i + 2]), mn = Math.min(px[i], px[i + 1], px[i + 2])
          sat += mx ? (mx - mn) / mx : 0
          diff += (Math.abs(px[i] - plain[i]) + Math.abs(px[i + 1] - plain[i + 1]) + Math.abs(px[i + 2] - plain[i + 2])) / 3
          n++
        }
        return { stats: { textured: stats.textured, clips: stats.clips }, maps, saturation: n ? sat / n : 0, change: n ? diff / n : 0, pixels: n, shot }
      }, buf.toString('base64'))
      const shots = path.join(REPO, '.evani/tmp/texture-bug/test-shots')
      fs.mkdirSync(shots, { recursive: true })
      fs.writeFileSync(path.join(shots, name.replace(/[^\w.-]+/g, '_') + '.png'), Buffer.from(r.shot.split(',')[1], 'base64'))
      assert.equal(r.stats.textured, true, 'the viewer should report a texture')
      assert.ok(r.maps.length > 0 && r.maps.every((m) => m.w > 0), `every mesh should have a decoded base-colour picture: ${JSON.stringify(r.maps)}`)
      assert.ok(r.pixels > 500 && r.change > 12, `the texture should change the model's pixels (by ${r.change.toFixed(1)} of 255 over ${r.pixels} px)`)
      if (name === 'rigged model') {
        assert.ok(r.maps.some((m) => m.skinned) && r.stats.clips.length > 0, 'the rigged copy should be skinned with a clip')
      }
      console.log(`ok   ${name}: texture ${r.maps[0].w} px, on screen ${r.change.toFixed(0)}/255 from plain, saturation ${r.saturation.toFixed(2)}${r.stats.clips.length ? `, clips ${r.stats.clips.join(' ')}` : ''}`)
    } catch (e) {
      failed = true
      console.log(`FAIL ${name}: ${e.message}`)
    }
  }
} finally {
  await ctx.close()
  server.close()
}
process.exit(failed ? 1 : 0)
