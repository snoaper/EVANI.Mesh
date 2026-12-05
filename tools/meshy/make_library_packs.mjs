// Build the Evani-library packs from the downloaded Meshy animation clips (no network, no API key).
//   node tools/meshy/make_library_packs.mjs [outDir]
// Reads library/animations/meshy/manifest.json, copies the finished clips into packs of under 200 MB
// (the library's cap for an asset), and writes each pack's manifest slice, README, LICENSE and evani.json.
// The preview picture comes from make_preview.py. It uploads nothing.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = path.join(root, 'library', 'animations', 'meshy');
const out = path.resolve(process.argv[2] || path.join(root, 'outputs', 'meshy-anim-library'));
const manifest = JSON.parse(fs.readFileSync(path.join(src, 'manifest.json'), 'utf8'));

const PACKS = [
  { id: 'fighting-melee-magic', title: 'Meshy Animations: Fighting, Weapons and Magic',
    tagline: 'Sword and weapon attacks, blocks, spells, hits and deaths: biped clips for a Mixamo-style rig.',
    tags: ['animation', 'fighting', 'sword', 'combat', 'biped', 'glb'],
    pick: c => c.category === 'Fighting' && ['AttackingwithWeapon', 'Blocking', 'CastingSpell', 'Dying', 'GettingHit'].includes(c.sub_category) },
  { id: 'fighting-boxing-transitions', title: 'Meshy Animations: Boxing, Punching and Fight Moves',
    tagline: 'Punches, boxing combos and fight stance changes: biped clips for a Mixamo-style rig.',
    tags: ['animation', 'boxing', 'punching', 'combat', 'biped', 'glb'],
    pick: c => c.category === 'Fighting' && ['Punching', 'Transitioning'].includes(c.sub_category) },
  { id: 'locomotion', title: 'Meshy Animations: Walk, Run, Swim and Turn',
    tagline: 'Walking, running, swimming and turning-around loops for a Mixamo-style biped rig.',
    tags: ['animation', 'walk', 'run', 'locomotion', 'biped', 'glb'],
    pick: c => c.category === 'WalkAndRun' },
  { id: 'acrobatics-body', title: 'Meshy Animations: Jumping, Climbing, Acrobatics and Acting',
    tagline: 'Jumps, climbs, ledge hangs, vaults, falls, stunts and acting poses for a Mixamo-style biped rig.',
    tags: ['animation', 'jumping', 'climbing', 'acrobatics', 'biped', 'glb'],
    pick: c => c.category === 'BodyMovements' },
  { id: 'daily-dance', title: 'Meshy Animations: Everyday Actions and Dances',
    tagline: 'Idles, looking around, interacting and 33 dances for a Mixamo-style biped rig.',
    tags: ['animation', 'dance', 'idle', 'emote', 'biped', 'glb'],
    pick: c => c.category === 'DailyActions' || c.category === 'Dancing' },
];

const done = manifest.clips.filter(c => c.status === 'done' && fs.existsSync(path.join(src, c.file)));
const MB = n => (n / 1048576).toFixed(1);
const summary = [];
const claimed = new Set();

fs.mkdirSync(out, { recursive: true });
for (const p of PACKS) {
  const dir = path.join(out, p.id);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(path.join(dir, 'clips'), { recursive: true });
  const clips = done.filter(p.pick);
  let bytes = 0;
  const rows = clips.map(c => {
    if (claimed.has(c.action_id)) throw new Error('clip in two packs: ' + c.file);
    claimed.add(c.action_id);
    fs.copyFileSync(path.join(src, c.file), path.join(dir, c.file));
    bytes += c.bytes;
    return { action_id: c.action_id, name: c.name, key: c.key, category: c.category, sub_category: c.sub_category,
      file: c.file, duration: c.duration, frames: c.frames, fps: 30, clip_names: c.clip_names, bytes: c.bytes };
  });
  fs.copyFileSync(path.join(src, 'dummy_rigged.glb'), path.join(dir, 'dummy_rigged.glb'));
  const total = bytes + fs.statSync(path.join(src, 'dummy_rigged.glb')).size;
  const cats = {};
  for (const r of rows) { const k = `${r.category} / ${r.sub_category}`; cats[k] = (cats[k] || 0) + 1; }
  fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify({
    pack: p.id, title: p.title, source: 'Meshy animation library (api.meshy.ai), generated on the owner\'s Meshy account',
    reference_rig: 'dummy_rigged.glb', rig: 'Meshy biped, 24 bones, Mixamo-style names', fps: 30,
    count: rows.length, categories: cats, clips: rows }, null, 1));
  fs.writeFileSync(path.join(dir, 'LICENSE'), license());
  fs.writeFileSync(path.join(dir, 'README.md'), readme(p, rows, cats, total));
  fs.writeFileSync(path.join(dir, 'evani.json'), JSON.stringify({
    name: p.title, kind: 'asset', tagline: p.tagline, tags: p.tags, licence: 'CC-BY-4.0',
    origin: { type: 'own' },
    credits: ['Animations from the Meshy animation library (https://www.meshy.ai), generated on the owner\'s Meshy account'],
    description: description(p, rows, cats) }, null, 1));
  summary.push({ id: p.id, clips: rows.length, mib: MB(total), cats });
}
const missing = done.filter(c => !claimed.has(c.action_id));
if (missing.length) throw new Error('clips in no pack: ' + missing.length);
console.log(JSON.stringify(summary, null, 1));

function description(p, rows, cats) {
  const list = Object.entries(cats).map(([k, n]) => `${k.split(' / ')[1]} (${n})`).join(', ');
  return `${rows.length} ready-made animation clips for a two-legged character, each a GLB with the Meshy biped skeleton (24 bones, Mixamo-style names) and one 30 fps clip: ${list}. `
    + `Every clip plays on dummy_rigged.glb, and manifest.json lists each clip's name, category, duration and frame count so you can pick by name or category. `
    + `Move them onto your own character by bone name, or retarget by character size with the E.Mesh retarget script. Made with Meshy; credit Meshy when you use them.`;
}

function license() {
  return `Creative Commons Attribution 4.0 International (CC BY 4.0)
https://creativecommons.org/licenses/by/4.0/legalcode

You are free to share and adapt this material for any purpose, even commercially, under these terms:
Attribution: you must give appropriate credit, provide a link to the licence, and indicate if changes were made.
Credit line to keep: "Animations from the Meshy animation library (https://www.meshy.ai)".

The clips were generated with Meshy (https://www.meshy.ai) on the publisher's own Meshy account and are
shared under the terms Meshy gives for that account's output. See README.md ("Licence and source").
This licence covers the clip files and the manifest; it grants nothing in Meshy's service, name or logo.
`;
}

function readme(p, rows, cats, total) {
  const catRows = Object.entries(cats).map(([k, n]) => `| ${k} | ${n} |`).join('\n');
  const sample = rows[0];
  return `# ${p.title}

${rows.length} animation clips (${MB(total)} MB), each a GLB: the Meshy biped skeleton, the plain dummy mannequin it was
made on, and one clip at 30 fps. It is one of five packs; together they hold the 423 two-legged clips the owner
downloaded from the Meshy animation library.

| Category / sub-category | Clips |
|---|---|
${catRows}

## What is in the folder

- \`clips/<action id>_<key>.glb\`: one clip per file, skeleton + dummy mesh + the animation (named \`Armature|<key>|baselayer\`).
- \`dummy_rigged.glb\`: the dummy with no clip (T-pose), the reference skeleton for every clip.
- \`manifest.json\`: this pack's clips: \`action_id\`, \`name\`, \`key\`, \`category\`, \`sub_category\`, \`file\`, \`duration\` (s), \`frames\`, \`fps\`, \`clip_names\`, \`bytes\`.

Skeleton (24 bones): Hips, Spine, Spine01, Spine02, neck, Head, Left/Right Shoulder, Arm, ForeArm, Hand,
UpLeg, Leg, Foot, ToeBase (and Meshy's hand/finger helpers where present).

## Pick a clip by name or category

\`\`\`js
const m = await (await fetch('manifest.json')).json();
const byName = m.clips.find(c => c.key === '${sample.key}');              // "${sample.name}", ${sample.duration} s, ${sample.frames} frames
const sword  = m.clips.filter(c => c.sub_category === '${rows[rows.length - 1].sub_category}');  // every clip of one sub-category
// load byName.file with any glTF loader (three.js GLTFLoader: gltf.animations[0])
\`\`\`

A pack covers some categories only; clips of other categories are in the sibling packs
("Meshy Animations: ..." in the library). \`action_id\` is the same everywhere, so a clip keeps its id across packs.

## Use a clip on your own character

1. **Same skeleton (bone names match):** play the clip's animation on your model with any glTF loader; tracks bind by bone name.
2. **A different character size or proportions:** retarget with E.Mesh's Blender script
   (\`backend/emesh/blender/retarget.py\` in the E.Mesh project). It copies each bone's rotation, scales hip and root
   motion by the ratio of leg lengths, plants the feet and keeps arms out of the torso:

   \`\`\`
   blender -b --factory-startup -P retarget.py -- --target your_rigged_character.glb --jobs jobs.json
   jobs.json: [{"clip": "clips/${String(sample.action_id).padStart(4, '0')}_${sample.key}.glb", "out": "walk_for_you.glb", "report": "walk.json", "name": "${sample.name}"}]
   \`\`\`
   The target must be a rigged GLB whose bones use the names Hips, Spine, Spine1, Spine2, Neck, Head, Left/RightShoulder,
   Arm, ForeArm, Hand, UpLeg, Leg, Foot, ToeBase. The output holds your skeleton and the new clip only.

## Licence and source

- Source: generated with **Meshy** (https://www.meshy.ai), through its API, on the publisher's own account. The clips are
  Meshy's library animations played on a dummy mannequin that was itself generated and rigged on that account.
- Licence chosen here: **CC BY 4.0**, credit line "Animations from the Meshy animation library (https://www.meshy.ai)".
- **Check before you rely on it.** Meshy's Terms of Service (§3.2) say the owner of a *paid* plan owns what it generates, while
  free-plan output belongs to Meshy and is licensed to the user under CC BY 4.0. Library animations are "Service Assets"
  (§2.3): the licence for them (§3.1) covers use "to the extent incorporated into and necessary for" the user's own output, and
  the terms say nothing for or against handing them on as a stand-alone pack. §2.6(xi) forbids using generated assets to train
  AI models that compete with Meshy; do not use these clips for that. This note is not legal advice.
`;
}
