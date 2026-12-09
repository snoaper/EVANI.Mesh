// A big model in the Evani tab (tab 0.5.10): Evani.App reads at most 8 MB of a file at once, and a model that is
// still being painted is already a 40 MB model.glb on disk. Two parts:
//   1. transport-evani.js readBig() in Node, against a stand-in evani.files.read that behaves like the new Evani.App
//      (evani.files.read(path, {offset, length?, version?}) -> {size, base64, offset, length, version, done}) and like
//      an older one (the object is ignored, the whole file or an 8 MB refusal comes back).
//   2. The tab page in a hidden, muted Chrome through tests/tab_harness (serve.py + fake-evani.js): no model load while
//      the model is generating (only the busy card), the 40 MB model read in 8 MB parts once it is done, a "changed"
//      restart, the older-Evani fallbacks (whole file, .part files), and a leftover red line cleared by a good load.
//   node tests/big_model_ui.mjs      (own harness port 8971; EMESH_BIG_TEST_PORT=<port> to change it)
// Exits 1 on the first failure. Never touches the owner's server (8931), models, outputs or library.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { EvaniTransport } from '../web/src/transport-evani.js'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const MB = 1024 * 1024
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// ---- a GLB of any size: the mannequin with its binary chunk padded with zeros ----
function bigGlb(size) {
  const glb = fs.readFileSync(path.join(REPO, 'tests/data/mannequin.glb'))
  const jsonLen = glb.readUInt32LE(12)
  const json = JSON.parse(glb.subarray(20, 20 + jsonLen).toString('utf8'))
  const bin = glb.subarray(20 + jsonLen + 8, 20 + jsonLen + 8 + glb.readUInt32LE(20 + jsonLen))
  const j = Buffer.from(JSON.stringify(json))
  const jpad = Buffer.concat([j, Buffer.alloc((4 - (j.length % 4)) % 4, 0x20)])
  const binLen = Math.max(bin.length, size - 12 - 8 - jpad.length - 8) & ~3
  const head = Buffer.alloc(12)
  head.write('glTF', 0); head.writeUInt32LE(2, 4); head.writeUInt32LE(12 + 8 + jpad.length + 8 + binLen, 8)
  const chunk = (len, type) => { const c = Buffer.alloc(8); c.writeUInt32LE(len, 0); c.write(type, 4); return c }
  const body = Buffer.alloc(binLen)
  bin.copy(body)
  return Buffer.concat([head, chunk(jpad.length, 'JSON'), jpad, chunk(binLen, 'BIN\0'), body])
}
const small = fs.readFileSync(path.join(REPO, 'tests/data/mannequin.glb'))
const big = bigGlb(40 * MB)
assert.ok(big.length >= 39 * MB && big.length <= 41 * MB, `a model of about 40 MB (${big.length})`)
assert.ok(small.length < 8 * MB)

// ================= 1. readBig in Node =================
const LIMIT = 8 * MB
const reads = []
function fakeBridge(file, { legacy = false, changeOn = [], neverSettle = false, zero = false, parts = {} } = {}) {
  let version = 'v1'
  let n = 0
  return {
    files: {
      read: async (p, as) => {
        reads.push({ p, as })
        const data = p === 'model.glb' ? file : parts[p]
        if (!data) throw new Error('not found')
        if (legacy || typeof as === 'string') {
          if (data.length > LIMIT) throw new Error(`${p} is ${Math.ceil(data.length / 1024)} KB; a tab can read up to 8 MB at once`)
          return { size: data.length, base64: Buffer.from(data).toString('base64') }
        }
        n++
        if (changeOn.includes(n) || neverSettle) {
          if (as.version !== undefined) {
            const e = new Error('changed'); e.data = { reason: 'changed' }; throw e
          }
        }
        if (as.version !== undefined && as.version !== version) {
          const e = new Error('changed'); e.data = { reason: 'changed' }; throw e
        }
        const length = zero ? 0 : Math.min(as.length ?? LIMIT, LIMIT)
        const piece = data.subarray(as.offset, as.offset + length)
        return { size: data.length, base64: Buffer.from(piece).toString('base64'), offset: as.offset, length: piece.length, version, done: as.offset + piece.length >= data.length }
      },
    },
  }
}
const run = async (bridge, f) => {
  reads.length = 0
  globalThis.window = { evani: bridge }
  return new EvaniTransport().readBig(f.path, f)
}
const same = (buf, want) => assert.ok(Buffer.from(buf).equals(want), 'the bytes read are the file')

{
  // 40 MB in 8 MB parts, the first part's version on every later call
  const buf = await run(fakeBridge(big), { path: 'model.glb' })
  same(buf, big)
  const want = Math.ceil(big.length / LIMIT)
  assert.equal(reads.length, want, `${want} reads for ${big.length} bytes`)
  assert.deepEqual(reads.map((r) => r.as.offset), Array.from({ length: want }, (_, i) => i * LIMIT))
  assert.equal(reads[0].as.version, undefined)
  assert.ok(reads.slice(1).every((r) => r.as.version === 'v1'), 'later parts carry the first part\'s version')
  console.log(`ok  ${big.length} bytes read in ${want} parts`)
}
{
  // a small file is one read
  same(await run(fakeBridge(small), { path: 'model.glb' }), small)
  assert.equal(reads.length, 1)
  console.log('ok  a small file takes one read')
}
{
  // "changed" in the middle: starts again from offset 0 and ends with the whole file
  const buf = await run(fakeBridge(big, { changeOn: [3] }), { path: 'model.glb' })
  same(buf, big)
  const offsets = reads.map((r) => r.as.offset)
  assert.equal(offsets.filter((o) => o === 0).length, 2, 'the read began again from the start')
  assert.equal(reads.at(-1).as.offset, Math.floor((big.length - 1) / LIMIT) * LIMIT)
  console.log('ok  a changed file is read again from the start')
}
{
  // always changing: three tries, then "still being saved" (flagged, so the page shows no red line)
  await assert.rejects(run(fakeBridge(big, { neverSettle: true }), { path: 'model.glb' }), (e) => e.saving === true && /still being saved/.test(e.message))
  assert.equal(reads.filter((r) => r.as.offset === 0).length, 3, 'three tries')
  console.log('ok  a file that never settles: three tries, then "still being saved"')
}
{
  // an older Evani.App: the whole file comes back with no length
  same(await run(fakeBridge(small, { legacy: true }), { path: 'model.glb' }), small)
  assert.equal(reads.length, 1)
  console.log('ok  older Evani.App, whole file')
}
{
  // an older Evani.App refuses 40 MB: a finished model has .part files
  const pieces = {}
  const names = []
  for (let i = 0; i * 6 * MB < big.length; i++) {
    names.push(`model.glb.part${String(i).padStart(3, '0')}`)
    pieces[names.at(-1)] = big.subarray(i * 6 * MB, (i + 1) * 6 * MB)
  }
  const f = { path: 'model.glb', parts: names }
  same(await run(fakeBridge(big, { legacy: true, parts: pieces }), f), big)
  assert.deepEqual(reads.slice(1).map((r) => r.p), names, 'the .part files, in order')
  // ... and with no .part files the refusal is the error
  await assert.rejects(run(fakeBridge(big, { legacy: true }), { path: 'model.glb', parts: ['model.glb'] }), /8 MB/)
  console.log('ok  older Evani.App, .part files (and the refusal when there are none)')
}
{
  // a zero-length answer that is not done must not loop forever
  await assert.rejects(Promise.race([run(fakeBridge(big, { zero: true }), { path: 'model.glb' }), sleep(3000).then(() => 'hung')]), /read nothing/)
  console.log('ok  a zero-length read ends instead of looping')
}

// ================= 2. the page =================
const PORT = Number(process.env.EMESH_BIG_TEST_PORT) || 8971
const TMP = path.join(REPO, '.evani/tmp/big-model-ui')
fs.rmSync(TMP, { recursive: true, force: true })
const project = path.join(TMP, 'project')
const tab = path.join(project, '.evani/tabs/emesh')
const modelDir = '.evani/tabs/emesh/models/20261208-120000-abc123'
fs.mkdirSync(path.join(project, modelDir), { recursive: true })
fs.writeFileSync(path.join(project, 'notes.txt'), 'a small file\n')
fs.writeFileSync(path.join(project, modelDir, 'model.glb'), big)
const PART = 6 * MB
const parts = []
for (let i = 0; i * PART < big.length; i++) {
  const name = `${modelDir}/model.glb.part${String(i).padStart(3, '0')}`
  fs.writeFileSync(path.join(project, name), big.subarray(i * PART, (i + 1) * PART))
  parts.push(name)
}
const MODEL_ID = '20261208-120000-abc123'
const entry = (over = {}, withParts = true) => ({
  id: MODEL_ID, name: 'Cloak hero (High)', source: 'tab:project', created: Date.now() / 1000, input: 'input.png', settings: {},
  files: { glb: { name: 'model.glb', path: `${modelDir}/model.glb`, size: big.length, parts: withParts ? parts : [`${modelDir}/model.glb`] } },
  task: 'generate', state: 'running', progress: 0.99, stage: 'Painting the model', error: null, started: Date.now() / 1000, finished: null,
  result: {}, request: null, has_model: true, queue_position: 0, ...over,
})
let models = [entry({}, false)]
const writeStatus = () => {
  const status = { server: { state: 'running', alive_at: Date.now() / 1000, port: 8931, engine: 'mock' }, project: 'project', requests: {}, models, catalog_at: 0 }
  fs.writeFileSync(path.join(tab, 'status.json.tmp'), JSON.stringify(status))
  // Windows refuses the rename while the harness server has the file open: the next beat (1 s) tries again.
  for (let i = 0; i < 20; i++) {
    try { fs.renameSync(path.join(tab, 'status.json.tmp'), path.join(tab, 'status.json')); return } catch { /* busy */ }
  }
}
writeStatus()
const beat = setInterval(writeStatus, 1000)

const procs = []
const stopAll = () => {
  clearInterval(beat)
  for (const p of procs) if (p.exitCode === null) spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
}
process.on('exit', stopAll)
const serve = spawn(path.join(REPO, '.venv/Scripts/python.exe'), [path.join(REPO, 'tests/tab_harness/serve.py'), project, String(PORT)],
  { cwd: REPO, windowsHide: true, stdio: 'ignore' })
procs.push(serve)
for (let i = 0; i < 50; i++) {
  try { await fetch(`http://127.0.0.1:${PORT}/fake-evani.js`); break } catch { await sleep(200) }
}

const profile = path.join(TMP, 'chrome-profile')
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
  viewport: { width: 1280, height: 800 },
})
const bigReads = (page) => page.evaluate(() => window.__fakeEvani.reads.filter((r) => /model\.glb/.test(r.path)))
const msgOf = (page) => page.evaluate(() => ({ text: document.querySelector('#msg').textContent, bad: document.querySelector('#msg').classList.contains('bad') }))
const loaded = (page) => page.waitForFunction(() => window.__emesh.state.loadedKey, null, { timeout: 60000 })
async function open(query = '') {
  const page = await ctx.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(`http://127.0.0.1:${PORT}/${query}`, { waitUntil: 'load' })
  await page.waitForFunction(() => window.__emesh && window.__emesh.state.online && window.__emesh.state.models.length, null, { timeout: 30000 })
  return { page, errors }
}
try {
  // generating (99% painted): only the busy card, the 40 MB file is not read, no red line
  {
    models = [entry({}, false)]; writeStatus()
    const { page, errors } = await open()
    await sleep(4500) // three looks of the page at the file
    assert.equal((await bigReads(page)).length, 0, 'the model file is not read while it is generating')
    assert.equal(await page.evaluate(() => document.querySelector('#busy').hidden), false, 'the busy card shows')
    assert.equal(await page.evaluate(() => window.__emesh.state.loadedKey), null)
    assert.deepEqual(await msgOf(page), { text: '', bad: false }, 'no red line while generating')
    // done: it loads, in parts of at most 8 MB
    models = [entry({ state: 'done', progress: 1, stage: 'Done', finished: Date.now() / 1000 }, true)]; writeStatus()
    await loaded(page)
    const r = await bigReads(page)
    assert.equal(r.length, Math.ceil(big.length / LIMIT), 'the 40 MB model is read in 8 MB parts')
    assert.ok(r.every((x) => typeof x.as === 'object'), 'with the object form of read')
    assert.ok(r.slice(1).every((x) => x.as.version), 'later parts carry the version')
    assert.deepEqual(await msgOf(page), { text: '', bad: false })
    assert.equal(await page.evaluate(() => document.querySelector('#busy').hidden), true)
    assert.deepEqual(errors, [])
    console.log('ok  page: not read while generating; read in 8 MB parts when done')
    await page.close()
  }
  // a rig run on a finished model still shows it (it is not "generate"); a 'changed' part restarts the read, silently
  {
    models = [entry({ state: 'done', progress: 1, finished: Date.now() / 1000 }, true)]; writeStatus()
    const { page } = await open('?changed=1')
    await loaded(page)
    const r = await bigReads(page)
    assert.equal(r.filter((x) => x.as.offset === 0).length, 2, 'the read began again after "changed"')
    assert.deepEqual(await msgOf(page), { text: '', bad: false })
    console.log('ok  page: a changed file is read again, no line shown')
    await page.close()
  }
  // a file that keeps changing: a plain line (not red), tried again at the next look, gone once it loads
  {
    models = [entry({ state: 'done', progress: 1, finished: Date.now() / 1000 }, true)]; writeStatus()
    const { page } = await open('?changed=999')
    await page.waitForFunction(() => /still being saved/.test(document.querySelector('#msg').textContent), null, { timeout: 30000 })
    assert.equal((await msgOf(page)).bad, false, 'the "still being saved" line is not red')
    assert.equal(await page.evaluate(() => window.__emesh.state.loadedKey), null)
    await page.evaluate(() => window.__fakeEvani.changedLeft(0))
    await loaded(page)
    assert.deepEqual(await msgOf(page), { text: '', bad: false }, 'the line is gone after a good load')
    console.log('ok  page: "still being saved" is not red and clears once the model shows')
    await page.close()
  }
  // an older Evani.App: a finished 40 MB model is read from its .part files
  {
    models = [entry({ state: 'done', progress: 1, finished: Date.now() / 1000 }, true)]; writeStatus()
    const { page } = await open('?legacy=1')
    await loaded(page)
    const r = await bigReads(page)
    assert.ok(r.some((x) => /\.part000$/.test(x.path)) && r.some((x) => /\.part00[5-6]$/.test(x.path)), 'the .part files were read')
    assert.deepEqual(await msgOf(page), { text: '', bad: false })
    console.log('ok  page: older Evani.App, finished model from .part files')
    await page.close()
  }
  // an older Evani.App with a running rig on a 40 MB model that has no .part files: the real refusal shows in red;
  // once the model is finished (has .part files) it shows and the red line is cleared
  {
    models = [entry({ task: 'rig', state: 'running', progress: 0.5 }, false)]; writeStatus()
    const { page } = await open('?legacy=1')
    await page.waitForFunction(() => /Could not show the model/.test(document.querySelector('#msg').textContent), null, { timeout: 30000 })
    assert.equal((await msgOf(page)).bad, true, 'a real refusal is still a red line')
    models = [entry({ task: 'rig', state: 'done', progress: 1, finished: Date.now() / 1000 }, true)]; writeStatus()
    await loaded(page)
    assert.deepEqual(await msgOf(page), { text: '', bad: false }, 'the red line is cleared after a good load')
    console.log('ok  page: the red line is cleared after a good load')
    await page.close()
  }
  // an older Evani.App, a small model: the whole file in one read
  {
    const smallDir = '.evani/tabs/emesh/models/20261208-130000-def456'
    fs.mkdirSync(path.join(project, smallDir), { recursive: true })
    fs.writeFileSync(path.join(project, smallDir, 'model.glb'), small)
    models = [entry({ id: '20261208-130000-def456', state: 'done', progress: 1, finished: Date.now() / 1000,
      files: { glb: { name: 'model.glb', path: `${smallDir}/model.glb`, size: small.length, parts: [`${smallDir}/model.glb`] } } })]
    writeStatus()
    const { page } = await open('?legacy=1')
    await loaded(page)
    assert.equal((await bigReads(page)).length, 1)
    assert.deepEqual(await msgOf(page), { text: '', bad: false })
    console.log('ok  page: older Evani.App, small model in one read')
    await page.close()
  }
  console.log('big_model_ui: all checks passed')
} catch (e) {
  console.error('FAILED:', e && e.stack || e)
  process.exitCode = 1
} finally {
  await ctx.close()
  stopAll()
}
