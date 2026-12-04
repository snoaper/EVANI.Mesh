// Is this PC able to run E.Mesh? The tab answers before it offers anything, from the same numbers setup and
// the server use (backend/emesh/hardware_spec.json):
//   1. Evani's resource_check tool: this PC's graphics card, its memory and the PC's RAM;
//   2. the E.Mesh server's own check (status.json: server.hardware, which also covers disk, Windows and driver),
//      only while that server is running: a status file synced in from another PC says nothing about this one.
// Either one finding a shortfall is enough to say no.
// Evani.App has no way yet to hide a tab by hardware, so the tab hides itself behind the "can't run" panel.
import SPEC from '../../backend/emesh/hardware_spec.json' with { type: 'json' }

export { SPEC }

// resource_check's text, e.g.
//   "RAM: 36.5 GB used of 63.8 GB (57%). ..."
//   "GPU: 0% busy (NVIDIA GeForce RTX 4060 Ti); video memory 2.4 GB of 8.0 GB used. ..."
// → { ramGb, gpus: [{ name, vramGb }] }, or null when the text isn't in a form this knows.
export function parseResourceCheck(text) {
  if (typeof text !== 'string') return null
  const ram = /RAM:\s*[\d.]+\s*GB used of\s*([\d.]+)\s*GB/i.exec(text)
  if (!ram) return null
  const gpus = []
  for (const line of text.split(/\r?\n/)) {
    if (!/^\s*GPU\b/i.test(line)) continue
    const name = /\((.+?)\)\s*(?:;|$)/.exec(line) // "(Intel(R) UHD Graphics);" keeps its own brackets
    const vram = /video memory\s*[\d.]+\s*GB of\s*([\d.]+)\s*GB/i.exec(line)
    gpus.push({ name: name ? name[1].trim() : '', vramGb: vram ? Number(vram[1]) : 0 })
  }
  return { ramGb: Number(ram[1]), gpus }
}

// → { ok, problems: [plain words], card }
export function judge(reading) {
  const g = SPEC.gpu
  const problems = []
  const nvidia = reading.gpus.filter((x) => /nvidia/i.test(x.name))
  const best = nvidia.sort((a, b) => b.vramGb - a.vramGb)[0]
  if (!best) {
    const other = reading.gpus.find((x) => x.name)
    problems.push(`an NVIDIA graphics card with at least ${g.min_vram_words} of memory (${other ? `this PC has ${other.name}` : 'none was found'})`)
  } else if (best.vramGb * 1024 < g.min_vram_mb) {
    problems.push(`an NVIDIA graphics card with at least ${g.min_vram_words} of memory (the ${best.name} has ${Math.round(best.vramGb)} GB)`)
  }
  if (!(reading.ramGb * 1024 >= SPEC.ram.min_total_mb)) {
    problems.push(`at least ${SPEC.ram.words} of memory (RAM) (this PC has ${Math.round(reading.ramGb)} GB)`)
  }
  return { ok: problems.length === 0, problems, card: best ? best.name : null }
}

// The verdict for the tab: { state: 'ok' | 'cant' | 'unknown', problems, how, card, reason? }.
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
    found.push({ how: 'E.Mesh server check', ok: hw.ok, problems: hw.problems || [], card: hw.card || null })
  }
  if (!found.length) return { state: 'unknown', problems: [], how: 'none', reason, code }
  const bad = found.filter((f) => !f.ok)
  const problems = [...new Set(bad.flatMap((f) => f.problems))]
  return {
    state: bad.length ? 'cant' : 'ok',
    problems,
    how: found.map((f) => f.how).join(' + '),
    card: (found.find((f) => f.card) || {}).card || null,
  }
}

// The full list of needs, for the panel.
export function needsList() {
  return [
    `An NVIDIA graphics card with at least ${SPEC.gpu.min_vram_words} of memory`,
    `${SPEC.gpu.min_driver_words.charAt(0).toUpperCase()}${SPEC.gpu.min_driver_words.slice(1)}`,
    `${SPEC.ram.words} of memory (RAM) or more`,
    SPEC.windows.words,
    `${SPEC.disk.words.charAt(0).toUpperCase()}${SPEC.disk.words.slice(1)}`,
  ]
}
