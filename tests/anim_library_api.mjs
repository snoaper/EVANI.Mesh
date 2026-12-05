// Fits library animations to models through E.Mesh's HTTP API and waits for them; prints each clip's checks.
//   node tests/anim_library_api.mjs http://127.0.0.1:8932 <model id>[,<model id>...] <clip id>[,<clip id>...]
// Exits 1 if a fit fails, a check is out of bounds (feet under the ground, pinned feet sliding) or the
// animated GLB does not hold the picked clips. Use a test server with copied models (see README).
const [base, models, clips] = process.argv.slice(2)
const ids = clips.split(',').map(Number)
const get = async (p) => (await fetch(base + p)).json()
const post = async (p, body) => {
  const r = await fetch(base + p, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
  const j = await r.json()
  if (!r.ok) throw new Error(`${p}: ${j.error || r.status}`)
  return j
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let bad = 0
const t0 = Date.now()
for (const mid of models.split(',')) await post(`/api/models/${mid}/anims`, { add: ids })
for (;;) {
  const all = await get('/api/models')
  const mine = all.filter((m) => models.split(',').includes(m.id))
  if (mine.every((m) => m.state !== 'queued' && m.state !== 'running')) break
  if (Date.now() - t0 > 15 * 60 * 1000) throw new Error('timed out')
  await sleep(3000)
}
const lib = await get('/api/animlib')
const names = new Map(lib.clips.map((c) => [c.id, c.name]))
for (const m of (await get('/api/models')).filter((x) => models.split(',').includes(x.id))) {
  console.log(`${m.name}: ${m.state}${m.error ? ` (${m.error})` : ''} in ${Math.round((Date.now() - t0) / 1000)} s`)
  if (m.state !== 'done') { bad++; continue }
  const reports = (m.result.anim || {}).reports || {}
  for (const [name, r] of Object.entries(reports)) {
    const ok = r.ankle_drop_max < 0.03 && r.pinned_slide_max < 0.02
    if (!ok) bad++
    console.log(`  ${ok ? 'ok ' : 'BAD'} ${name.padEnd(20)} ${r.frames} frames, scale ${r.scale}, planted ${r.planted_frames}, pinned slide ${r.pinned_slide_max} H/frame, ankle drop ${r.ankle_drop_max} H, arms turned out on ${r.arm_fixed_frames} frames`)
  }
  const missing = ids.filter((id) => !m.files[`clip${id}`])
  if (missing.length || !m.files.riglib) { bad++; console.log('  missing:', missing, m.files.riglib ? '' : 'no animated_library.glb') }
  else console.log(`  animated_library.glb: ${(m.sizes.riglib / 1048576).toFixed(1)} MB with ${ids.map((i) => names.get(i)).join(', ')}`)
}
process.exit(bad ? 1 : 0)
