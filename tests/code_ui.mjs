// "Convert to code" in the page, end to end: its own server (stand-in 3D engine) on port 8949, a model put in its
// store, then the page in a hidden, muted Chrome: first the local web page (HTTP), then the Evani tab's page
// behind the tab's content policy (the stand-in bridge on port 8951, requests through the file mailbox).
//   node tests/code_ui.mjs [model.glb] [--shots]   (default: tests/data/mannequin.glb; --shots also writes the
//                                                  three-width pictures to .evani/shots/emesh-code-convert/)
// Checks: a tier converts and shows live; seed 0 draws the same pixels as the saved program opened on its own;
// Re-roll changes the picture and Original brings it back; Download saves the program opening on the seed on
// show; another tier converts through the mailbox; "Send to Evani.commons" starts a packing helper that may not
// publish, shows its preview, and only the Publish click wakes it; "AI touch-up" says it uses tokens before it
// starts; no page errors; nothing overlaps or leaves the panel at 1280, 700 and 2560 px. Exits 1 on a failure.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TMP = path.join(REPO, '.evani/tmp/code-convert/ui-test')
const SHOTS = path.join(REPO, '.evani/shots/emesh-code-convert')
const PY = path.join(REPO, '.venv/Scripts/python.exe')
const PORT = 8949
const TAB_PORT = 8951
const API = `http://127.0.0.1:${PORT}`
const TAB = `http://127.0.0.1:${TAB_PORT}/`
const argv = process.argv.slice(2)
const shots = argv.includes('--shots')
const glb = argv.find((a) => !a.startsWith('--')) || path.join(REPO, 'tests/data/mannequin.glb')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync(TMP, { recursive: true, force: true })
const project = path.join(TMP, 'projects', 'Workshop')
fs.mkdirSync(project, { recursive: true })
if (shots) fs.mkdirSync(SHOTS, { recursive: true })
const env = {
  ...process.env, PYTHONPATH: path.join(REPO, 'backend'), PYTHONUTF8: '1', EMESH_OUTPUTS_DIR: path.join(TMP, 'out'),
  EMESH_PROJECT_ROOTS: path.join(TMP, 'projects'), EMESH_PROJECT_DIR: project, EMESH_COLOUR_MATCH: '0',
}

// the model, put straight into the store the server will read (as if it had been made from a picture)
const seedStore = `
import shutil, sys
from emesh import config
from emesh.jobs import JobStore
from emesh.tab_bridge import MODEL_DIR
s = config.load()
store = JobStore(s.jobs_dir, model_root=s.project_dir / MODEL_DIR)
m = store.new_model("Robot gardener", {})
shutil.copyfile(sys.argv[1], m.path / "model.glb")
shutil.copyfile(sys.argv[2], m.path / "input.png")
m.files.update(glb="model.glb", input="input.png")
m.state = "done"
store.save(m)
print(m.id)
`
const seeded = spawnSync(PY, ['-c', seedStore, glb, path.join(REPO, 'tests/data/figure.png')], { cwd: REPO, env, windowsHide: true, encoding: 'utf8' })
assert.equal(seeded.status, 0, seeded.stderr)
const mid = seeded.stdout.trim().split(/\s+/).pop()

const procs = []
const stopAll = () => {
  for (const p of procs) if (p.exitCode === null) spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
}
const start = (args) => {
  const p = spawn(PY, args, { cwd: REPO, env, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] })
  p.stderr.on('data', (d) => { if (process.env.DEBUG) process.stderr.write(d) })
  procs.push(p)
}
async function until(fn, ms, what) {
  const end = Date.now() + ms
  while (Date.now() < end) {
    try { if (await fn()) return } catch (e) { /* not yet */ }
    await sleep(400)
  }
  throw new Error(`timed out waiting for ${what}`)
}
const json = async (url, opts) => (await fetch(url, { cache: 'no-store', ...opts })).json()

// The panel on show with a program drawn in it.
const showing = (page, tier) => page.waitForFunction((t) => {
  const c = window.__emesh && window.__emesh.code
  return c && c.open && c.tier === t && c.view && !c.loading && document.querySelector('#code-card').hidden
}, tier, { timeout: 120000 })
// The preview's picture for a seed, from a fixed side and size (so two pictures can be compared).
const picture = (page, seed) => page.evaluate((seed) => {
  const v = window.__emesh ? window.__emesh.code.view : window.__view
  if (seed !== null) v.setSeed(seed)
  const canvas = v.gl.canvas
  canvas.width = canvas.height = 360
  v.draw(0.3, 0.12, 1.98)
  return canvas.toDataURL()
}, seed)

// Nothing in the panel overlaps another control, leaves the panel or is squeezed to nothing.
async function layout(page, width, name) {
  await page.setViewportSize({ width, height: width > 1500 ? 1300 : 800 })
  await sleep(600)
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(over <= 1, `no sideways scrolling at ${width} px (${over} px over)`)
  const problems = await page.evaluate(() => {
    const panel = document.querySelector('#code').getBoundingClientRect()
    const seen = (el) => !!el.offsetParent && getComputedStyle(el).visibility !== 'hidden'
    const controls = Array.from(document.querySelectorAll('#code button, #code input, #code select, #code h2, #code-info')).filter(seen)
    const out = []
    const boxes = controls.map((el) => [el, el.getBoundingClientRect()])
    for (const [el, r] of boxes) {
      const id = el.id || el.dataset.t || el.dataset.v || el.textContent.trim().slice(0, 20)
      if (r.left < panel.left - 1 || r.right > panel.right + 1 || r.top < panel.top - 1 || r.bottom > panel.bottom + 1) out.push(`${id} leaves the panel`)
      if (el.tagName !== 'SPAN' && (r.width < 18 || r.height < 14)) out.push(`${id} is squeezed to ${Math.round(r.width)} x ${Math.round(r.height)}`)
      if (el.scrollWidth > el.clientWidth + 2 && el.tagName === 'BUTTON') out.push(`${id} clips its words`)
    }
    for (let i = 0; i < boxes.length; i++) {
      for (let k = i + 1; k < boxes.length; k++) {
        const [a, ra] = boxes[i]
        const [b, rb] = boxes[k]
        if (a.contains(b) || b.contains(a)) continue
        const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left)
        const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top)
        if (w > 2 && h > 2) out.push(`${a.id || a.textContent.trim()} overlaps ${b.id || b.textContent.trim()}`)
      }
    }
    const stage = document.querySelector('#code-stage').getBoundingClientRect()
    if (stage.height < 160 || stage.width < 200) out.push(`the preview is only ${Math.round(stage.width)} x ${Math.round(stage.height)}`)
    return out
  })
  if (shots) await page.screenshot({ path: path.join(SHOTS, `${name}-${width}.png`) })
  assert.deepEqual(problems, [], `layout at ${width} px`)
}

let ctx
let failed = false
try {
  start(['-m', 'emesh.server', '--engine', 'mock', '--port', String(PORT)])
  start([path.join(REPO, 'tests/tab_harness/serve.py'), project, String(TAB_PORT)])
  await until(async () => (await fetch(API + '/api/health')).ok, 60000, 'the test server')
  await until(async () => (await json(API + '/api/models')).some((m) => m.id === mid), 30000, 'the model in the list')
  await until(async () => (await fetch(TAB)).ok, 30000, 'the tab harness')

  const profile = path.join(TMP, 'chrome-profile')
  fs.mkdirSync(profile, { recursive: true })
  ctx = await chromium.launchPersistentContext(profile, {
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true, acceptDownloads: true,
    args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
    viewport: { width: 1280, height: 800 },
  })
  const errors = []

  // ---------------------------------------------------------------- the local web page
  const page = ctx.pages()[0] || (await ctx.newPage())
  page.on('pageerror', (e) => errors.push('web page: ' + e))
  await page.goto(API + '/app/', { waitUntil: 'load' })
  await page.waitForSelector('#status.ok', { timeout: 30000 })
  await page.click(`li[data-id="${mid}"]`)
  await page.waitForFunction(() => !document.querySelector('#code-open').disabled, null, { timeout: 60000 })
  assert.equal(await page.textContent('#code-open'), 'Convert to code')
  await page.click('#code-open')
  await page.waitForSelector('#code:not([hidden])')
  assert.match(await page.textContent('#code-words'), /250 kB.*uses no tokens/)
  assert.equal(await page.isDisabled('#code-seed'), true, 'no seed to set before there is a program')
  assert.equal(await page.isDisabled('#code-commons'), true)
  assert.match(await page.getAttribute('#code-touch', 'title'), /inside Evani\.App/)
  if (shots) await page.screenshot({ path: path.join(SHOTS, 'web-1-before-1280.png') })

  await page.click('#code-go')
  await page.waitForFunction(() => /\d+%/.test(document.querySelector('#code-words').textContent), null, { timeout: 30000 })
  const t0 = Date.now()
  await showing(page, 'standard')
  const m = await json(`${API}/api/models/${mid}`)
  const done = m.result.code.standard
  console.log(`standard: converted in about ${Math.round((Date.now() - t0) / 1000)} s, ${done.bytes} bytes, ${done.parts} parts, ${done.pairs} mirrored pairs`)
  assert.ok(done.bytes <= 250000 && m.files.code_standard === 'code/standard.html')
  assert.match(await page.textContent('#code-info'), /kB · .*seed 0: the model itself/)
  assert.equal(await page.textContent('#code-open'), 'Code')

  // seed 0 is the fit itself: the same pixels as the saved program opened on its own
  const base = await picture(page, 0)
  const alone = await ctx.newPage()
  alone.on('pageerror', (e) => errors.push('program: ' + e))
  await alone.goto(`${API}/api/models/${mid}/files/code/standard.html`, { waitUntil: 'load' })
  await alone.evaluate(async () => { window.__view = await window.modelReady })
  assert.equal(await alone.isVisible('#bar'), true, 'the program has its own seed box')
  assert.equal(await picture(alone, null), base, 'the preview at seed 0 is the program itself')
  const aloneSeven = await picture(alone, 7)
  await alone.close()

  // seeds: a typed number, Re-roll and Original
  await page.fill('#code-seed', '7')
  await page.press('#code-seed', 'Enter')
  const seven = await picture(page, null)
  assert.notEqual(seven, base, 'seed 7 is another shape')
  assert.equal(seven, aloneSeven, 'seed 7 here is seed 7 in the program')
  assert.match(await page.textContent('#code-info'), /seed 7$/)
  await page.click('#code-roll')
  const rolled = await page.evaluate(() => window.__emesh.code.seed)
  assert.ok(rolled > 0 && rolled !== 7 && String(rolled) === (await page.inputValue('#code-seed')))
  assert.notEqual(await picture(page, null), base)
  if (shots) await page.screenshot({ path: path.join(SHOTS, 'web-2-seed-1280.png') })

  // Download: one file, opening on the seed on show
  const [download] = await Promise.all([page.waitForEvent('download'), page.click('#code-save')])
  assert.equal(download.suggestedFilename(), `robot-gardener-standard-seed-${rolled}.html`)
  const saved = fs.readFileSync(await download.path(), 'utf8')
  assert.ok(saved.includes(`"seed":${rolled}}`) && saved.length <= 250000 + 20)
  await page.click('#code-zero')
  assert.equal(await picture(page, null), base, 'Original is seed 0 again')

  // another tier: the same seed stays on show, both tiers are marked as made
  await page.click('#code-tier [data-t="low"]')
  assert.match(await page.textContent('#code-words'), /100 kB/)
  await page.click('#code-go')
  await showing(page, 'low')
  assert.equal(await page.locator('#code-tier .made').count(), 2)
  assert.ok((await json(`${API}/api/models/${mid}`)).sizes.code_low <= 100000)
  for (const w of [1280, 700, 2560]) await layout(page, w, 'web')
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.click('#code-close')
  assert.equal(await page.isHidden('#code'), true)
  await page.close()

  // ---------------------------------------------------------------- the Evani tab (file mailbox, tab policy)
  const tab = await ctx.newPage()
  const blocked = []
  tab.on('pageerror', (e) => errors.push('tab: ' + e))
  tab.on('console', (msg) => { if (/Content Security Policy/i.test(msg.text())) blocked.push(msg.text()) })
  await tab.goto(TAB, { waitUntil: 'load' })
  await tab.waitForFunction(() => window.__emesh && window.__emesh.state.online, null, { timeout: 40000 })
  await tab.waitForSelector(`li[data-id="${mid}"]`, { timeout: 30000 })
  await tab.click(`li[data-id="${mid}"]`)
  await tab.waitForFunction(() => document.querySelector('#code-open').textContent === 'Code', null, { timeout: 60000 })
  await tab.click('#code-open')
  await showing(tab, 'standard') // it is there already: read from the project's files and drawn
  assert.equal(await picture(tab, 0), base, 'the tab draws the same program')
  assert.deepEqual(blocked, [], 'the preview runs inside the tab policy')

  // the third tier, asked for through the mailbox
  await tab.click('#code-tier [data-t="high"]')
  await tab.click('#code-go')
  await showing(tab, 'high')
  const high = (await json(`${API}/api/models/${mid}`)).result.code.high
  console.log(`high (through the mailbox): ${high.bytes} bytes`)
  assert.ok(high.bytes <= 500000)
  await tab.click('#code-tier [data-t="standard"]')
  await showing(tab, 'standard')
  await tab.fill('#code-seed', '42')
  await tab.press('#code-seed', 'Enter')

  // Download through Evani.App's Save window
  await tab.click('#code-save')
  await tab.waitForFunction(() => window.__fakeEvani.savedText.length > 0, null, { timeout: 20000 })
  const tabSaved = await tab.evaluate(() => window.__fakeEvani.savedText[0])
  assert.equal(tabSaved.name, 'robot-gardener-standard-seed-42.html')
  assert.ok(tabSaved.text.includes('"seed":42}'))

  // Send to Evani.commons: asks first, starts a packer that may not publish, shows its preview, then your click
  assert.equal(await tab.isEnabled('#code-commons'), true)
  await tab.click('#code-commons')
  assert.match(await tab.textContent('#code-ask-words'), /Nothing is uploaded until you press Publish here yourself/)
  assert.equal(await tab.evaluate(() => window.__fakeEvani.agents.length), 0, 'no helper before the go-ahead')
  if (shots) await tab.screenshot({ path: path.join(SHOTS, 'tab-2-commons-ask-1280.png') })
  await tab.click('#code-ask-go')
  await tab.waitForFunction(() => window.__fakeEvani.agents.length === 1, null, { timeout: 20000 })
  const packer = await tab.evaluate(() => window.__fakeEvani.agents[0])
  assert.match(packer.title, /^Evani\.commons: pack Robot gardener \(standard\)$/)
  assert.equal(packer.role, 'packer')
  assert.match(packer.brief, /Do NOT call evani_publish now\. Never upload anything yourself\./)
  assert.match(packer.brief, /code\/standard\.html/)
  assert.match(packer.brief, /opening seed 42/)
  assert.equal(await tab.evaluate(() => window.__fakeEvani.runs.length), 1)
  // the saved program beside the model now opens on the seed on show, without a new fit
  await until(async () => (await json(`${API}/api/models/${mid}`)).result.code.standard.seed === 42, 20000, 'the saved seed')
  assert.match(await tab.textContent('#code-helper-words'), /packing it.*Nothing is uploaded/)
  assert.equal(await tab.isHidden('#code-publish-box'), true)
  const pack = path.join(project, 'emesh-commons', 'robot-gardener-standard')
  fs.mkdirSync(pack, { recursive: true })
  fs.copyFileSync(path.join(REPO, 'tests/data/figure.png'), path.join(pack, 'preview.png'))
  await tab.evaluate((id) => window.__fakeEvani.finish(id, 'Packed and checked.\nEMESH_RESULT {"ready":true,"folder":"emesh-commons/robot-gardener-standard","preview":"emesh-commons/robot-gardener-standard/preview.png","note":"The check passes as a scene."}'), packer.agentId)
  await tab.waitForSelector('#code-publish-box:not([hidden])')
  await tab.waitForSelector('#code-helper-preview:not([hidden])')
  assert.match(await tab.textContent('#code-helper-words'), /Ready to publish\. The check passes as a scene\./)
  assert.equal(await tab.evaluate(() => window.__fakeEvani.sent.length), 0, 'nothing is sent before the Publish click')
  for (const w of [1280, 700, 2560]) await layout(tab, w, 'tab')
  await tab.setViewportSize({ width: 1280, height: 800 })
  await tab.click('#code-publish')
  await tab.waitForFunction(() => window.__fakeEvani.sent.length === 1)
  const sent = await tab.evaluate(() => window.__fakeEvani.sent[0])
  assert.equal(sent.id, packer.agentId)
  assert.match(sent.text, /^PUBLISH: the owner pressed/)
  assert.match(sent.text, /Whose work \(his own answer\): own\./)
  assert.match(sent.text, /Who may find it \(his own choice\): public\./)
  // a helper's words are data: a result that points outside the project is not followed
  await tab.evaluate((id) => window.__fakeEvani.finish(id, 'EMESH_RESULT {"ready":true,"preview":"../../secrets.png","note":"<b>x</b>"}'), packer.agentId)
  await sleep(300)
  assert.equal(await tab.isHidden('#code-publish-box'), true)
  assert.equal(await tab.locator('#code-helper-words b').count(), 0)

  // AI touch-up: says it uses tokens before anything starts, and its copy shows beside the program
  assert.match(await tab.textContent('#code-touch'), /uses tokens/)
  await tab.click('#code-touch')
  assert.match(await tab.textContent('#code-ask-words'), /only step of Convert to code that really uses tokens/)
  assert.match(await tab.textContent('#code-ask-go'), /uses tokens/)
  await tab.click('#code-ask-no')
  assert.equal(await tab.evaluate(() => window.__fakeEvani.agents.length), 1, 'Not now starts nothing')
  await tab.click('#code-touch')
  await tab.click('#code-ask-go')
  await tab.waitForFunction(() => window.__fakeEvani.agents.length === 2, null, { timeout: 20000 })
  const toucher = await tab.evaluate(() => window.__fakeEvani.agents[1])
  assert.match(toucher.title, /^E\.Mesh: AI touch-up of Robot gardener \(standard\)$/)
  assert.match(toucher.brief, /Never change the data block/)
  assert.match(toucher.brief, /code\/standard-touchup\.html/)
  const codeDir = path.join(project, '.evani/tabs/emesh/models', mid, 'code')
  fs.copyFileSync(path.join(codeDir, 'low.html'), path.join(codeDir, 'standard-touchup.html'))
  await tab.evaluate(([id, file]) => window.__fakeEvani.finish(id, `EMESH_RESULT {"ready":true,"file":"${file}","note":"Softer shading on the back."}`),
    [toucher.agentId, `.evani/tabs/emesh/models/${mid}/code/standard-touchup.html`])
  await tab.waitForSelector('#code-variant:not([hidden])', { timeout: 20000 })
  assert.match(await tab.textContent('#code-helper-words'), /Touched up\. Softer shading on the back\./)
  await tab.click('#code-variant [data-v="touch"]')
  await tab.waitForFunction(() => /touch$/.test(window.__emesh.code.shownKey || '') && window.__emesh.code.view, null, { timeout: 30000 })
  if (shots) await tab.screenshot({ path: path.join(SHOTS, 'tab-3-touched-up-1280.png') })
  assert.deepEqual(blocked, [], 'nothing was refused by the tab policy')
  assert.deepEqual(errors, [], 'no page errors')
  console.log('code_ui: all checks passed')
} catch (e) {
  failed = true
  console.error('code_ui FAILED:', e.stack || e.message)
} finally {
  if (ctx) await ctx.close().catch(() => {})
  stopAll()
}
process.exit(failed ? 1 : 0)
