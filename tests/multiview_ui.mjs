// Several pictures of one object, on the page and in the Evani tab, end to end with the stand-in engine.
//   node tests/multiview_ui.mjs            (no graphics card; its own servers on ports 8933 and 8944)
// Web page: choosing three files at once makes one main picture and two "other angles"; thumbnails can be
// removed and added (up to 4 in all, then the Add tile goes); Make 3D model sends them together and the model
// says "3 pictures". Evani tab (stand-in bridge, the tab's own security policy): Add angle, then a picture in the
// list, adds it; the request goes through the project-file mailbox and the model is made from 2 pictures.
// Layout is checked at 1280, 700 and 2560 px wide (no sideways scrolling, thumbnails not squeezed), and pictures
// are saved in .evani/shots/ship-quality/. Exits 1 on the first failure.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TMP = path.join(REPO, '.evani/tmp/ship-quality/ui-test')
const SHOTS = path.join(REPO, '.evani/shots/ship-quality')
const PY = path.join(REPO, '.venv/Scripts/python.exe')
const API = 'http://127.0.0.1:8933'
const TAB = 'http://127.0.0.1:8944/'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync(TMP, { recursive: true, force: true })
const pics = path.join(TMP, 'pics')
const project = path.join(TMP, 'projects', 'Shipyard')
for (const d of [pics, path.join(project, 'generated-images'), path.join(project, '.evani/tabs/emesh/requests'), SHOTS]) fs.mkdirSync(d, { recursive: true })
const figure = path.join(REPO, 'tests/data/figure.png')
for (const n of ['front', 'side', 'top', 'back']) fs.copyFileSync(figure, path.join(pics, `${n}.png`))
for (const n of ['ship-front', 'ship-side', 'ship-top']) fs.copyFileSync(figure, path.join(project, 'generated-images', `${n}.png`))

const env = {
  ...process.env, PYTHONPATH: path.join(REPO, 'backend'), PYTHONUTF8: '1', EMESH_MOCK_DELAY: '0.15',
  EMESH_OUTPUTS_DIR: path.join(TMP, 'out'), EMESH_PROJECT_ROOTS: path.join(TMP, 'projects'), EMESH_COLOUR_MATCH: '0',
  EMESH_PROJECT_DIR: project,
}
const procs = []
const start = (args) => {
  const p = spawn(PY, args, { cwd: REPO, env, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] })
  p.stderr.on('data', (d) => { if (process.env.DEBUG) process.stderr.write(d) })
  procs.push(p)
  return p
}
const stopAll = () => {
  for (const p of procs) {
    if (p.exitCode === null) spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
  }
}
async function until(fn, ms = 30000, what = 'condition') {
  const end = Date.now() + ms
  while (Date.now() < end) {
    try { if (await fn()) return } catch (e) { /* not yet */ }
    await sleep(200)
  }
  throw new Error(`timed out waiting for ${what}`)
}
const json = async (url) => (await fetch(url, { cache: 'no-store' })).json()

let ctx
let failed = false
try {
  start(['-m', 'emesh.server', '--engine', 'mock', '--port', '8933'])
  start([path.join(REPO, 'tests/tab_harness/serve.py'), project, '8944'])
  await until(async () => (await fetch(API + '/api/health')).ok, 30000, 'the stand-in server')
  await until(async () => (await fetch(TAB)).ok, 30000, 'the tab harness')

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

  // ---------------------------------------------------------------- web page
  await page.goto(API + '/app/', { waitUntil: 'load' })
  await page.waitForSelector('#status.ok', { timeout: 20000 })
  assert.equal(await page.isHidden('#views'), true, 'no other-angles row before a picture is chosen')
  await page.setInputFiles('#file', ['front', 'side', 'top'].map((n) => path.join(pics, `${n}.png`)))
  await page.waitForSelector('#views:not([hidden])')
  assert.equal(await page.locator('#views-row .view').count(), 2, 'two other angles')
  assert.equal(await page.textContent('#views-count'), '3 of 4')
  assert.match(await page.textContent('#selected-name'), /front\.png/)
  assert.match(await page.textContent('#views-hint'), /same|one object/i)
  await page.screenshot({ path: path.join(SHOTS, 'page-multi-1280.png') })

  await page.click('#views-row .view-x')
  assert.equal(await page.locator('#views-row .view').count(), 1, 'removed one')
  assert.equal(await page.textContent('#views-count'), '2 of 4')
  await page.setInputFiles('#view-file', [path.join(pics, 'top.png')]) // already chosen: refused, not doubled
  assert.equal(await page.locator('#views-row .view').count(), 1, 'a picture already chosen is not added twice')
  await page.setInputFiles('#view-file', [path.join(pics, 'side.png'), path.join(pics, 'back.png')])
  assert.equal(await page.locator('#views-row .view').count(), 3)
  assert.equal(await page.locator('#views-row .view-add').count(), 0, 'no Add tile at 4 pictures')
  assert.equal(await page.textContent('#views-count'), '4 of 4')
  await page.click('#views-row .view-x >> nth=2')
  assert.equal(await page.locator('#views-row .view-add').count(), 1, 'Add tile back at 3 pictures')

  for (const [w, h] of [[700, 800], [2560, 1300], [1280, 800]]) {
    await page.setViewportSize({ width: w, height: h })
    await sleep(150)
    const m = await page.evaluate(() => ({
      over: document.documentElement.scrollWidth - window.innerWidth,
      cells: Array.from(document.querySelectorAll('#views-row > *')).map((e) => Math.round(e.getBoundingClientRect().width)),
      row: Math.round(document.querySelector('#views-row').getBoundingClientRect().width),
      box: Math.round(document.querySelector('.create').getBoundingClientRect().width),
    }))
    assert.ok(m.over <= 1, `${w}px: page scrolls sideways by ${m.over}px`)
    assert.ok(m.cells.every((c) => c >= 40), `${w}px: thumbnails squeezed ${m.cells}`)
    assert.ok(m.row <= m.box, `${w}px: row wider than its panel`)
    await page.locator('.create').screenshot({ path: path.join(SHOTS, `page-multi-panel-${w}.png`) })
    await page.screenshot({ path: path.join(SHOTS, `page-multi-${w}.png`) })
  }

  await page.click('#go')
  let made
  await until(async () => {
    const all = await json(API + '/api/models')
    made = all.find((x) => x.name === 'front' && x.settings.views === 3)
    return made && made.state === 'done'
  }, 40000, 'the 3-picture model')
  assert.ok(made.urls.view2 && made.urls.view3, 'both other angles kept with the model')
  await page.waitForFunction(() => /3 pictures/.test(document.querySelector('#hist .item .s')?.textContent || ''), null, { timeout: 15000 })
  await page.screenshot({ path: path.join(SHOTS, 'page-multi-made-1280.png') })

  // a single picture still works as before
  await page.click('#views-row .view-x')
  await page.click('#views-row .view-x')
  await page.click('#go')
  await until(async () => (await json(API + '/api/models')).some((x) => x.name === 'front' && !x.settings.views && x.state === 'done'), 40000, 'the 1-picture model')

  // ---------------------------------------------------------------- Evani tab (project-file mailbox)
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto(TAB, { waitUntil: 'load' })
  await page.waitForSelector('#app:not([hidden])', { timeout: 30000 })
  await page.waitForSelector('#status.ok', { timeout: 30000 })
  await page.waitForSelector('.pic[data-path="generated-images/ship-front.png"] img[src^="data:"]', { timeout: 20000 })
  await page.click('.pic[data-path="generated-images/ship-front.png"]')
  await page.waitForSelector('#views:not([hidden])')
  await page.click('#views-row .view-add')
  assert.match(await page.textContent('#views-hint'), /pick another picture/i)
  assert.equal(await page.locator('#views-row .view-add.armed').count(), 1)
  await page.click('.pic[data-path="generated-images/ship-side.png"]')
  assert.equal(await page.locator('#views-row .view').count(), 1, 'the second picture became another angle')
  assert.match(await page.textContent('#selected-name'), /ship-front/, 'the main picture stays')
  await page.screenshot({ path: path.join(SHOTS, 'tab-multi-1280.png') })
  await page.click('#go')
  await until(async () => (await json(API + '/api/models')).some((x) => x.name === 'ship-front' && x.settings.views === 2 && x.state === 'done'), 60000, 'the tab 2-picture model')
  const left = fs.readdirSync(path.join(project, '.evani/tabs/emesh/requests'))
  assert.deepEqual(left, [], 'the mailbox is empty again')
  assert.deepEqual(errors, [], 'no page errors')
  console.log('multiview_ui: all checks passed; pictures in .evani/shots/ship-quality/')
} catch (e) {
  failed = true
  console.error('multiview_ui FAILED:', e.message)
} finally {
  if (ctx) await ctx.close()
  stopAll()
}
process.exit(failed ? 1 : 0)
