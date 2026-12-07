// A four-legged animal in the page, end to end: its own server (stand-in 3D engine, real Blender) on port 8947, a
// horse model put in its store, rigged through the HTTP API, then the page in a hidden, muted Chrome.
//   node tests/quad_ui.mjs [horse.glb]     (default: the decimated horse in tests/data/quadruped_shapes.npz)
// Checks: the rig is the quadruped one; the player lists Idle, Walk, Trot, Canter, Gallop and Jump; the Library
// drawer shows only four-legged clips (or says there are none yet and names the gaits); no page errors; the layout
// fits at 1280, 700 and 2560 px wide. Pictures go to .evani/shots/quadruped-rig/. Exits 1 on the first failure.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TMP = path.join(REPO, '.evani/tmp/quadruped-rig/ui-test')
const SHOTS = path.join(REPO, '.evani/shots/quadruped-rig')
const PY = path.join(REPO, '.venv/Scripts/python.exe')
const PORT = 8947
const API = `http://127.0.0.1:${PORT}`
const GAITS = ['Idle', 'Walk', 'Trot', 'Canter', 'Gallop', 'Jump']
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync(TMP, { recursive: true, force: true })
const project = path.join(TMP, 'projects', 'Stable')
for (const d of [project, SHOTS]) fs.mkdirSync(d, { recursive: true })
const env = {
  ...process.env, PYTHONPATH: path.join(REPO, 'backend'), PYTHONUTF8: '1', EMESH_OUTPUTS_DIR: path.join(TMP, 'out'),
  EMESH_PROJECT_ROOTS: path.join(TMP, 'projects'), EMESH_PROJECT_DIR: project, EMESH_COLOUR_MATCH: '0',
}

// the horse, put straight into the store the server will read (as if it had been made from a picture)
const seed = `
import json, shutil, sys
from pathlib import Path
import numpy as np, trimesh
from emesh import config
from emesh.jobs import JobStore
from emesh.tab_bridge import MODEL_DIR
s = config.load()
store = JobStore(s.jobs_dir, model_root=s.project_dir / MODEL_DIR)
m = store.new_model("Horse", {})
src = sys.argv[1]
if src.endswith(".glb"):
    shutil.copyfile(src, m.path / "model.glb")
else:
    z = np.load(src)
    V, F = z["horse_low_V"].astype(float), z["horse_low_F"]
    trimesh.Trimesh(np.column_stack([V[:, 0], V[:, 2], -V[:, 1]]), F, process=False).export(m.path / "model.glb")
shutil.copyfile(Path(sys.argv[2]), m.path / "input.png")
m.files["glb"] = "model.glb"
m.state = "done"
store.save(m)
print(m.id)
`
const glb = process.argv[2] || path.join(REPO, 'tests/data/quadruped_shapes.npz')
const seeded = spawnSync(PY, ['-c', seed, glb, path.join(REPO, 'tests/data/figure.png')], { cwd: REPO, env, windowsHide: true, encoding: 'utf8' })
assert.equal(seeded.status, 0, seeded.stderr)
const mid = seeded.stdout.trim().split(/\s+/).pop()

const procs = []
const stopAll = () => {
  for (const p of procs) if (p.exitCode === null) spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
}
async function until(fn, ms, what) {
  const end = Date.now() + ms
  while (Date.now() < end) {
    try { if (await fn()) return } catch (e) { /* not yet */ }
    await sleep(500)
  }
  throw new Error(`timed out waiting for ${what}`)
}
const json = async (url, opts) => (await fetch(url, { cache: 'no-store', ...opts })).json()

let ctx
let failed = false
try {
  const p = spawn(PY, ['-m', 'emesh.server', '--engine', 'mock', '--port', String(PORT)], { cwd: REPO, env, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] })
  p.stderr.on('data', (d) => { if (process.env.DEBUG) process.stderr.write(d) })
  procs.push(p)
  await until(async () => (await fetch(API + '/api/health')).ok, 60000, 'the test server')
  await until(async () => (await json(API + '/api/models')).some((m) => m.id === mid), 30000, 'the horse in the list')

  // rig through the API, as the page's button does
  const t0 = Date.now()
  await json(`${API}/api/models/${mid}/rig`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{"preset":"humanoid"}' })
  await until(async () => { const m = await json(`${API}/api/models/${mid}`); return m.state === 'done' && m.files.rigged }, 600000, 'rigging')
  const m = await json(`${API}/api/models/${mid}`)
  const rig = m.result.rig
  console.log(`rigged in ${Math.round((Date.now() - t0) / 1000)} s: kind ${rig.kind}, ${rig.joints} bones, clips ${rig.clips.join(', ')}, weights ${rig.weights}, wrong bends ${rig.wrong_bends}`)
  assert.equal(rig.kind, 'quadruped')
  assert.deepEqual([...rig.clips].sort(), [...GAITS].sort())
  assert.equal(rig.wrong_bends, 0)
  const lib = await json(API + '/api/animlib')
  assert.ok(lib.clips.every((c) => c.rig === 'biped' || c.rig === 'quadruped'), 'every clip says its skeleton')

  const profile = path.join(TMP, 'chrome-profile')
  fs.mkdirSync(profile, { recursive: true })
  ctx = await chromium.launchPersistentContext(profile, {
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
    args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
    viewport: { width: 1280, height: 800 },
  })
  const page = ctx.pages()[0] || (await ctx.newPage())
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(API + '/app/', { waitUntil: 'load' })
  await page.waitForSelector('#status.ok', { timeout: 30000 })
  await page.click(`li[data-id="${mid}"]`)
  await page.waitForFunction(() => { const c = document.querySelector('#clip'); return c && !c.hidden && c.options.length >= 6 }, null, { timeout: 120000 })
  const clips = await page.$$eval('#clip option', (o) => o.map((x) => x.value))
  console.log('player clips:', clips.join(', '))
  for (const g of GAITS) assert.ok(clips.includes(g), `player lists ${g}`)
  await page.selectOption('#clip', 'Gallop')
  await sleep(1200)
  await page.screenshot({ path: path.join(SHOTS, 'tab-horse-gallop-1280.png') })

  await page.click('#lib-open')
  await page.waitForSelector('#lib:not([hidden])')
  await page.waitForFunction(() => /animations/.test(document.querySelector('#lib-count').textContent), null, { timeout: 20000 })
  const quadReady = lib.clips.filter((c) => c.rig === 'quadruped').length
  const listText = await page.textContent('#lib-list')
  const items = await page.locator('#lib-list .lib-item').count()
  console.log(`library drawer: ${await page.textContent('#lib-count')}; ${items} items`)
  assert.equal(items, quadReady, 'the drawer lists only four-legged clips')
  if (!quadReady) assert.match(listText, /Four-legged library animations aren.t on this PC yet.*Trot, Canter, Gallop/)
  await page.screenshot({ path: path.join(SHOTS, 'tab-horse-library-1280.png') })
  for (const w of [700, 2560]) {
    await page.setViewportSize({ width: w, height: w > 1500 ? 1300 : 800 })
    await sleep(500)
    const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    assert.ok(over <= 1, `no sideways scrolling at ${w} px (${over} px over)`)
    await page.screenshot({ path: path.join(SHOTS, `tab-horse-library-${w}.png`) })
  }
  assert.deepEqual(errors, [], 'no page errors')
  console.log('quad_ui: all checks passed')
} catch (e) {
  failed = true
  console.error('quad_ui FAILED:', e.message)
} finally {
  if (ctx) await ctx.close().catch(() => {})
  stopAll()
}
process.exit(failed ? 1 : 0)
