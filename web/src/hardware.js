// Is this PC able to run E.Mesh? The tab answers before it offers anything, from the same numbers setup and
// the server use (backend/emesh/hardware_spec.json):
//   1. Evani's resource_check tool: this PC's graphics card, its memory and the PC's RAM;
//   2. the E.Mesh server's own check (status.json: server.hardware, which also covers disk, Windows and driver),
//      only while that server is running: a status file synced in from another PC says nothing about this one.
// Either one finding a shortfall is enough to say no. A card that couldn't be read is not a shortfall: Evani's
// resource check names the card only when nvidia-smi answered in time (on a busy PC it falls back to Windows' busy
// counters, which give no name or memory), so "no card in this reading" means "not known", never "none".
// The need is any graphics card with 8 GB or more (hardware_spec.json gpu.any_vendor); the driver need is NVIDIA's
// only, and on another maker's card the tab opens with a short note that making new models needs NVIDIA for now.
// Evani.App lists the tab only on a PC that passes its own reading of hardware_spec.json; this gate is the tab's
// own answer on top of that, and setup checks everything again before it installs anything.
import SPEC from '../../backend/emesh/hardware_spec.json' with { type: 'json' }

export { SPEC }

// resource_check's text, e.g.
//   "RAM: 36.5 GB used of 63.8 GB (57%). ..."
//   "GPU: 0% busy (NVIDIA GeForce RTX 4060 Ti); video memory 2.4 GB of 8.0 GB used. ..."
//   "GPU: 12% busy. Headroom ..."                 (Windows' counters: no name, no memory)
//   "GPU: unknown (the NVIDIA tool did not answer just now). ..."
//   "GPU: unknown (NVIDIA GeForce RTX 4060 Ti); video memory 8.0 GB in all. Not read just now: ..."   (total only)
//   "GPU: 12% busy (NVIDIA GeForce RTX 4060 Ti); video memory 8.0 GB in all (how much is in use wasn't read just now)"
// → { ramGb, gpus: [{ name, vramGb, known }] }, or null when the text isn't in a form this knows. known: the line
// gave both the card's name and its memory.
export function parseResourceCheck(text) {
  if (typeof text !== 'string') return null
  const ram = /RAM:\s*[\d.]+\s*GB used of\s*([\d.]+)\s*GB/i.exec(text)
  if (!ram) return null
  const gpus = []
  for (const line of text.split(/\r?\n/)) {
    if (!/^\s*GPU\b/i.test(line)) continue
    // The card's name sits before "video memory"; what follows it (e.g. "(how much is in use wasn't read just now)")
    // is not a name. "(Intel(R) UHD Graphics);" keeps its own brackets.
    const head = line.split(/video memory/i)[0]
    const name = /\((.+?)\)\s*(?:;|$)/.exec(head)
    // "video memory 2.4 GB of 8.0 GB used" or, when only the total was read, "video memory 8.0 GB in all".
    const vram = /video memory\s*[\d.]+\s*GB of\s*([\d.]+)\s*GB/i.exec(line) || /video memory\s*([\d.]+)\s*GB in all/i.exec(line)
    const n = name ? name[1].trim() : ''
    const gb = vram ? Number(vram[1]) : 0
    gpus.push({ name: n, vramGb: gb, known: Boolean(n && gb > 0) })
  }
  return { ramGb: Number(ram[1]), gpus }
}

export const isNvidia = (name) => /\b(nvidia|geforce|quadro)\b/i.test(name || '')

// The note on another maker's card (8 GB or more): what doesn't work yet, and what does.
export const OTHER_MAKER_NOTE = 'Making new 3D models needs an NVIDIA graphics card for now. On this card you can still open, look at and download the models already in this project.'

// The needs, in the order the table shows them. label is the exact wording of the need; every red "missing" line
// starts with it. Only gpu and ram can be read from Evani's resource check; the rest come from the E.Mesh server's
// own check while it runs here, and setup checks them all before it installs anything.
export const NEEDS = SPEC.label_order.map((key) => ({
  key,
  label: { gpu: SPEC.gpu.label, driver: SPEC.gpu.driver_label, ram: SPEC.ram.label, windows: SPEC.windows.label, disk: SPEC.disk.label }[key],
  sub: key === 'disk' ? SPEC.disk.parts_words : '',
  tab: key === 'gpu' || key === 'ram',
}))
const LABEL = Object.fromEntries(NEEDS.map((n) => [n.key, n.label]))
const missing = (key, detail) => `${LABEL[key]}: ${detail}`

// → { ok, problems: [plain words, each starting with its need's label], checks: { gpu, ram, driver?: { ok, detail } },
//     card, nvidia: true | false | null (null: no card could be read) }
// checks.gpu.ok is null when this reading couldn't name the card or its memory: not known, so not a shortfall.
export function judge(reading) {
  const g = SPEC.gpu
  const problems = []
  const checks = {}
  const cards = reading.gpus.filter((x) => x.known !== false && x.name && x.vramGb > 0)
  const enough = (x) => x.vramGb * 1024 >= g.min_vram_mb
  const byMemory = (a, b) => b.vramGb - a.vramGb
  // The card E.Mesh would use: the biggest NVIDIA card with enough memory, else the biggest of any maker.
  const best = cards.filter((x) => isNvidia(x.name) && enough(x)).sort(byMemory)[0] || [...cards].sort(byMemory)[0]
  if (!best) {
    const named = reading.gpus.find((x) => x.name)
    checks.gpu = { ok: null, detail: named ? `couldn’t read the ${named.name}’s memory just now` : 'couldn’t read the card just now' }
  } else {
    checks.gpu = { ok: enough(best), detail: `the ${best.name} has ${Math.round(best.vramGb)} GB` }
    if (!isNvidia(best.name)) checks.driver = { ok: null, detail: 'only for NVIDIA cards', applies: false }
  }
  const ramOk = reading.ramGb * 1024 >= SPEC.ram.min_total_mb
  checks.ram = { ok: ramOk, detail: `this PC has ${Math.round(reading.ramGb)} GB` }
  for (const key of ['gpu', 'ram']) if (checks[key].ok === false) problems.push(missing(key, checks[key].detail))
  return { ok: problems.length === 0, problems, checks, card: best ? best.name : null, nvidia: best ? isNvidia(best.name) : null }
}

// The server's verdict, per need. Servers from before per-need checks only sent the problems: sort those by wording.
function serverChecks(hw) {
  if (hw.checks && typeof hw.checks === 'object') return hw.checks
  const checks = {}
  const kinds = [['driver', /driver/i], ['gpu', /graphics card/i], ['ram', /\(RAM\)/i], ['windows', /windows/i], ['disk', /disk space/i]]
  for (const p of hw.problems || []) {
    const kind = kinds.find(([, re]) => re.test(p))
    if (kind) checks[kind[0]] = { ok: false, detail: (/\(([^()]*)\)\s*$/.exec(p) || [, p])[1] }
  }
  if (hw.ok) for (const n of NEEDS) checks[n.key] = checks[n.key] || { ok: true, detail: '' }
  return checks
}

// One row per need: { key, label, sub, mark: 'ok' | 'missing' | 'unchecked', detail }. A shortfall from either
// check wins; a need neither check could read says why, or who checks it. A need that doesn't apply to this PC's
// card (the NVIDIA driver, on another maker's card) is left out.
export function rows(found) {
  const all = (key) => found.map((f) => f.checks && f.checks[key]).filter(Boolean)
  return NEEDS.filter((n) => !all(n.key).some((c) => c.applies === false)).map((n) => {
    const seen = all(n.key).filter((c) => typeof c.ok === 'boolean')
    const bad = seen.find((c) => !c.ok)
    const good = seen.find((c) => c.ok)
    if (bad) return { ...n, mark: 'missing', detail: bad.detail }
    if (good) return { ...n, mark: 'ok', detail: good.detail }
    const why = all(n.key).find((c) => c.detail)
    return { ...n, mark: 'unchecked', detail: why ? why.detail : n.tab ? 'not checked yet' : 'setup checks this' }
  })
}

// The verdict for the tab: { state: 'ok' | 'cant' | 'unknown', problems, rows, how, card, nvidia, note, reason? }.
//   nvidia: the card found is NVIDIA's (true), another maker's (false) or unknown (null);
//   note:   '' or the plain line the open tab shows on another maker's card (OTHER_MAKER_NOTE).
//   status:   the parsed status.json (or null)
//   callTool: (name, args) => Promise<{ content: [{ text }], isError? }>  (evani.callTool)
//   now:      seconds since 1970 (for the server's alive_at)
export async function checkTab(status, callTool, now = Date.now() / 1000) {
  const found = []
  let reason = ''
  let code
  try {
    const r = await callTool('resource_check', {})
    const text = ((r && r.content) || []).map((c) => c.text || '').join(String.fromCharCode(10))
    const reading = !(r && r.isError) && parseResourceCheck(text)
    if (reading) found.push({ how: 'this PC (Evani resource check)', ...judge(reading) })
    else reason = r && r.isError ? text.slice(0, 200) : 'unexpected answer from the resource check'
  } catch (e) {
    reason = (e && e.message) || String(e)
    code = e && e.code
  }
  const s = status && status.server
  const hw = s && s.hardware
  if (hw && typeof hw.ok === 'boolean' && now - (s.alive_at || 0) < 60) {
    const nvidia = typeof hw.vendor === 'string' ? /nvidia/i.test(hw.vendor) : hw.card ? isNvidia(hw.card) : null
    found.push({ how: 'E.Mesh server check', ok: hw.ok, checks: serverChecks(hw), card: hw.card || null, nvidia })
  }
  if (!found.length) return { state: 'unknown', problems: [], rows: rows([]), how: 'none', reason, code, nvidia: null, note: '' }
  const table = rows(found)
  const short = table.filter((r) => r.mark === 'missing')
  // A server that said no for a reason this table doesn't know still says no.
  const bad = found.some((f) => !f.ok)
  const known = found.find((f) => typeof f.nvidia === 'boolean')
  const nvidia = known ? known.nvidia : null
  return {
    state: bad || short.length ? 'cant' : 'ok',
    problems: short.map((r) => missing(r.key, r.detail)),
    rows: table,
    how: found.map((f) => f.how).join(' + '),
    card: (found.find((f) => f.card) || {}).card || null,
    nvidia,
    note: nvidia === false ? OTHER_MAKER_NOTE : '',
  }
}

// The labels of all needs, in table order.
export function needsList() {
  return NEEDS.map((n) => n.label)
}
