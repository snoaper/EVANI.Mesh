// Start and Stop E.Mesh from the tab, end to end: the tab page in a hidden, muted Chrome behind the tab's content
// policy, with a stand-in for Evani.App's launcher hook that runs the real `emesh.cmd ctl <verb>` (the test's own
// port 8953 and the stand-in engine; the owner's server on 8931 is never touched).
//   node tests/server_control_ui.mjs [--shots [--shots-dir=<sub folder>]]   (--shots writes the pictures to .evani/shots/emesh-server-control/)
// Checks: stopped shows the big centred Start; Start goes starting -> running with no command typed; a second
// start is refused as already running; Stop sits beside the pill while it runs and stops at once (process gone,
// port free) back to Start with "E.Mesh stopped."; a crash shows Start with "stopped unexpectedly"; without the
// hook, Stop still works through the tab's mailbox and Start says how to start by hand; the install screens; the
// pill stays short; nothing overlaps or is clipped at 1280, 700, 2560, 428 and 360 px; in the narrow tab (600 px and less) the card sits
// right under the top bar, in view, and the picture panel stays above the viewer while the server runs; a refused Stop shows
// its words inside the card (on top, in view at 360, 700 and 1280 px) and they clear once the next Stop is answered. Exits 1 on a failure.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TMP = path.join(REPO, '.evani/tmp/emesh-server-control/ui-test')
const SHOTS = path.join(REPO, '.evani/shots/emesh-server-control', process.argv.find((a) => a.startsWith('--shots-dir='))?.slice(12) || '')
const PY = path.join(REPO, '.venv/Scripts/python.exe')
const PORT = 8953
const TAB_PORT = 8954
const TAB = `http://127.0.0.1:${TAB_PORT}/`
const shots = process.argv.includes('--shots')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync(TMP, { recursive: true, force: true })
const project = path.join(TMP, 'projects', 'Workshop')
fs.mkdirSync(path.join(project, 'generated-images'), { recursive: true })
fs.copyFileSync(path.join(REPO, 'tests/data/figure.png'), path.join(project, 'generated-images/robot.png'))
fs.writeFileSync(path.join(project, 'notes.txt'), 'a small file the tab copies to send its requests\n')
if (shots) fs.mkdirSync(SHOTS, { recursive: true })
const env = {
  ...process.env, PYTHONPATH: path.join(REPO, 'backend'), PYTHONUTF8: '1', EMESH_OUTPUTS_DIR: path.join(TMP, 'out'),
  EMESH_PROJECT_ROOTS: path.join(TMP, 'projects'), EMESH_PROJECT_DIR: project, EMESH_COLOUR_MATCH: '0',
  EMESH_HARNESS_SERVICE_ARGS: `--port ${PORT} --engine mock`,
}
const ctl = (...args) => {
  const r = spawnSync(PY, [path.join(REPO, 'backend/emesh/launcher.py'), ...args, '--port', String(PORT)], { cwd: REPO, env, windowsHide: true, encoding: 'utf8' })
  return JSON.parse(r.stdout.trim().split('\n').pop())
}
const alive = (pid) => {
  const r = spawnSync('tasklist', ['/FI', `PID eq ${pid}`, '/NH'], { windowsHide: true, encoding: 'utf8' })
  return new RegExp(`\\b${pid}\\b`).test(r.stdout)
}
const portOpen = async () => {
  try { await fetch(`http://127.0.0.1:${PORT}/api/health`, { signal: AbortSignal.timeout(1500) }); return true } catch { return false }
}

const procs = []
const stopAll = () => {
  try { ctl('stop') } catch { /* nothing to stop */ }
  for (const p of procs) if (p.exitCode === null) spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
}

async function layout(page, width, name) {
  await page.setViewportSize({ width, height: width > 1500 ? 1300 : 800 })
  await sleep(500)
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(over <= 1, `no sideways scrolling at ${width} px (${over} px over)`)
  const problems = await page.evaluate(() => {
    const out = []
    const seen = (el) => !!el && !el.hidden && !!el.offsetParent && getComputedStyle(el).visibility !== 'hidden'
    const srv = document.querySelector('#srv')
    const top = document.querySelector('.top').getBoundingClientRect()
    const pill = document.querySelector('#status').getBoundingClientRect()
    const stop = document.querySelector('#srv-stop')
    if (pill.right > top.right + 1 || pill.width < 60) out.push(`the pill is ${Math.round(pill.width)} px wide or leaves the bar`)
    if (seen(stop)) {
      const r = stop.getBoundingClientRect()
      if (r.right > top.right + 1) out.push('Stop leaves the top bar')
      if (Math.min(r.right, pill.right) - Math.max(r.left, pill.left) > 1) out.push('Stop overlaps the pill')
      if (stop.scrollWidth > stop.clientWidth + 2) out.push('Stop clips its words')
    }
    const text = document.querySelector('#status-text')
    if (text.scrollWidth > text.clientWidth + 2) out.push(`the pill cuts its words: ${text.textContent}`)
    if (seen(srv)) {
      const box = srv.getBoundingClientRect()
      const stage = document.querySelector('.stage').getBoundingClientRect()
      if (Math.abs(box.left - stage.left) > 2 || Math.abs(box.width - stage.width) > 2) out.push('the card does not cover the work area')
      if (box.height < 200) out.push(`the card area is only ${Math.round(box.height)} px high`)
      if (window.innerWidth <= 600) {
        if (box.top - top.bottom > 24) out.push(`the card starts ${Math.round(box.top - top.bottom)} px below the top bar`)
        const go = document.querySelector('#srv-go')
        if (seen(go) && go.getBoundingClientRect().bottom > window.innerHeight) out.push('the button is below the fold')
        if (box.bottom > document.querySelector('.create').getBoundingClientRect().top + 1) out.push('the card is not above the picture panel')
      }
      const parts = Array.from(srv.querySelectorAll('h2, p, button, .bar, .srv-spin')).filter(seen)
      const boxes = parts.map((el) => [el, el.getBoundingClientRect()])
      for (const [el, r] of boxes) {
        const id = el.id || el.tagName
        if (r.left < box.left - 1 || r.right > box.right + 1) out.push(`${id} leaves the card`)
        if (el.tagName === 'BUTTON' && el.scrollWidth > el.clientWidth + 2) out.push(`${id} clips its words`)
      }
      for (let i = 0; i < boxes.length; i++) {
        for (let k = i + 1; k < boxes.length; k++) {
          const [a, ra] = boxes[i]
          const [b, rb] = boxes[k]
          const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left)
          const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top)
          if (w > 2 && h > 2) out.push(`${a.id || a.tagName} overlaps ${b.id || b.tagName}`)
        }
      }
      const go = document.querySelector('#srv-go')
      if (seen(go)) {
        const r = go.getBoundingClientRect()
        const mid = (r.left + r.right) / 2
        if (Math.abs(mid - (box.left + box.right) / 2) > 4) out.push('the button is not centred')
        if (r.height < 40 || r.width < 180) out.push(`the button is small: ${Math.round(r.width)} x ${Math.round(r.height)}`)
      }
    }
    return out
  })
  if (shots) await page.screenshot({ path: path.join(SHOTS, `${name}-${width}.png`) })
  assert.deepEqual(problems, [], `${name} layout at ${width} px`)
}
const allWidths = async (page, name) => {
  for (const w of [1280, 700, 2560, 428, 360]) await layout(page, w, name)
  await page.setViewportSize({ width: 1280, height: 800 })
}
const state = (page) => page.evaluate(() => document.querySelector('#srv').hidden ? 'running-ui' : document.querySelector('#srv').dataset.state)
const pill = (page) => page.textContent('#status-text')
const log = (...a) => console.log('ok -', ...a)

let ctx
let page
let failed = false
try {
  const harness = spawn(PY, [path.join(REPO, 'tests/tab_harness/serve.py'), project, String(TAB_PORT)], { cwd: REPO, env, windowsHide: true, stdio: 'ignore' })
  procs.push(harness)
  for (let i = 0; i < 60; i++) { try { if ((await fetch(TAB)).ok) break } catch { await sleep(300) } }
  assert.equal(ctl('status').state, 'stopped')

  const profile = path.join(TMP, 'chrome-profile')
  fs.mkdirSync(profile, { recursive: true })
  ctx = await chromium.launchPersistentContext(profile, {
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
    args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
    viewport: { width: 1280, height: 800 },
  })
  const errors = []
  page = ctx.pages()[0] || (await ctx.newPage())
  page.on('pageerror', (e) => errors.push(String(e)))

  // ---------------------------------------------------------------- stopped -> starting -> running
  await page.goto(TAB + '?service=real', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'stopped' && !document.querySelector('#srv').hidden, null, { timeout: 30000 })
  assert.equal(await page.textContent('#srv-go'), 'Start E.Mesh')
  assert.equal(await page.isDisabled('#srv-go'), false)
  assert.equal(await page.isHidden('#srv-stop'), true, 'no Stop while stopped')
  assert.equal(await pill(page), 'Stopped')
  await allWidths(page, '1-stopped')
  log('stopped: big centred Start, pill "Stopped", no Stop')

  await page.click('#srv-go')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'starting', null, { timeout: 5000 })
  assert.equal(await pill(page), 'Starting…')
  assert.equal(await page.isVisible('#srv-stop'), true, 'Stop shows while starting')
  if (shots) for (const w of [1280, 700, 2560, 428, 360]) await layout(page, w, '2-starting')
  await page.setViewportSize({ width: 1280, height: 800 })
  log('Start pressed: starting, with Stop beside the pill')
  const t0 = Date.now()
  await page.waitForFunction(() => document.querySelector('#srv').hidden && document.querySelector('#status').classList.contains('ok'), null, { timeout: 90000 })
  assert.equal(await pill(page), 'Running')
  assert.equal(await page.isVisible('#srv-stop'), true)
  await allWidths(page, '3-running')
  await page.setViewportSize({ width: 428, height: 800 })
  await sleep(300)
  assert.equal(await page.evaluate(() => document.querySelector('.create').getBoundingClientRect().top < document.querySelector('.stage').getBoundingClientRect().top), true, 'running at 428 px: the picture panel stays above the viewer')
  await page.setViewportSize({ width: 1280, height: 800 })
  const running = ctl('status')
  assert.equal(running.state, 'running')
  log(`running after ${((Date.now() - t0) / 1000).toFixed(1)} s, server PID ${running.pid}`)

  // ---------------------------------------------------------------- a second start is refused
  const again = await (await fetch(TAB + 'service/start', { method: 'POST', body: '{}' })).json()
  assert.equal(again.already, true)
  assert.equal(again.pid, running.pid)
  log('a second Start finds the running server and starts nothing')

  // ---------------------------------------------------------------- Stop: at once, no question
  let dialogs = 0
  page.on('dialog', (d) => { dialogs++; d.dismiss() })
  const t1 = Date.now()
  await page.click('#srv-stop')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'stopped' && !document.querySelector('#srv').hidden, null, { timeout: 15000 })
  const stopSecs = (Date.now() - t1) / 1000
  assert.equal(dialogs, 0, 'no "are you sure?"')
  assert.equal(await page.textContent('#srv-note'), 'E.Mesh stopped.')
  assert.equal(await page.isHidden('#srv-stop'), true)
  assert.equal(alive(running.pid), false, 'the server process is gone')
  assert.equal(await portOpen(), false, 'the port is free')
  await sleep(4000) // the server's last heartbeat is still fresh for a few seconds: it must not bring "Running" back
  assert.equal(await state(page), 'stopped', 'still stopped once the last heartbeat is read again')
  assert.equal(await pill(page), 'Stopped')
  if (shots) await layout(page, 1280, '4-stopped-after-stop')
  log(`Stop: back to Start with "E.Mesh stopped." in ${stopSecs.toFixed(1)} s; process gone, port free`)

  // ---------------------------------------------------------------- a crash
  await page.click('#srv-go')
  await page.waitForFunction(() => document.querySelector('#srv').hidden, null, { timeout: 90000 })
  let at = ctl('status')
  for (let i = 0; i < 40 && at.state !== 'running'; i++) { await sleep(250); at = ctl('status') } // "starting" names the shim, not the server
  assert.equal(at.state, 'running')
  const pid2 = at.pid
  spawnSync('taskkill', ['/PID', String(pid2), '/F'], { windowsHide: true, stdio: 'ignore' }) // not the tab's Stop
  const t2 = Date.now()
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'stopped' && !document.querySelector('#srv').hidden, null, { timeout: 20000 })
  assert.equal(await page.textContent('#srv-note'), 'E.Mesh stopped unexpectedly.')
  if (shots) await layout(page, 1280, '5-crashed')
  log(`crash: Start again with "E.Mesh stopped unexpectedly." after ${((Date.now() - t2) / 1000).toFixed(1)} s`)

  // ---------------------------------------------------------------- an Evani.App without the hook
  const started = ctl('start', '--engine', 'mock', '--wait', '60')
  assert.equal(started.state, 'running')
  await page.goto(TAB, { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').hidden && document.querySelector('#status').classList.contains('ok'), null, { timeout: 30000 })
  assert.equal(await page.isVisible('#srv-stop'), true, 'Stop shows for a server started by hand')
  await page.click('#srv-stop')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'stopped' && !document.querySelector('#srv').hidden, null, { timeout: 20000 })
  assert.equal(await page.textContent('#srv-note'), 'E.Mesh stopped.')
  for (let i = 0; i < 40 && alive(started.pid); i++) await sleep(150)
  assert.equal(alive(started.pid), false, 'the server ended itself')
  assert.equal(await portOpen(), false)
  assert.equal(ctl('status').last, 'stopped')
  assert.equal(await page.isDisabled('#srv-go'), true, 'no Start without the hook')
  assert.match(await page.textContent('#srv-hint'), /next Evani\.App update.*emesh\.cmd/)
  if (shots) await layout(page, 1280, '6-no-hook')
  log('without the hook: Stop works through the mailbox; Start says how to start by hand')

  // ---------------------------------------------------------------- the install screens
  await page.goto(TAB + '?service=not-installed', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'not-installed', null, { timeout: 20000 })
  assert.equal(await page.textContent('#srv-go'), 'Install E.Mesh')
  assert.match(await page.textContent('#srv-small'), /30 GB to download/)
  assert.equal(await pill(page), 'Not installed')
  await allWidths(page, '7-not-installed')
  await page.click('#srv-go')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'installing', null, { timeout: 10000 })
  assert.equal(await pill(page), 'Installing 42%')
  assert.match(await page.textContent('#srv-text'), /Step 5 of 7: Downloading the model weights/)
  assert.equal(await page.isVisible('#srv-stop'), true, 'Stop ends an install too')
  assert.equal(await page.textContent('#srv-stop'), 'Stop install')
  await allWidths(page, '8-installing')
  log('install: Install E.Mesh with its size, then the progress bar and step, with Stop install beside the pill')

  // ---------------------------------------------------------------- Stop during an install
  await page.goto(TAB + '?service=installing', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'installing', null, { timeout: 20000 })
  // Playwright's own evaluate counts as a user gesture (5 s of activation), so the calls run from a timer after that.
  await page.evaluate(() => {
    window.__api = null
    setTimeout(async () => {
      const svc = window.evani.service
      const refused = {}
      for (const verb of ['start', 'stop', 'install']) refused[verb] = await svc[verb]().then(() => 'answered', (e) => e.code) // no click now
      window.__api = { frozen: Object.isFrozen(svc), verbs: Object.keys(svc).sort(), refused, status: await svc.status() }
    }, 6000)
  })
  await page.waitForFunction(() => window.__api, null, { timeout: 15000 })
  const api = await page.evaluate(() => window.__api)
  assert.equal(api.frozen, true)
  assert.deepEqual(api.verbs, ['install', 'start', 'status', 'stop'])
  assert.deepEqual(api.refused, { start: -32007, stop: -32007, install: -32007 }, 'start, stop and install need a real click')
  assert.equal(api.status.state, 'installing') // status needs none
  await page.click('#srv-stop')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'install-failed', null, { timeout: 15000 })
  assert.match(await page.textContent('#srv-text'), /The install was stopped/)
  assert.equal(await page.textContent('#srv-go'), 'Try again')
  assert.equal(await page.isHidden('#srv-stop'), true)
  log('Stop install ends the install: the card says so and offers Try again')

  // ---------------------------------------------------------------- Evani.App's installer is still getting ready
  await page.goto(TAB + '?service=getting-ready', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'not-installed', null, { timeout: 20000 })
  await page.click('#srv-go')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'installing', null, { timeout: 10000 })
  assert.match(await page.textContent('#srv-text'), /installer ready/i) // Evani.App's own words, then the tab's once status looks again
  assert.equal(await page.isVisible('#srv-stop'), true)
  await sleep(3500) // status still says not-installed for a few looks: the tab holds "installing"
  assert.equal(await state(page), 'installing')
  await page.waitForFunction(() => /Step 5 of 7/.test(document.querySelector('#srv-text').textContent), null, { timeout: 20000 })
  await allWidths(page, '9-getting-ready')
  log('installer getting ready: installing is held until E.Mesh\'s own install shows its steps')

  // ---------------------------------------------------------------- a refused Stop while the installer is getting ready
  await page.goto(TAB + '?service=getting-ready-stop-fails', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'not-installed', null, { timeout: 20000 })
  await page.click('#srv-go')
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'installing', null, { timeout: 10000 })
  await page.click('#srv-stop') // Evani.App refuses this one (busy): it still holds the install
  await page.waitForFunction(() => window.__fakeEvani.service.some((c) => c.verb === 'stop' && c.error === -32016), null, { timeout: 10000 })
  await sleep(3500) // a few more status looks, all "not-installed": the tab must still hold the install
  assert.equal(await state(page), 'installing', 'a refused Stop leaves the install showing')
  assert.equal(await page.isVisible('#srv-stop'), true)
  assert.equal(await page.textContent('#srv-stop'), 'Stop install')
  assert.equal(await pill(page), 'Installing 0%')
  assert.equal(await page.isHidden('#srv-go'), true, 'no Install button while Evani.App holds the install')
  log('refused Stop during the installer getting ready: the install stays on screen with Stop install')
  // The refusal's words must be readable: inside the card (which covers the actions bar's #msg), at every width.
  const refusal = /E\.Mesh is busy with another request/
  assert.match(await page.textContent('#srv-hint'), refusal, 'the refusal words are in the card')
  assert.equal((await page.textContent('#msg')).trim(), '', 'nothing hidden under the card in the actions bar')
  for (const w of [360, 700, 1280]) {
    await layout(page, w, '9b-refused-stop')
    const top = await page.evaluate(() => {
      const hint = document.querySelector('#srv-hint')
      hint.scrollIntoView({ block: 'center' })
      const r = hint.getBoundingClientRect()
      const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)
      return { id: hit && (hit.id || hit.tagName), inside: !!hit && (hit === hint || hint.contains(hit)), text: hint.textContent, visible: r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= window.innerHeight }
    })
    assert.ok(top.inside && top.visible, `at ${w} px the refusal words are on top and in view (found ${top.id})`)
    assert.match(top.text, refusal)
  }
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.click('#srv-stop') // this one is answered
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'install-failed', null, { timeout: 15000 })
  assert.doesNotMatch(await page.textContent('#srv-hint'), refusal, 'the refusal words clear once the next Stop is answered')
  assert.equal(await page.isHidden('#srv-hint'), true)
  assert.equal((await page.textContent('#msg')).trim(), '', 'no stale refusal words in the actions bar')
  assert.equal(await page.textContent('#srv-go'), 'Try again')
  assert.equal(await page.isHidden('#srv-stop'), true)
  log('the next Stop ends it and goes to the install-failed card')

  // ---------------------------------------------------------------- Evani.App's refusals, in its words
  for (const [mode, words, shown] of [['no-source', /files aren’t on this PC yet/, 'not-installed'], ['cant-run', /can’t run E\.Mesh: its graphics card/, 'not-installed']]) {
    await page.goto(TAB + `?service=${mode}`, { waitUntil: 'load' })
    await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'not-installed', null, { timeout: 20000 })
    await page.click('#srv-go')
    await page.waitForFunction(() => /\S/.test(document.querySelector('#msg').textContent), null, { timeout: 10000 })
    assert.match(await page.textContent('#msg'), words)
    assert.equal(await state(page), shown)
    assert.equal(await page.isHidden('#srv-stop'), true)
  }
  await page.goto(TAB + '?service=no-folder', { waitUntil: 'load' })
  await page.waitForFunction(() => document.querySelector('#srv').dataset.state === 'stopped' && !document.querySelector('#srv').hidden, null, { timeout: 20000 })
  assert.match(await page.textContent('#srv-note'), /can’t tell where E\.Mesh’s folder is/)
  await page.click('#srv-go')
  await page.waitForFunction(() => /folder is/.test(document.querySelector('#msg').textContent), null, { timeout: 10000 })
  if (shots) await layout(page, 1280, '10-no-folder')
  log('Evani.App refusals (no files, PC too small, no folder) show in its own words and change nothing')

  assert.deepEqual(errors, [], 'no page errors')
} catch (e) {
  failed = true
  console.error('FAIL -', e.message)
  if (page) console.error('page:', JSON.stringify(await page.evaluate(() => ({ state: document.querySelector('#srv').dataset.state, hidden: document.querySelector('#srv').hidden, pill: document.querySelector('#status-text').textContent, note: document.querySelector('#srv-note').textContent, srv: window.__emesh && { view: window.__emesh.state.srv.view, svc: window.__emesh.state.srv.service, busy: window.__emesh.state.srv.busy, stopping: window.__emesh.state.srv.stopping }, msg: document.querySelector('#msg').textContent, calls: window.__fakeEvani.service.slice(-14) }))))
  console.error('launcher:', JSON.stringify(ctl('status')))
} finally {
  if (ctx) await ctx.close()
  stopAll()
}
process.exit(failed ? 1 : 0)
