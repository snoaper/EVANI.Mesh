// Download Meshy library animations for the rigged dummy, in batches of 20.
// Resumable: library/animations/meshy/manifest.json records every clip; done ones are never re-sent.
// Usage: node tools/meshy/download_anims.mjs [--floor 980] [--batches N]
import fs from 'node:fs';
import { call, download } from './api.mjs';

const DIR = 'library/animations/meshy';
const CLIPS = DIR + '/clips';
const MANIFEST = DIR + '/manifest.json';
const BATCH = 20;
const COST = 3;
const args = process.argv.slice(2);
const opt = (n, d) => { const i = args.indexOf(n); return i >= 0 ? Number(args[i + 1]) : d; };
const FLOOR = opt('--floor', 0);
const MAX_BATCHES = opt('--batches', Infinity);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);

fs.mkdirSync(CLIPS, { recursive: true });
const dummy = JSON.parse(fs.readFileSync(DIR + '/dummy.json', 'utf8'));

let man = fs.existsSync(MANIFEST) ? JSON.parse(fs.readFileSync(MANIFEST, 'utf8')) : null;
const lib = await call('GET', '/openapi/v1/animations/library');
const bipeds = lib.filter((a) => a.rig_type === 'biped');
if (!man) man = { source: 'Meshy animation library (api.meshy.ai), owner\'s account', rig_task_id: dummy.rig_task_id, dummy: 'dummy_rigged.glb', clips: [] };
man.library_total = lib.length; man.biped_total = bipeds.length;
man.skipped_quadruped = lib.length - bipeds.length;
const byId = new Map(man.clips.map((c) => [c.action_id, c]));
for (const a of bipeds) {
  const c = byId.get(a.action_id) || { action_id: a.action_id, status: 'todo', credits: 0, tries: 0 };
  Object.assign(c, { name: a.name, key: a.key, category: a.category, sub_category: a.sub_category, preview_url: a.preview_url });
  if (!byId.has(a.action_id)) { man.clips.push(c); byId.set(a.action_id, c); }
}
// Saved through a temp file; Windows may hold the manifest for a moment (an indexer, a reader), so retry.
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
man.order = 'priority: ' + 'core locomotion (plain) > fighting > jumping, climbing and acrobatics > locomotion variants > everyday actions > emotes and gestures > dances and other; plain versions before variants';
save();

// Priority order (the owner: "most used animations first"; "we like fighting, jumping and climbing
// acrobatics, sword fighting, boxing"): 1 core locomotion, 2 all fighting, 3 jumping, climbing and
// acrobatics, 4 locomotion variants, 5 everyday actions, 6 emotes and gestures, 7 dances and the rest. Inside a tier the plain
// version comes before its variants (fewer words, no number, no "with ...", no male/female split).
const CORE_SUB = new Set(['Idle', 'Walking', 'Running', 'TurningAround', 'CrouchWalking', 'Swimming']);
const CORE_WORDS = /^(idle|walk|run|jog|sprint|strafe|jump|fall|land|crouch|crawl|climb|ladder)/i;
const ACRO_SUB = new Set(['Jumping', 'Climbing', 'HangingfromLedge', 'FallingFreely', 'PerformingStunt', 'VaultingOverObstacle']);
const EVERYDAY_SUB = new Set(['PickingUpItem', 'Pushing', 'Interacting', 'Transitioning', 'Drinking', 'LookingAround', 'Sleeping', 'WorkingOut']);
// Locomotion variants (props, moods, styles) wait until after fighting and acrobatics: with the credits
// there are, the plain moves plus everything the owner likes fit; the variants come after.
const VARIANT = /torch|rifle|gun|weapon|sword|axe|pistol|\bbow\b|shield|spear|injur|drunk|zombie|wounded|limp|sneak|stage|catwalk|funky|hot walk|swagger|stylish|happy|sad|old|elderly|proud|tired|angry|cautious/i;
export const TIERS = ['core locomotion', 'fighting', 'jumping, climbing and acrobatics', 'locomotion variants', 'everyday actions', 'emotes and gestures', 'dances and other'];
export function tier(c) {
  const core = CORE_SUB.has(c.sub_category) && c.category !== 'Fighting' ||
    ACRO_SUB.has(c.sub_category) && CORE_WORDS.test(c.name) && !/attempt/i.test(c.name);
  if (core) return plainness(c) >= 4 || VARIANT.test(c.name) ? 3 : 0;
  if (c.category === 'Fighting') return 1;
  if (ACRO_SUB.has(c.sub_category)) return 2;
  if (EVERYDAY_SUB.has(c.sub_category)) return 4;
  if (c.sub_category === 'Acting') return 5;
  return 6;
}
function plainness(c) {
  const n = c.name;
  let score = n.split(/\s+/).length;
  if (/\d/.test(n)) score += 3;
  if (/\bwith\b|\bwhile\b/i.test(n)) score += 3;
  if (/\b(male|female|woman|man)\b/i.test(n)) score += 2;
  return score;
}
function order() {
  for (const c of man.clips) { c.priority_tier = tier(c); c.priority_group = TIERS[c.priority_tier]; }
  return [...man.clips].sort((a, b) => a.priority_tier - b.priority_tier || plainness(a) - plainness(b) || a.action_id - b.action_id);
}

function glbInfo(file) {
  const b = fs.readFileSync(file);
  const len = b.readUInt32LE(12);
  const j = JSON.parse(b.slice(20, 20 + len).toString('utf8'));
  let dur = 0, frames = 0;
  for (const an of j.animations || []) for (const s of an.samplers) {
    const acc = j.accessors[s.input];
    if (acc.max && acc.max[0] > dur) dur = acc.max[0];
    if (acc.count > frames) frames = acc.count;
  }
  return { duration: Math.round(dur * 1000) / 1000, frames, clip_names: (j.animations || []).map((a) => a.name) };
}

async function finish(c, t) {
  c.task_id = t.id;
  c.credits = t.consumed_credits || 0;
  if (t.status !== 'SUCCEEDED') { c.status = 'failed'; c.error = JSON.stringify(t.task_error || t.status).slice(0, 300); return; }
  const file = `clips/${String(c.action_id).padStart(4, '0')}_${c.key}.glb`;
  const bytes = await download(t.result.animation_glb_url, DIR + '/' + file);
  Object.assign(c, { file, bytes, ...glbInfo(DIR + '/' + file), status: 'done', error: undefined });
}

async function runBatch(list) {
  const live = [];
  for (const c of list) {
    try {
      const r = await call('POST', '/openapi/v1/animations', { rig_task_id: man.rig_task_id, action_id: c.action_id });
      c.task_id = r.result; c.status = 'sent'; c.tries = (c.tries || 0) + 1; live.push(c);
      save(); // recorded at once, so an interruption never pays for it twice
    } catch (e) {
      if (c.task_id && c.status === 'sent') { live.push(c); continue; } // sent and paid: only the save failed
      c.tries = (c.tries || 0) + 1; c.status = 'failed'; c.error = e.message.slice(0, 300);
      if (e.status === 402) { save(); throw e; }
    }
    await sleep(300);
  }
  save();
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

let batches = 0;
for (;;) {
  // Pending work: never-tried first, then a single retry of anything that failed once.
  const queue = order().filter((c) => c.status === 'todo' || c.status === 'sent' && !c.task_id || (c.status === 'failed' && (c.tries || 0) < 2));
  // A clip left 'sent' by an interruption: re-poll its task instead of paying again.
  for (const c of man.clips.filter((c) => c.task_id && (c.status === 'sent' || c.status === 'failed' && /EPERM|EBUSY/.test(c.error || '')))) {
    const t = await call('GET', '/openapi/v1/animations/' + c.task_id);
    if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) await finish(c, t);
  }
  save();
  if (!queue.length) { log('nothing left to do'); break; }
  if (batches >= MAX_BATCHES) { log('batch limit reached'); break; }
  if (fs.existsSync(DIR + '/STOP')) { log('STOP file found'); break; }
  const bal = (await call('GET', '/openapi/v1/balance')).balance;
  const afford = Math.floor((bal - FLOOR) / COST);
  if (afford <= 0) { log(`stopping: balance ${bal}, floor ${FLOOR}`); man.stopped = { reason: 'credit floor', balance: bal, floor: FLOOR, at: new Date().toISOString() }; save(); break; }
  const batch = queue.slice(0, Math.min(BATCH, afford));
  batches++;
  log(`batch ${batches}: ${batch.length} clips (balance ${bal}) ${batch[0].category}/${batch[0].name} ...`);
  try { await runBatch(batch); } catch (e) { log('stopped:', e.message); break; }
  const done = man.clips.filter((c) => c.status === 'done').length;
  const failed = batch.filter((c) => c.status === 'failed').map((c) => `${c.action_id}:${c.error}`);
  log(`batch ${batches} finished: total done ${done}/${man.clips.length}` + (failed.length ? ` failed: ${failed.join(' | ')}` : ''));
}
const done = man.clips.filter((c) => c.status === 'done');
log(`DONE ${done.length}/${man.clips.length}, credits ${man.clips.reduce((s, c) => s + (c.credits || 0), 0)}, bytes ${done.reduce((s, c) => s + (c.bytes || 0), 0)}`);
