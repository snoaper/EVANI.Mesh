// Hidden, muted pictures of page states through the tab page (tests/tab_harness, stand-in Evani bridge):
//   text     the Text tab with words typed in (the route through Evani's image maker)
//   running  a picture-to-3D job while it runs (stage, progress bar, Cancel), then Cancel pressed
//   refusal  "Rig and animate" pressed on something that is not a standing character (--model <id>)
//   node tools/shoot-states.mjs --url http://127.0.0.1:8941/ --out .evani/shots/states --steps text,running,refusal
//        [--picture wooden-crate.png] [--model <id of a finished non-character model>] [--size 1280x800]
// Needs the E.Mesh server running on the same project and the picture in the project's inbox folder.
// Prints a JSON summary (each picture, the stage and progress seen, the refusal wording, page logs).
import fs from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright-core'

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : 'true'])
  return acc
}, []))
const out = path.resolve(args.out || '.evani/shots/states')
const steps = (args.steps || 'text,running,refusal').split(',')
const picture = args.picture || 'wooden-crate.png'
const [w, h] = (args.size || '1280x800').split('x').map(Number)
fs.mkdirSync(out, { recursive: true })
const profile = path.resolve('.evani/tmp/chrome-profile-states')
fs.rmSync(profile, { recursive: true, force: true })
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: args.chrome || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run', '--no-default-browser-check'],
  viewport: { width: w, height: h },
})
const report = { shots: [], seen: [] }
const shot = async (page, name, extra = {}) => {
  const file = path.join(out, `${name}.png`)
  await page.screenshot({ path: file })
  report.shots.push({ file, ...extra })
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
// Polls the page from here (not inside it), keeping what it saw, so a wait that never ends says why.
async function until(page, what, probe, ok, timeoutMs) {
  const end = Date.now() + timeoutMs
  let last
  while (Date.now() < end) {
    last = await page.evaluate(probe)
    if (ok(last)) return last
    await sleep(1000)
  }
  report.seen.push({ what, last })
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last).slice(0, 400)}`)
}
const probe = () => {
  const s = window.__emesh.state
  const m = s.models.find((x) => x.id === s.selectedId)
  return {
    selected: s.selectedId,
    state: m && m.state, task: m && m.task, progress: m && m.progress, stage: m && m.stage,
    busyShown: !document.querySelector('#busy').hidden,
    pct: document.querySelector('#busy-pct').textContent,
    msg: document.querySelector('#msg').textContent,
    loaded: s.loadedKey,
    showing: !!(window.__emesh.viewer && window.__emesh.viewer.root),
    clickable: Array.from(document.querySelectorAll('#actions button')).filter((b) => !b.disabled).map((b) => b.textContent),
    viewerWords: document.getElementById('empty').hidden ? '' : document.getElementById('empty').innerText.replace(/\s+/g, ' ').trim(),
    listLine: (document.querySelector(`li[data-id="${s.selectedId}"] .s`) || {}).textContent || '',
  }
}

try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  const logs = []
  page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`))
  page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`))
  const t0 = Date.now()
  await page.goto(args.url || 'http://127.0.0.1:8941/', { waitUntil: 'load' })
  await page.waitForFunction(() => window.__emesh && window.__emesh.state.online, null, { timeout: 30000 })
  // The newest model may have nothing to show (cancelled): don't wait long for it.
  await page.waitForFunction(() => window.__emesh.state.loadedKey, null, { timeout: 15000 }).catch(() => {})
  report.loadMs = Date.now() - t0

  if (steps.includes('text')) {
    await page.click('.create > .seg [data-src="text"]')
    await page.fill('#prompt', 'A friendly robot gardener holding a watering can')
    await sleep(400)
    await shot(page, 'text-tab', { hint: await page.textContent('#prompt-hint'), button: await page.textContent('#prompt-go') })
    await page.click('.create > .seg [data-src="picture"]')
  }

  if (steps.includes('running')) {
    const pic = `.pic[data-path$="${picture}"]`
    await page.waitForSelector(pic, { timeout: 30000 })
    await page.click(pic)
    await page.click('#quality [data-q="fast"]')
    const before = await page.evaluate(() => window.__emesh.state.models.map((m) => m.id))
    await page.click('#go')
    const fresh = await until(page, 'the new job to be selected', probe, (p) => p.selected && !before.includes(p.selected), 60000)
    report.model = fresh.selected
    const running = await until(page, 'the job to run past 20%', probe,
      (p) => p.state === 'running' && p.progress >= 0.2 && p.busyShown, 600000)
    await sleep(300)
    const now = await page.evaluate(probe)
    await shot(page, 'running-job', { stage: running.stage, percent: running.pct, listLine: now.listLine,
      clickable: now.clickable, viewerShowsOldModel: now.showing,
      cancel: await page.textContent('#busy-cancel'), status: await page.textContent('#status-text') })
    await page.click('#busy-cancel')
    await until(page, 'the job to stop after Cancel', probe, (p) => p.state === 'cancelled', 120000)
    await sleep(800)
    const stopped = await page.evaluate(probe)
    await shot(page, 'cancelled-job', { state: stopped.state, viewerWords: stopped.viewerWords, listLine: stopped.listLine,
      clickable: stopped.clickable, viewerShowsOldModel: stopped.showing, msg: stopped.msg })
  }

  if (steps.includes('switch')) {
    // From a model on show to one without a model (cancelled or failed): the viewer must empty.
    const from = args.from
    const to = args.to
    await page.evaluate((mid) => { window.__emesh.state.selectedId = mid; window.__emesh.state.loadedKey = null }, from)
    await until(page, 'the first model to show', probe, (p) => p.loaded && String(p.loaded).includes(from), 120000)
    await sleep(500)
    await page.click(`li[data-id="${to}"]`) // a click in the history, as the owner would
    const after = await until(page, 'the viewer to empty', probe, (p) => p.selected === to && !p.showing, 20000)
    await sleep(500)
    await shot(page, 'cancelled-job', { state: after.state, viewerEmpty: !after.showing })
  }

  if (steps.includes('refusal')) {
    const id = args.model || report.model
    await page.evaluate((mid) => { window.__emesh.state.selectedId = mid; window.__emesh.state.loadedKey = null }, id)
    await until(page, 'the model to show', probe, (p) => p.loaded && String(p.loaded).includes(id), 120000)
    await sleep(800)
    await page.click('#rig')
    const refused = await until(page, 'the rigging refusal', probe, (p) => /standing character/.test(p.msg), 600000)
    await sleep(400)
    await shot(page, 'rig-refused', { message: refused.msg })
  }
  report.logs = logs.filter((l) => !l.startsWith('debug')).slice(-15)
  report.ok = true
} catch (e) {
  report.ok = false
  report.error = String((e && e.message) || e).slice(0, 800)
} finally {
  await ctx.close()
}
console.log(JSON.stringify(report, null, 1))
process.exit(report.ok ? 0 : 1)
