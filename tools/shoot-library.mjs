// Hidden, muted check of the animation library drawer on the E.Mesh page (Chrome headless, its own profile).
//   node tools/shoot-library.mjs --url http://127.0.0.1:8932/app/ --model <id> --out .evani/shots/meshy-anims/ui
//        [--sizes 1280x800,700x900,2560x1300] [--search punch] [--pick "Left Jab from Guard"]
// For each size: the drawer open (grouped list), then searched. With --pick (first size only): picks that clip,
// shoots the fitting progress, waits until it plays, shoots it. Prints a JSON summary; exits 1 on page errors
// or when the drawer overflows the viewer.
import fs from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright-core'

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : 'true'])
  return acc
}, []))
const url = args.url || 'http://127.0.0.1:8932/app/'
const out = path.resolve(args.out || '.evani/shots/meshy-anims/ui')
const sizes = (args.sizes || '1280x800,700x900,2560x1300').split(',').map((s) => s.split('x').map(Number))
fs.mkdirSync(out, { recursive: true })
const profile = path.resolve('.evani/tmp/meshy-anims/chrome-profile')
fs.rmSync(profile, { recursive: true, force: true })
fs.mkdirSync(profile, { recursive: true })
const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: args.chrome || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run', '--no-default-browser-check'],
  viewport: { width: sizes[0][0], height: sizes[0][1] },
})
const summary = { shots: [], errors: [], checks: [] }
try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  page.on('pageerror', (e) => summary.errors.push(e.message))
  page.on('console', (m) => { if (m.type() === 'error') summary.errors.push(m.text()) })
  await page.goto(url)
  await page.waitForFunction(() => window.__emesh && window.__emesh.state.models.length > 0, null, { timeout: 30000 })
  await page.evaluate((id) => document.querySelector(`.item[data-id="${id}"]`).click(), args.model)
  await page.waitForFunction(() => window.__emesh.viewer.root && !document.querySelector('#lib-open').hidden, null, { timeout: 120000 })
  await page.waitForTimeout(1500)
  const shot = async (name) => {
    const file = path.join(out, `${name}.png`)
    await page.screenshot({ path: file })
    summary.shots.push(file)
  }
  const layout = async (label) => {
    const r = await page.evaluate(() => {
      const box = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height, r: b.right, b: b.bottom } }
      const lib = box('#lib'), viewer = box('#viewer'), list = box('#lib-list')
      const items = Array.from(document.querySelectorAll('.lib-item .n')).slice(0, 30)
      const clipped = items.filter((n) => n.scrollWidth > n.clientWidth + 1 && !n.parentElement.title).length
      return { lib, viewer, list, inside: lib.x >= viewer.x - 1 && lib.r <= viewer.r + 1 && lib.y >= viewer.y - 1 && lib.b <= viewer.b + 1,
        listHeight: list.h, items: document.querySelectorAll('.lib-item').length, clippedWithoutTooltip: clipped }
    })
    summary.checks.push({ label, ...r })
    if (!r.inside || r.listHeight < 60 || r.clippedWithoutTooltip) summary.errors.push(`layout ${label}: inside=${r.inside} list=${Math.round(r.listHeight)} clipped=${r.clippedWithoutTooltip}`)
  }
  for (const [i, [w, h]] of sizes.entries()) {
    await page.setViewportSize({ width: w, height: h })
    await page.waitForTimeout(400)
    if (i === 0 || !(await page.evaluate(() => window.__emesh.state.libOpen))) await page.click('#lib-open')
    await page.waitForFunction(() => document.querySelectorAll('.lib-item').length > 0, null, { timeout: 30000 })
    await page.fill('#lib-search', '')
    await page.evaluate(() => { window.__emesh.state.libCat = 'all'; document.querySelector('#lib-search').dispatchEvent(new Event('input')) })
    await page.waitForTimeout(300)
    await layout(`${w}x${h} open`)
    await shot(`${w}x${h}-library`)
    await page.fill('#lib-search', args.search || 'punch')
    await page.waitForTimeout(300)
    await shot(`${w}x${h}-search`)
  }
  if (args.pick) {
    const [w, h] = sizes[0]
    await page.setViewportSize({ width: w, height: h })
    await page.fill('#lib-search', args.pick)
    await page.waitForTimeout(300)
    const t0 = Date.now()
    await page.evaluate((name) => Array.from(document.querySelectorAll('.lib-item')).find((b) => b.querySelector('.n').textContent === name).click(), args.pick)
    await page.waitForFunction(() => !document.querySelector('#lib-work').hidden, null, { timeout: 20000 }).catch(() => {})
    await page.waitForTimeout(1500)
    await shot(`${w}x${h}-fitting`)
    await page.waitForFunction((name) => window.__emesh.viewer.libraryClips.has(name) && document.querySelector('#clip').value === name, args.pick, { timeout: 300000 })
    summary.pickSeconds = Math.round((Date.now() - t0) / 100) / 10
    await page.waitForTimeout(900)
    await shot(`${w}x${h}-playing`)
    summary.clips = await page.evaluate(() => window.__emesh.viewer.clips.map((c) => c.name))
    summary.downloadTitle = await page.evaluate(() => document.querySelector('[data-dl=rigged]').title)
  }
} finally {
  await ctx.close()
}
console.log(JSON.stringify(summary, null, 1))
process.exit(summary.errors.length ? 1 : 0)
