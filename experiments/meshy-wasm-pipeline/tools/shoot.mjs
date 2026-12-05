// Headless, muted screenshots of the WASM viewer and the three.js reference at identical camera / clip / time.
// usage: node shoot.mjs <version dir, e.g. v1> <modelUrl> <outDir> <poses json> [lods comma list]
// poses: [{"name":"still","clip":null,"clipIndex":-1,"t":0},{"name":"walk_0.5","clip":"Walk","clipIndex":2,"t":0.5}]
import { chromium } from 'playwright-core';
import fs from 'node:fs';
import path from 'node:path';

const [version, modelUrl, outDir, posesJson, lodsArg] = process.argv.slice(2);
const poses = JSON.parse(posesJson);
const lods = lodsArg ? lodsArg.split(',') : ['0'];
const BASE = 'http://127.0.0.1:8960';
const PROFILE = 'C:/VibeArea/EVANI.Mesh/.evani/tmp/meshy-wasm/profile2'; // the first profile got into a state where pages stalled
fs.mkdirSync(outDir, { recursive: true });
fs.mkdirSync(PROFILE, { recursive: true });

const ctx = await chromium.launchPersistentContext(PROFILE, {
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--headless=new', '--mute-audio', '--enable-gpu', '--ignore-gpu-blocklist'],
  viewport: { width: 1280, height: 800 },
  deviceScaleFactor: 1,
});
const log = [];
const page = await ctx.newPage();
page.on('console', (m) => log.push(`[${m.type()}] ${m.text()}`));
page.on('pageerror', (e) => log.push(`[pageerror] ${e.message}`));

// Test-only instrumentation injected from outside (the viewer file itself is NOT modified):
//  - requestAnimationFrame becomes manual stepping, so every shot is one exact frame at a chosen time
//  - the wasm exports are wrapped so the harness picks the clip index and time
await page.addInitScript(() => {
  if (!location.pathname.endsWith('/web/index.html')) return; // only the WASM viewer, never the three.js reference
  window.__cbs = [];
  window.__t = 0;
  window.__clip = -1;
  window.__calls = 0;
  window.__marks = [];
  const mark = (m) => window.__marks.push([m, Math.round(performance.now())]);
  window.requestAnimationFrame = (cb) => { if (!window.__cbs.length && !window.__firstRaf) { window.__firstRaf = 1; mark('first frame requested'); } window.__cbs.push(cb); return 1; };
  const cib = window.createImageBitmap.bind(window);
  window.createImageBitmap = async (...a) => { mark('image decode start'); const r = await cib(...a); mark('image decode end'); return r; };
  window.__step = () => { const c = window.__cbs; window.__cbs = []; c.forEach((cb) => cb(window.__t * 1000)); };
  const realNow = performance.now.bind(performance);
  performance.now = () => (window.__freezeNow ? window.__t * 1000 : realNow());
  const orig = WebAssembly.instantiateStreaming;
  WebAssembly.instantiateStreaming = async (...a) => {
    mark('wasm fetch+compile start');
    const r = await orig(...a);
    mark('wasm instantiated');
    const ex = r.instance.exports;
    const w = { ...ex };
    const clip = () => (window.__clip < 0 ? 0x7fffffff : window.__clip);
    if (ex.update_scene) w.update_scene = (_a, _t, s) => { window.__calls++; return ex.update_scene(clip(), window.__t, s); };
    if (ex.update_scene_blended) {
      // v0.2 passes a 6th skin argument; the fixed build takes 5 (it updates every skin at once)
      w.update_scene_blended = (...a) => { window.__calls++; return ex.update_scene_blended(clip(), window.__t, clip(), window.__t, 0, ...a.slice(5)); };
    }
    window.__wasm = ex;
    return { module: r.module, instance: { exports: w } };
  };
});

const viewerUrl = `${BASE}/exp/${version}/web/index.html`;
// VARIANT=nobloom: serve the viewer with its bloom weight set to 0 (test-only, swapped in by the browser; file untouched)
const variant = process.env.VARIANT || '';
// VARIANT may combine: nobloom, noemissive (e.g. "noemissive-nobloom")
if (variant) {
  await page.route(viewerUrl, async (route) => {
    const resp = await route.fetch();
    let html = await resp.text();
    if (variant.includes('nobloom')) html = html.replace('texture(u_bloomTex, v_uv).rgb * 0.65', 'texture(u_bloomTex, v_uv).rgb * 0.0');
    if (variant.includes('noemissive')) html = html.replace('* u_emissiveFactor * u_emissiveStrength;', '* u_emissiveFactor * 0.0;');
    await route.fulfill({ response: resp, body: html });
  });
}
const tag = variant ? `${version}-${variant}` : version;
// REF_ONLY=1: skip the viewer (its shots already exist) and take only the three.js shots; AABB='[...]' gives
// the v0.2 framing box (from dump_wasm meta.json) so the camera matches.
const refOnly = process.env.REF_ONLY === '1';
const t0 = Date.now();
if (!refOnly) {
  await page.goto(viewerUrl);
  // polling:'raf' (Playwright's default) never ticks here, because requestAnimationFrame is replaced above
  await page.waitForFunction(() => window.__cbs.length > 0, null, { timeout: 1200000, polling: 200 }).catch((e) => log.push('wait: ' + e.message));
}
const loadMs = refOnly ? null : Date.now() - t0;
const info = refOnly ? { aabb: process.env.AABB ? JSON.parse(process.env.AABB) : null, names: [] } : await page.evaluate(() => {
  const gl = document.createElement('canvas').getContext('webgl2');
  const d = gl.getExtension('WEBGL_debug_renderer_info');
  const ex = window.__wasm;
  let aabb = null;
  if (ex && ex.get_scene_aabb_ptr) aabb = Array.from(new Float32Array(ex.memory.buffer, ex.get_scene_aabb_ptr(), 6));
  const names = [];
  if (ex && ex.get_anim_name_ptr) {
    for (let i = 0; i < ex.get_anim_count(); i++) {
      names.push(new TextDecoder().decode(new Uint8Array(ex.memory.buffer, ex.get_anim_name_ptr(i), ex.get_anim_name_len(i))));
    }
  }
  return {
    renderer: d ? gl.getParameter(d.UNMASKED_RENDERER_WEBGL) : '?',
    maxVertexUniformVectors: gl.getParameter(gl.MAX_VERTEX_UNIFORM_VECTORS),
    floatRT: !!gl.getExtension('EXT_color_buffer_float'),
    marks: window.__marks, aabb, names, wasmMemoryMB: ex ? ex.memory.buffer.byteLength / 1048576 : 0,
  };
});

// The camera each viewer uses on its first frame (values copied from its index.html).
let cam;
if (info.aabb) {
  const a = info.aabb;
  const c = [(a[0] + a[3]) / 2, (a[1] + a[4]) / 2, (a[2] + a[5]) / 2];
  const r = Math.max(0.1, Math.hypot(a[3] - a[0], a[4] - a[1], a[5] - a[2]) * 0.5);
  const d = r * 2.6, yaw = 0.35, pitch = 0.15;
  cam = {
    eye: [c[0] + d * Math.cos(pitch) * Math.sin(yaw), c[1] + d * Math.sin(pitch), c[2] + d * Math.cos(pitch) * Math.cos(yaw)],
    target: c, near: r * 0.02, far: r * 50, bg: [0.178, 0.238, 0.303], // v0.2 clear colour after its tone map + gamma
  };
} else {
  const d = 2.4, yaw = 0.4, pitch = 0.2;
  cam = {
    eye: [d * Math.cos(pitch) * Math.sin(yaw), d * Math.sin(pitch), d * Math.cos(pitch) * Math.cos(yaw)],
    target: [0, 0, 0], near: 0.05, far: 100, bg: [0.09, 0.11, 0.14],
  };
}

const results = [];
for (const lod of refOnly ? [] : lods) {
  if (await page.$('#lodSelect')) await page.selectOption('#lodSelect', lod);
  for (const p of poses) {
    await page.evaluate(({ clip, t }) => { window.__clip = clip; window.__t = t; window.__freezeNow = true; window.__step(); }, { clip: p.clipIndex ?? -1, t: p.t });
    const stats = await page.$eval('#stats', (e) => e.textContent).catch(() => '');
    const f = path.join(outDir, `${tag}_${p.name}_lod${lod}_wasm.png`);
    await page.screenshot({ path: f });
    results.push({ lod, pose: p.name, wasm: f, stats });
  }
}

fs.writeFileSync(path.join(outDir, `${tag}_shots.json`), JSON.stringify({ version, viewerUrl, loadMs, info, results, log }, null, 2));
// close the heavy viewer page first: with it open, the reference page starved in the shared browser
await page.close();
// three.js reference of the ORIGINAL .glb
const ref = await ctx.newPage();
ref.on('console', (m) => log.push(`[ref ${m.type()}] ${m.text()}`));
ref.on('pageerror', (e) => log.push(`[ref pageerror] ${e.message}`));
const qs = new URLSearchParams({ model: modelUrl, eye: cam.eye.join(','), target: cam.target.join(','), cam: [45.0, cam.near, cam.far].join(','), bg: cam.bg.join(',') });
await ref.goto(`${BASE}/exp/tools/three-ref.html?${qs}`);
const tr0 = Date.now();
await ref.waitForFunction(() => window.__ready, null, { timeout: Number(process.env.REF_TIMEOUT || 300000) }).catch((e) => { log.push('ref wait: ' + e.message); });
if (!(await ref.evaluate(() => !!window.__ready))) { console.error('REFERENCE PAGE NOT READY', ref.url(), JSON.stringify(log, null, 1)); process.exit(3); }
const refLoadMs = Date.now() - tr0;
for (const p of poses) {
  const r = await ref.evaluate(({ clip, t }) => window.__setPose(clip, t), { clip: p.clip, t: p.t });
  const f = path.join(outDir, `${tag}_${p.name}_three.png`);
  await ref.screenshot({ path: f });
  results.push({ pose: p.name, three: f, threeTris: r.tris, threeClips: r.clips });
}
await ctx.close();
const out = { version, viewerUrl, loadMs, refLoadMs, info, cam, results, log: log.slice(0, 40) };
fs.writeFileSync(path.join(outDir, `${tag}_shots.json`), JSON.stringify(out, null, 2));
console.log(JSON.stringify({ loadMs, refLoadMs, info, results: results.map((r) => [r.lod, r.pose, r.stats]), log: log.slice(0, 15) }, null, 1));
