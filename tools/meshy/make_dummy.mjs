// Make and rig the plain mannequin dummy with Meshy. Resumable: state in library/animations/meshy/dummy.json
import fs from 'node:fs';
import { call, download } from './api.mjs';
const DIR = 'library/animations/meshy';
const STATE = DIR + '/dummy.json';
const st = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, 'utf8')) : {};
const save = () => fs.writeFileSync(STATE, JSON.stringify(st, null, 2));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function poll(path) {
  for (;;) {
    const t = await call('GET', path);
    process.stdout.write(`  ${t.status} ${t.progress ?? ''}%\r`);
    if (['SUCCEEDED', 'FAILED', 'CANCELED'].includes(t.status)) { console.log(); return t; }
    await sleep(8000);
  }
}
if (!st.text_task_id) {
  const t = await call('POST', '/openapi/v2/text-to-3d', {
    prompt: 'A plain featureless wooden artist mannequin dummy, full body humanoid, standing in a T-pose with arms straight out to the sides and clear of the body, legs slightly apart, smooth simple body, no clothes, no props, no hair, neutral proportions',
    ai_model: 'meshy-6-lite', texture_model: 'meshy-6-lite', pose_mode: 't-pose',
    should_remesh: true, target_polycount: 20000, target_formats: ['glb'],
    texture_prompt: 'plain light grey matte mannequin surface',
  });
  st.text_task_id = t.id || t.result; save();
  console.log('text task', st.text_task_id);
}
if (!st.text_done) {
  const t = await poll('/openapi/v2/tasks/' + st.text_task_id);
  if (t.status !== 'SUCCEEDED') { console.log('text failed', JSON.stringify(t.task_error)); process.exit(1); }
  st.text_credits = t.consumed_credits; st.text_done = true;
  await download(t.output?.model_urls?.glb || t.model_urls?.glb, DIR + '/dummy_mesh.glb');
  save();
}
if (!st.rig_task_id) {
  const r = await call('POST', '/openapi/v1/rigging', { input_task_id: st.text_task_id, height_meters: 1.75 });
  st.rig_task_id = r.result; save(); console.log('rig task', st.rig_task_id);
}
if (!st.rig_done) {
  const t = await poll('/openapi/v1/rigging/' + st.rig_task_id);
  if (t.status !== 'SUCCEEDED') { console.log('rig failed', JSON.stringify(t.task_error)); process.exit(1); }
  st.rig_credits = t.consumed_credits; st.rig_done = true;
  await download(t.result.rigged_character_glb_url, DIR + '/dummy_rigged.glb');
  await download(t.result.rigged_character_fbx_url, DIR + '/dummy_rigged.fbx');
  save();
}
console.log(JSON.stringify(st, null, 1));
