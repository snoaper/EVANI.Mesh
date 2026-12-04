// Checks the tab's hardware gate (web/src/hardware.js) with faked readings: node tests/hardware_gate.mjs
// Prints one line per case and exits 1 on the first failure. tests/test_hardware.py runs it.
import assert from 'node:assert/strict'
import { parseResourceCheck, judge, checkTab, needsList, NEEDS, SPEC } from '../web/src/hardware.js'

const RAM = (total) => `RAM: 12.0 GB used of ${total} GB (40%). Free: 20.0 GB. Headroom to the budget: 10.0 GB.`
const GPU = (name, total) => `GPU: 1% busy (${name}); video memory 0.5 GB of ${total} GB used. Headroom to the budget: 79 points.`
// The real answer seen on this PC (trimmed), so a change in Evani's wording shows up here.
const REAL = [
  'Computer headroom (budget: 80% of RAM, CPU and GPU across the whole PC)',
  'RAM: 36.5 GB used of 63.8 GB (57%). Free: 27.3 GB. Headroom to the budget: 14.5 GB.',
  'CPU: 61% busy over about 1 second, 16 cores. Headroom to the budget: 19 points (about 3 cores\' worth).',
  'GPU: 0% busy (NVIDIA GeForce RTX 4060 Ti); video memory 2.4 GB of 8.0 GB used. Headroom to the budget: 80 points.',
  'Who uses the graphics card: Windows desktop (drawing the windows): 2% of the card, 14.2 GB of its memory, since Dec 2',
].join('\n')
const tool = (text) => async () => ({ content: [{ type: 'text', text }] })
const denied = async () => { const e = new Error('not allowed yet'); e.code = -32002; throw e }

const cases = []
const test = (name, fn) => cases.push([name, fn])

test('reads the real resource_check answer', () => {
  const r = parseResourceCheck(REAL)
  assert.equal(r.ramGb, 63.8)
  assert.deepEqual(r.gpus, [{ name: 'NVIDIA GeForce RTX 4060 Ti', vramGb: 8 }])
})
test('pass: RTX 4060 Ti 8 GB, 64 GB RAM', () => {
  const v = judge(parseResourceCheck(REAL))
  assert.equal(v.ok, true)
  assert.deepEqual(v.problems, [])
})
test('fail: no NVIDIA card (AMD)', () => {
  const v = judge(parseResourceCheck([RAM('31.9'), GPU('AMD Radeon RX 7600', '8.0')].join('\n')))
  assert.equal(v.ok, false)
  assert.match(v.problems[0], /NVIDIA graphics card with at least 8 GB.*AMD Radeon RX 7600/)
})
test('fail: no graphics card line at all', () => {
  const v = judge(parseResourceCheck(RAM('31.9')))
  assert.equal(v.ok, false)
  assert.match(v.problems[0], /none was found/)
})
test('fail: Intel graphics, name with its own brackets', () => {
  const r = parseResourceCheck([RAM('15.7'), GPU('Intel(R) UHD Graphics', '2.0')].join('\n'))
  assert.equal(r.gpus[0].name, 'Intel(R) UHD Graphics')
  const v = judge(r)
  assert.equal(v.problems.length, 2) // no NVIDIA card, and 16 GB RAM
})
test('fail: low VRAM (6 GB NVIDIA)', () => {
  const v = judge(parseResourceCheck([RAM('31.9'), GPU('NVIDIA GeForce RTX 3050', '6.0')].join('\n')))
  assert.equal(v.ok, false)
  assert.equal(v.problems[0], 'An NVIDIA graphics card with at least 8 GB of memory: the NVIDIA GeForce RTX 3050 has 6 GB')
})
test('fail: low RAM (16 GB)', () => {
  const v = judge(parseResourceCheck([RAM('15.9'), GPU('NVIDIA GeForce RTX 4060', '8.0')].join('\n')))
  assert.equal(v.ok, false)
  assert.equal(v.problems[0], 'At least 32 GB of memory (RAM): this PC has 16 GB')
})
test('pass: 32 GB PC reporting 31.9 GB', () => {
  assert.equal(judge(parseResourceCheck([RAM('31.9'), GPU('NVIDIA GeForce RTX 4070', '12.0')].join('\n'))).ok, true)
})
test('unknown wording gives unknown, never a pass', async () => {
  const v = await checkTab(null, tool('something else entirely'))
  assert.equal(v.state, 'unknown')
})
test('tool not allowed and no server: unknown with the code', async () => {
  const v = await checkTab(null, denied)
  assert.equal(v.state, 'unknown')
  assert.equal(v.code, -32002)
})
test('tool not allowed, live server passed: ok', async () => {
  const status = { server: { alive_at: 1000, hardware: { ok: true, problems: [], card: 'NVIDIA GeForce RTX 4060 Ti' } } }
  assert.equal((await checkTab(status, denied, 1010)).state, 'ok')
})
test('stale server result (synced from another PC) is not trusted', async () => {
  const status = { server: { alive_at: 1000, hardware: { ok: true, problems: [] } } }
  assert.equal((await checkTab(status, denied, 5000)).state, 'unknown')
})
test('a shortfall from either check wins', async () => {
  const status = { server: { alive_at: 1000, hardware: { ok: false, problems: ['35 GB of free disk space on C: (3 GB free)'] } } }
  const v = await checkTab(status, tool(REAL), 1010)
  assert.equal(v.state, 'cant')
  assert.deepEqual(v.problems, ['About 35 GB of free disk space: 3 GB free'])
  assert.equal(v.rows.find((r) => r.key === 'disk').mark, 'missing')
  assert.equal(v.rows.find((r) => r.key === 'gpu').mark, 'ok')
  const v2 = await checkTab({ server: { alive_at: 1000, hardware: { ok: true, problems: [] } } },
    tool([RAM('31.9'), GPU('NVIDIA GeForce RTX 3050', '6.0')].join('\n')), 1010)
  assert.equal(v2.state, 'cant')
})
test('needs list comes from the spec', () => {
  const n = needsList()
  assert.match(n[0], new RegExp(SPEC.gpu.min_vram_words))
  assert.ok(n.some((x) => x.includes(SPEC.windows.words)))
  assert.ok(n.some((x) => x.includes('version 570 or newer')), 'the driver need is listed')
})

test('every red line starts with the exact label of its need', async () => {
  const v = await checkTab(null, tool([RAM('15.7'), GPU('Intel(R) UHD Graphics', '2.0')].join('\n')))
  assert.equal(v.state, 'cant')
  const labels = NEEDS.map((n) => n.label)
  assert.equal(v.problems.length, 2)
  for (const p of v.problems) assert.ok(labels.some((l) => p.startsWith(l + ':')), p)
  assert.equal(labels[2], 'At least 32 GB of memory (RAM)')
})
test('table: tab-only check marks the rest "setup checks this"', async () => {
  const v = await checkTab(null, tool([RAM('31.9'), GPU('NVIDIA GeForce RTX 3050', '6.0')].join('\n')))
  const by = Object.fromEntries(v.rows.map((r) => [r.key, r]))
  assert.deepEqual(v.rows.map((r) => r.key), ['gpu', 'driver', 'ram', 'windows', 'disk'])
  assert.equal(by.gpu.mark, 'missing')
  assert.equal(by.gpu.detail, 'the NVIDIA GeForce RTX 3050 has 6 GB')
  assert.equal(by.ram.mark, 'ok')
  for (const k of ['driver', 'windows', 'disk']) assert.deepEqual([by[k].mark, by[k].detail], ['unchecked', 'setup checks this'])
})
test('table: not allowed yet leaves every need unchecked', async () => {
  const v = await checkTab(null, denied)
  assert.ok(v.rows.every((r) => r.mark === 'unchecked'))
  assert.equal(v.rows.find((r) => r.key === 'gpu').detail, 'not checked yet')
})
test('table: per-need server checks fill the rows', async () => {
  const checks = { gpu: { ok: true, detail: 'the NVIDIA GeForce RTX 4060 Ti has 8 GB' }, driver: { ok: false, detail: 'this one is 511.79' },
    ram: { ok: true, detail: 'this PC has 64 GB' }, windows: { ok: true, detail: 'this PC runs Windows 11' }, disk: { ok: true, detail: 'C: has 120 GB free' } }
  const v = await checkTab({ server: { alive_at: 1000, hardware: { ok: false, problems: ['x'], checks } } }, denied, 1010)
  assert.equal(v.state, 'cant')
  assert.deepEqual(v.problems, [`${SPEC.gpu.driver_label}: this one is 511.79`])
  assert.ok(v.rows.filter((r) => r.key !== 'driver').every((r) => r.mark === 'ok'))
})

let failed = 0
for (const [name, fn] of cases) {
  try {
    await fn()
    console.log(`ok   ${name}`)
  } catch (e) {
    failed++
    console.log(`FAIL ${name}: ${e.message}`)
  }
}
process.exit(failed ? 1 : 0)
