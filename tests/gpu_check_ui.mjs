// The tab's hardware check on screen (tab 0.5.6): the tab page in a hidden, muted Chrome through the stand-in Evani
// bridge (tests/tab_harness), with faked resource_check answers:
//   ok        this PC (RTX 4060 Ti 8 GB, 64 GB): the tab opens, no note;
//   busy      the reading behind the owner's "none was found" (nvidia-smi too slow, no card name): the tab opens;
//   no-nvidia an AMD card with 8 GB; amd-16 an AMD card with 16 GB: the tab opens with the short NVIDIA note;
//   low-vram  a 6 GB NVIDIA card: the "can't run" panel, worded "A graphics card with at least 8 GB of memory".
// At 1280, 700 and 360 px wide: nothing overlapping or clipped. Nothing is started but the page server (its own port,
// stopped by PID at the end); the owner's E.Mesh server on 8931 is never touched.
//   node tests/gpu_check_ui.mjs [--shots]   (--shots writes the pictures to .evani/shots/emesh-gpu-check/)
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TMP = path.join(REPO, '.evani/tmp/emesh-gpu-check/ui-test')
const SHOTS = path.join(REPO, '.evani/shots/emesh-gpu-check')
const PY = path.join(REPO, '.venv/Scripts/python.exe')
const TAB_PORT = 8962
const TAB = `http://127.0.0.1:${TAB_PORT}/`
const shots = process.argv.includes('--shots')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync(TMP, { recursive: true, force: true })
const project = path.join(TMP, 'projects', 'Workshop')
fs.mkdirSync(path.join(project, 'generated-images'), { recursive: true })
fs.copyFileSync(path.join(REPO, 'tests/data/figure.png'), path.join(project, 'generated-images/robot.png'))
fs.writeFileSync(path.join(project, 'notes.txt'), 'a small file\n')
if (shots) fs.mkdirSync(SHOTS, { recursive: true })
const env = { ...process.env, PYTHONPATH: path.join(REPO, 'backend'), PYTHONUTF8: '1' }

const CASES = [
  { hw: 'ok', open: true, note: false, label: 'this-pc' },
  { hw: 'busy', open: true, note: false, label: 'busy-pc' },
  { hw: 'no-nvidia', open: true, note: true, label: 'amd-8gb' },
  { hw: 'amd-16', open: true, note: true, label: 'amd-16gb' },
  { hw: 'low-vram', open: false, label: 'nvidia-6gb' },
]
const WIDTHS = [1280, 700, 360]

// Overlap and clipping of the parts that matter for this check, inside the page.
const layout = () => {
  const out = []
  const vis = (el) => el && !el.hidden && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden'
  const vw = document.documentElement.clientWidth
  const clipped = (el, name) => {
    const r = el.getBoundingClientRect()
    if (r.left < -0.5 || r.right > vw + 0.5) out.push(`${name} runs off the side (${Math.round(r.left)}..${Math.round(r.right)} of ${vw})`)
    if (el.scrollWidth > el.clientWidth + 1) out.push(`${name} is clipped sideways`)
    if (getComputedStyle(el).overflow !== 'visible' && el.scrollHeight > el.clientHeight + 1) out.push(`${name} is clipped at the bottom`)
  }
  const note = document.querySelector('#hw-note')
  if (vis(note)) {
    clipped(note, 'the note')
    const r = note.getBoundingClientRect()
    const panel = note.parentElement.getBoundingClientRect()
    if (r.left < panel.left - 0.5 || r.right > panel.right + 0.5) out.push('the note sticks out of its panel')
    const next = note.nextElementSibling.getBoundingClientRect()
    if (next.top < r.bottom - 0.5) out.push('the note overlaps the Picture/Text switch')
    const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)
    if (r.top >= 0 && r.bottom <= innerHeight && !(hit && note.contains(hit))) out.push(`the note is covered by ${hit && (hit.id || hit.className || hit.tagName)}`)
  }
  const gate = document.querySelector('#gate')
  if (vis(gate)) {
    const box = document.querySelector('.gate-box')
    clipped(box, 'the gate box')
    for (const td of document.querySelectorAll('#gate-needs td')) if (td.scrollWidth > td.clientWidth + 1) out.push(`a needs cell is clipped: ${td.textContent}`)
  }
  return out
}

const procs = []
let ctx
let failed = false
try {
  const harness = spawn(PY, [path.join(REPO, 'tests/tab_harness/serve.py'), project, String(TAB_PORT)], { cwd: REPO, env, windowsHide: true, stdio: 'ignore' })
  procs.push(harness)
  for (let i = 0; i < 60; i++) { try { if ((await fetch(TAB)).ok) break } catch { await sleep(300) } }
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
  for (const c of CASES) {
    for (const w of WIDTHS) {
      await page.setViewportSize({ width: w, height: 800 })
      await page.goto(`${TAB}?hw=${c.hw}&service=scripted&state=stopped`, { waitUntil: 'load' })
      await page.waitForFunction(() => window.__emesh && window.__emesh.gate, null, { timeout: 30000 })
      await sleep(400)
      const seen = await page.evaluate(() => ({
        gate: !document.querySelector('#gate').hidden, app: !document.querySelector('#app').hidden,
        note: !document.querySelector('#hw-note').hidden, noteText: document.querySelector('#hw-note').textContent,
        title: document.querySelector('#gate-title').textContent,
        rows: [...document.querySelectorAll('#gate-needs tr')].map((tr) => tr.textContent.replace(/ /g, ' ')),
        verdict: window.__emesh.gate,
      }))
      const where = `${c.label} at ${w} px`
      try {
        assert.equal(seen.gate, !c.open, `${where}: the can't-run panel ${c.open ? 'shows' : 'is missing'} (${seen.title})`)
        assert.equal(seen.app, c.open, `${where}: the tab ${c.open ? "didn't open" : 'opened'}`)
        if (c.open) {
          assert.equal(seen.note, c.note, `${where}: the NVIDIA note ${c.note ? 'is missing' : 'shows'}`)
          if (c.note) assert.match(seen.noteText, /needs an NVIDIA graphics card/)
        } else {
          assert.match(seen.title, /can’t run E\.Mesh/)
          assert.ok(seen.rows.some((r) => r.includes('A graphics card with at least 8 GB of memory') && r.includes('has 6 GB')), seen.rows.join(' | '))
          assert.ok(!seen.rows.join(' ').includes('none was found'))
        }
        if (c.hw === 'busy') assert.equal(seen.verdict.rows.find((r) => r.key === 'gpu').detail, 'couldn’t read the card just now')
        const bad = await page.evaluate(layout)
        assert.deepEqual(bad, [], `${where}: ${bad.join('; ')}`)
        console.log(`ok   ${where}: ${c.open ? (seen.note ? 'opens with the NVIDIA note' : 'opens') : 'can’t-run panel'}`)
      } catch (e) {
        failed = true
        console.log(`FAIL ${e.message}`)
      }
      if (shots) await page.screenshot({ path: path.join(SHOTS, `${c.label}-${w}.png`) })
    }
  }
  if (errors.length) { failed = true; console.log('FAIL page errors: ' + errors.join(' | ')) }
} finally {
  if (ctx) await ctx.close()
  for (const p of procs) { try { process.kill(p.pid) } catch { /* gone */ } }
}
process.exit(failed ? 1 : 0)
