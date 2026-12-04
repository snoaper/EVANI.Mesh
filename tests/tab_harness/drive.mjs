// Drives the tab page through the stand-in bridge in a hidden, muted browser:
// text prompt -> (stand-in) Evani picture -> mailbox -> E.Mesh server -> model in the viewer -> rig -> clip -> save.
//   node tests/tab_harness/drive.mjs --url http://127.0.0.1:8941/ --out .evani/shots/tab-harness [--rig]
import fs from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright-core'

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : 'true'])
  return acc
}, []))
const out = path.resolve(args.out || '.evani/shots/tab-harness')
fs.mkdirSync(out, { recursive: true })
const profile = path.resolve('.evani/tmp/chrome-profile-tab')
fs.rmSync(profile, { recursive: true, force: true })
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run'],
  viewport: { width: 1280, height: 800 },
})
const report = { steps: [] }
const step = (s, extra = {}) => { report.steps.push({ s, t: Date.now(), ...extra }); console.error('step:', s) }
try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  const logs = []
  page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`))
  page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`))
  await page.goto(args.url || 'http://127.0.0.1:8941/', { waitUntil: 'load' })
  await page.waitForFunction(() => window.__emesh && window.__emesh.state.online, null, { timeout: 30000 })
  step('server seen through status.json', { status: await page.textContent('#status-text') })
  await page.screenshot({ path: path.join(out, '1-connected.png') })
  await page.click('.create > .seg [data-src="text"]')
  await page.fill('#prompt', 'A friendly robot gardener holding a watering can')
  const before = await page.evaluate(() => window.__emesh.state.models.length)
  await page.click('#prompt-go')
  await page.waitForFunction((n) => window.__emesh.state.models.length > n, before, { timeout: 30000 })
  step('picture made and sent', { generated: await page.evaluate(() => window.__fakeEvani.generated) })
  await page.waitForFunction(() => window.__emesh.state.loadedKey, null, { timeout: 180000 })
  step('model shown in the viewer', { stats: await page.evaluate(() => window.__emesh.state.stats) })
  await page.waitForTimeout(500)
  await page.screenshot({ path: path.join(out, '2-model.png') })
  await page.click('[data-dl="glb"]')
  await page.waitForFunction(() => window.__fakeEvani.saved.length > 0, null, { timeout: 30000 })
  step('GLB saved through evani.files.save', { saved: await page.evaluate(() => window.__fakeEvani.saved) })
  if (args.rig) {
    await page.click('#rig')
    await page.waitForFunction(() => {
      const s = window.__emesh.state
      return s.stats && s.stats.clips && s.stats.clips.length > 0
    }, null, { timeout: 600000 })
    step('rigged model playing', { clips: await page.evaluate(() => window.__emesh.state.stats.clips) })
    await page.selectOption('#clip', 'Wave')
    await page.waitForTimeout(700)
    await page.screenshot({ path: path.join(out, '3-rigged-wave.png') })
  }
  report.logs = logs.filter((l) => !l.startsWith('debug')).slice(-15)
  report.ok = true
} catch (e) {
  report.ok = false
  report.error = String(e && e.message || e).slice(0, 800)
} finally {
  await ctx.close()
}
console.log(JSON.stringify(report, null, 1))
process.exit(report.ok ? 0 : 1)
