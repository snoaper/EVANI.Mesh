// Hidden, muted screenshots of the E.Mesh page (Chrome headless, its own profile, GPU on).
//   node tools/shoot.mjs --url http://127.0.0.1:8932/app/ --out .evani/shots/ui --sizes 1280x800,700x900,2560x1300
//        [--select <model id>] [--clip Walk --times 0.1,0.35,0.6,0.85] [--wait-model] [--mode clay]
//        [--gate --name cant-low-vram]   (the tab's hardware gate: wait for its verdict instead of the server)
//        [--view 0.02,1,-0.02[,0.8]]     (camera direction towards the camera, and optionally a distance factor)
//        [--text "words" --text-pic <url>] (the Text tab with its words and the picture Evani drew from them)
// Writes <out>/<width>x<height>[-<clip>-<t>].png and prints a JSON summary (load time, frame time, stats).
import fs from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright-core'

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : 'true'])
  return acc
}, []))
const url = args.url || 'http://127.0.0.1:8931/app/'
const out = path.resolve(args.out || '.evani/shots/ui')
const sizes = (args.sizes || '1280x800').split(',').map((s) => s.split('x').map(Number))
const chrome = args.chrome || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
fs.mkdirSync(out, { recursive: true })
const profile = path.resolve('.evani/tmp/chrome-profile')
fs.rmSync(profile, { recursive: true, force: true }) // fresh each run: no stale cached page files
fs.mkdirSync(profile, { recursive: true })

const ctx = await chromium.launchPersistentContext(profile, {
  executablePath: chrome,
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist', '--no-first-run', '--no-default-browser-check'],
  viewport: { width: sizes[0][0], height: sizes[0][1] },
})
const results = []
try {
  const page = ctx.pages()[0] || (await ctx.newPage())
  await page.addInitScript(() => {
    Element.prototype.requestPointerLock = () => {}
    Element.prototype.requestFullscreen = () => Promise.resolve()
  })
  const logs = []
  page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`))
  page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`))
  for (const [w, h] of sizes) {
    await page.setViewportSize({ width: w, height: h })
    const t0 = Date.now()
    await page.goto(url, { waitUntil: 'load' })
    if (args.gate) {
      await page.waitForFunction(() => window.__emesh && window.__emesh.gate, null, { timeout: 30000 })
    } else {
      await page.waitForFunction(() => window.__emesh && window.__emesh.state.online, null, { timeout: 30000 }).catch(() => {})
    }
    if (args.select) {
      await page.evaluate((id) => { window.__emesh.state.selectedId = id; window.__emesh.state.loadedKey = null }, args.select)
    }
    if (args['wait-model'] || args.select) {
      // The selected model, not whichever one the page was loading first (that one would reset the camera later).
      await page.waitForFunction((id) => {
        const k = window.__emesh.state.loadedKey
        return k && (!id || k.startsWith(`${id}:`)) && !window.__emesh.state.loading
      }, args.select || '', { timeout: 120000 })
    }
    const loadMs = Date.now() - t0
    if (args.mode) await page.click(`#mode [data-m="${args.mode}"]`)
    if (args.text) {
      // The Text tab after the words went through Evani's image maker: the words, the picture it drew
      // (--text-pic, a URL) and the model made from it (--select).
      await page.click('.create > .seg .seg-btn[data-src="text"]')
      await page.fill('#prompt', args.text)
      if (args['text-pic']) {
        await page.evaluate((u) => { document.querySelector('#prompt-pic').hidden = false; document.querySelector('#prompt-img').src = u }, args['text-pic'])
        await page.waitForFunction(() => document.querySelector('#prompt-img').complete, null, { timeout: 15000 })
      }
      await page.evaluate(() => document.activeElement && document.activeElement.blur())
    }
    if (args.view) {
      // Look from a fixed direction (x,y,z towards the camera), at the framing's own distance: "0,1,0.02" is top-down.
      await page.evaluate((d) => {
        const v = window.__emesh.viewer
        const [x, y, z] = d.split(',').map(Number)
        const n = Math.hypot(x, y, z) || 1
        const t = v.controls.target
        const dist = v.camera.position.distanceTo(t) * Number(d.split(',')[3] || 1)
        v.camera.position.set(t.x + (x / n) * dist, t.y + (y / n) * dist, t.z + (z / n) * dist)
        v.controls.update()
      }, args.view)
    }
    await page.waitForTimeout(600)
    const frameMs = await page.evaluate(() => new Promise((res) => {
      let n = 0
      const s = performance.now()
      const tick = () => (++n < 60 ? requestAnimationFrame(tick) : res((performance.now() - s) / 60))
      requestAnimationFrame(tick)
    }))
    const info = await page.evaluate(() => {
      const gate = document.getElementById('gate')
      return {
        stats: window.__emesh.state.stats,
        gate: window.__emesh.gate || null,
        gateText: gate && !gate.hidden ? gate.innerText : null,
        overflowX: document.documentElement.scrollWidth > window.innerWidth,
      }
    })
    const base = `${w}x${h}${args.name ? '-' + args.name : ''}`
    if (args.clip) {
      await page.selectOption('#clip', args.clip)
      await page.click('#play') // pause, then scrub to fixed times
      // Stills of the model only: the viewer's buttons, clip bar and stats would be cut in half by a sheet's crop.
      await page.addStyleTag({ content: '#viewer .tools, #viewer .stats, #viewer .anim { visibility: hidden !important; }' })
      for (const t of (args.times || '0.1,0.35,0.6,0.85').split(',').map(Number)) {
        await page.evaluate((tt) => {
          const v = window.__emesh.viewer
          const clip = v.clips.find((c) => c.name === document.querySelector('#clip').value)
          v.setTime(tt * clip.duration)
        }, t)
        await page.waitForTimeout(150)
        const file = path.join(out, `${base}-${args.clip}-${t}.png`)
        await page.screenshot({ path: file })
        results.push({ file, width: w, height: h, clip: args.clip, t, loadMs, frameMs, ...info })
      }
    } else {
      const file = path.join(out, `${base}${args.mode ? '-' + args.mode : ''}.png`)
      await page.screenshot({ path: file })
      results.push({ file, width: w, height: h, loadMs, frameMs, ...info })
    }
  }
  results.push({ logs: logs.slice(-20) })
} finally {
  await ctx.close()
}
console.log(JSON.stringify(results, null, 1))
