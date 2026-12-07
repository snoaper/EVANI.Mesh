// Meshy's four-legged (quadruped) animation clips for E.Mesh, kept as local GLB files.
// 1. A quadruped dummy: E.Mesh's own test horse (TRELLIS, faces glTF +Z, under 380,000 triangles) rigged by Meshy with
//    animation_type "quadruped"; its skeleton's bone names are saved (dummy_quadruped.json), so E.Mesh can map clips by name.
// 2. The library's quadruped clips played on that rig, in batches of 20, most useful first: idle, walk, run (trot,
//    canter, gallop, sprint), jump, then the rest; horse first, then dog, wolf and the other animals.
// Never buys credits and never spends below the floor (default 300, the owner's "keep 300 spare"); listing is free.
// Resumable: library/animations/meshy/manifest_quadruped.json records everything; nothing done or in flight is paid twice.
// Usage: node tools/meshy/download_quad.mjs [--floor 300] [--batches N] [--dummy path.glb] [--list-only]
import fs from 'node:fs';
import { call, download } from './api.mjs';

const DIR = 'library/animations/meshy';
const CLIPS = DIR + '/clips_quadruped';
const MANIFEST = DIR + '/manifest_quadruped.json';
const DUMMY_STATE = DIR + '/dummy_quadruped.json';
const BATCH = 20;
const CLIP_COST = 3;
const RIG_COST = 5; // what the biped dummy's rig cost (README); checked again on the task itself
const args = process.argv.slice(2);
const opt = (n, d) => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : d; };
const FLOOR = Number(opt('--floor', 300));
const MAX_BATCHES = Number(opt('--batches', Infinity));
const LIST_ONLY = args.includes('--list-only');
const DUMMY_GLB = opt('--dummy', DIR + '/dummy_quadruped_mesh.glb');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);

const ANIMALS = ['horse', 'dog', 'wolf', 'cat', 'deer', 'fox', 'leopard', 'cattle', 'fawn', 'rabbit', 'turtle'];
export const KINDS = ['idle', 'walk', 'run', 'jump', 'other'];
export function kindOf(c) {
  const s = `${c.sub_category} ${c.name}`.toLowerCase();
  if (/jump|hop|pounce/.test(s) && !/end|loop/.test(s)) return 3;
  if (/get up|swim|back|left|right|turn|death|dead|lie|sit|sleep|roar|howl|eat|sniff|pet|stretch|cower|whip|cute|alert/.test(s)) return 4;
  if (/idle/.test(s)) return 0;
  if (/walk/.test(s)) return 1;
  if (/run|sprint|canter|gallop|trot/.test(s)) return 2;
  return 4;
}
function animalRank(c) { const i = ANIMALS.indexOf(String(c.category).toLowerCase()); return i < 0 ? 99 : i; }
export function order(clips) {
  return [...clips].sort((a, b) => kindOf(a) - kindOf(b) || animalRank(a) - animalRank(b) || a.action_id - b.action_id);
}

fs.mkdirSync(CLIPS, { recursive: true });
const man = fs.existsSync(MANIFEST) ? JSON.parse(fs.readFileSync(MANIFEST, 'utf8')) :
  { source: "Meshy animation library (api.meshy.ai), owner's account: four-legged (quadruped) clips", clips: [] };
const save = () => {
  man.updated = new Date().toISOString();
  fs.writeFileSync(MANIFEST + '.tmp', JSON.stringify(man, null, 1));
  for (let i = 0; ; i++) {
    try { fs.renameSync(MANIFEST + '.tmp', MANIFEST); return; } catch (e) {
      if (i >= 40) throw e;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 250);
    }
  }
};

// ---- the list (free)
const lib = await call('GET', '/openapi/v1/animations/library');
const quads = lib.filter((a) => a.rig_type === 'quadruped');
const byId = new Map(man.clips.map((c) => [c.action_id, c]));
for (const a of quads) {
  const c = byId.get(a.action_id) || { action_id: a.action_id, status: 'todo', credits: 0, tries: 0 };
  Object.assign(c, { name: a.name, key: a.key, category: a.category, sub_category: a.sub_category, preview_url: a.preview_url });
  if (!byId.has(a.action_id)) { man.clips.push(c); byId.set(a.action_id, c); }
}
man.clips = order(man.clips);
man.clips.forEach((c, i) => { c.priority = i + 1; c.priority_group = KINDS[kindOf(c)]; });
man.library_total = lib.length;
man.quadruped_total = quads.length;
man.order = 'idle, walk, run (trot, canter, gallop, sprint), jump, then the rest; horse, dog, wolf, cat, deer, fox, leopard, cow, fawn, rabbit, turtle';
man.licence_note = "Meshy Terms of Use (read 2026-12-07): s3.1 licenses Meshy's animations and rigs ('Service Assets') only as " +
  "incorporated into and necessary to use your own output; s3.2: on a paid plan you own your output, on the free plan Meshy " +
  'owns it and you may use it under CC BY 4.0 with credit to Meshy. The terms say nothing specific about the animation library. ' +
  "Keep these clips local to E.Mesh; don't publish or share them on their own.";
save();
if (LIST_ONLY) { log(`listed ${quads.length} quadruped clips`); process.exit(0); }

// ---- credits: what can be spent above the floor
const bal = await call('GET', '/openapi/v1/balance');
const resets = bal.monthly_resets_at ? new Date(bal.monthly_resets_at).toISOString().slice(0, 10) : null;
const stop = (reason) => {
  man.stopped = { reason, balance: bal.balance, floor: FLOOR, at: new Date().toISOString(), credits_reset: resets,
    next: `run again after the credit reset${resets ? ` (${resets})` : ''}: node tools/meshy/download_quad.mjs --floor ${FLOOR}` };
  save();
  log(`stopping: ${reason} (balance ${bal.balance}, floor ${FLOOR}${resets ? `, credits reset ${resets}` : ''})`);
};

// ---- 1. the quadruped dummy rig
const st = fs.existsSync(DUMMY_STATE) ? JSON.parse(fs.readFileSync(DUMMY_STATE, 'utf8')) : {};
const saveDummy = () => fs.writeFileSync(DUMMY_STATE, JSON.stringify(st, null, 2));
if (!st.rig_done) {
  if (!st.rig_task_id) {
    if (bal.balance - FLOOR < RIG_COST + CLIP_COST) { stop('credit floor: not enough for the four-legged dummy rig and a clip'); process.exit(0); }
    if (!fs.existsSync(DUMMY_GLB)) { stop(`no dummy model at ${DUMMY_GLB}`); process.exit(1); }
    const uri = 'data:model/gltf-binary;base64,' + fs.readFileSync(DUMMY_GLB).toString('base64');
    const r = await call('POST', '/openapi/v1/rigging', { model_url: uri, animation_type: 'quadruped' });
    st.rig_task_id = r.result; saveDummy();
    log('rig task', st.rig_task_id);
  }
  for (;;) {
    const t = await call('GET', '/openapi/v1/rigging/' + st.rig_task_id);
    if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) {
      st.rig_credits = t.consumed_credits;
      if (t.status !== 'SUCCEEDED') { st.rig_error = JSON.stringify(t.task_error || t.status).slice(0, 300); saveDummy(); stop('the four-legged rig failed'); process.exit(1); }
      await download(t.result.rigged_character_glb_url, DIR + '/dummy_quadruped_rigged.glb');
      if (t.result.rigged_character_fbx_url) await download(t.result.rigged_character_fbx_url, DIR + '/dummy_quadruped_rigged.fbx');
      st.rig_done = true; saveDummy();
      break;
    }
    await sleep(8000);
  }
}
// the dummy's bone names, in skin order (E.Mesh maps clips onto its own quadruped skeleton by these)
if (!st.bones && fs.existsSync(DIR + '/dummy_quadruped_rigged.glb')) {
  const b = fs.readFileSync(DIR + '/dummy_quadruped_rigged.glb');
  const j = JSON.parse(b.slice(20, 20 + b.readUInt32LE(12)).toString('utf8'));
  st.bones = (j.skins && j.skins[0] ? j.skins[0].joints : []).map((i) => j.nodes[i].name);
  saveDummy();
  log('dummy bones:', st.bones.join(', '));
}
man.rig_task_id = st.rig_task_id; man.dummy = 'dummy_quadruped_rigged.glb'; man.bones = st.bones || null;
save();

// ---- 2. the clips (same batching and bookkeeping as download_anims.mjs)
function glbInfo(file) {
  const b = fs.readFileSync(file);
  const j = JSON.parse(b.slice(20, 20 + b.readUInt32LE(12)).toString('utf8'));
  let dur = 0, frames = 0;
  for (const an of j.animations || []) for (const s of an.samplers) {
    const acc = j.accessors[s.input];
    if (acc.max && acc.max[0] > dur) dur = acc.max[0];
    if (acc.count > frames) frames = acc.count;
  }
  return { duration: Math.round(dur * 1000) / 1000, frames, clip_names: (j.animations || []).map((a) => a.name) };
}
async function finish(c, t) {
  c.task_id = t.id; c.credits = t.consumed_credits || 0;
  if (t.status !== 'SUCCEEDED') { c.status = 'failed'; c.error = JSON.stringify(t.task_error || t.status).slice(0, 300); return; }
  const file = `clips_quadruped/${String(c.action_id).padStart(4, '0')}_${c.key}.glb`;
  const bytes = await download(t.result.animation_glb_url, DIR + '/' + file);
  Object.assign(c, { file, bytes, ...glbInfo(DIR + '/' + file), status: 'done', error: undefined });
}
let batches = 0;
for (;;) {
  for (const c of man.clips.filter((c) => c.task_id && c.status === 'sent')) {
    const t = await call('GET', '/openapi/v1/animations/' + c.task_id);
    if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) await finish(c, t);
  }
  save();
  const queue = man.clips.filter((c) => c.status === 'todo' || (c.status === 'failed' && (c.tries || 0) < 2));
  if (!queue.length) { log('nothing left to do'); delete man.stopped; save(); break; }
  if (batches >= MAX_BATCHES) { log('batch limit reached'); break; }
  if (fs.existsSync(DIR + '/STOP')) { log('STOP file found'); break; }
  const now = (await call('GET', '/openapi/v1/balance')).balance;
  bal.balance = now;
  const afford = Math.floor((now - FLOOR) / CLIP_COST);
  if (afford <= 0) { stop('credit floor'); break; }
  const batch = queue.slice(0, Math.min(BATCH, afford));
  batches++;
  log(`batch ${batches}: ${batch.length} clips (balance ${now}) ${batch[0].name} ...`);
  const live = [];
  for (const c of batch) {
    try {
      const r = await call('POST', '/openapi/v1/animations', { rig_task_id: man.rig_task_id, action_id: c.action_id });
      c.task_id = r.result; c.status = 'sent'; c.tries = (c.tries || 0) + 1; live.push(c); save();
    } catch (e) {
      c.tries = (c.tries || 0) + 1; c.status = 'failed'; c.error = e.message.slice(0, 300);
      if (e.status === 402) { save(); stop('out of credits'); process.exit(0); }
    }
    await sleep(300);
  }
  while (live.length) {
    await sleep(6000);
    for (const c of [...live]) {
      const t = await call('GET', '/openapi/v1/animations/' + c.task_id);
      if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) {
        try { await finish(c, t); } catch (e) { c.status = 'failed'; c.error = 'download: ' + e.message; }
        live.splice(live.indexOf(c), 1);
      }
    }
    save();
  }
}
const done = man.clips.filter((c) => c.status === 'done');
log(`DONE ${done.length}/${man.clips.length} quadruped clips, credits ${man.clips.reduce((s, c) => s + (c.credits || 0), 0)}`);
