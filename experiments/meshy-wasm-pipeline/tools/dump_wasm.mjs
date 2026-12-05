// Load a built wasm_asset.wasm in Node (no browser) and dump what it really serves:
// every LOD's vertex/index bytes (decoded through the wasm's own decoder for v0.2), material structs,
// textures, the scene AABB, and node world matrices + joint matrices at chosen clip/time samples.
// usage: node dump_wasm.mjs <wasm> <outDir> <samples json: [[clip,time],...]> [skinIdx]
import fs from 'node:fs';
import path from 'node:path';

const [wasmPath, outDir, samplesJson, skinArg] = process.argv.slice(2);
fs.mkdirSync(outDir, { recursive: true });
const { instance } = await WebAssembly.instantiate(fs.readFileSync(wasmPath), {});
const w = instance.exports;
const mem = () => new Uint8Array(w.memory.buffer);
const meta = { exports: Object.keys(w), meshes: [], materials: [], textures: [], nodes: w.get_node_count(), anims: w.get_anim_count() };

const seenMeshes = new Set();
for (let n = 0; n < w.get_node_count(); n++) {
  const m = w.get_node_mesh(n);
  if (m < 0 || seenMeshes.has(m)) continue;
  seenMeshes.add(m);
  for (let p = 0; p < w.get_primitive_count(m); p++) {
    for (let lod = 0; lod < 4; lod++) {
      let v, ix;
      const t0 = performance.now();
      if (w.decode_lod) {
        w.decode_lod(m, p, lod);
        v = mem().slice(w.get_decoded_verts_ptr(), w.get_decoded_verts_ptr() + w.get_decoded_verts_len());
        ix = mem().slice(w.get_decoded_indices_ptr(), w.get_decoded_indices_ptr() + w.get_decoded_indices_len());
      } else {
        v = mem().slice(w.get_vertices_ptr(m, p, lod), w.get_vertices_ptr(m, p, lod) + w.get_vertices_len(m, p, lod));
        ix = mem().slice(w.get_indices_ptr(m, p, lod), w.get_indices_ptr(m, p, lod) + w.get_indices_len(m, p, lod));
      }
      const ms = performance.now() - t0;
      const base = `m${m}_p${p}_lod${lod}`;
      fs.writeFileSync(path.join(outDir, base + '.verts'), v);
      fs.writeFileSync(path.join(outDir, base + '.indices'), ix);
      meta.meshes.push({ mesh: m, prim: p, lod, vertBytes: v.length, indexBytes: ix.length, material: w.get_primitive_material(m, p), decodeMs: +ms.toFixed(1) });
    }
  }
}
const MAT_SIZE = w.decode_lod ? 140 : 100;
for (let i = 0; i < w.get_material_count(); i++) {
  const p = w.get_material_ptr(i);
  fs.writeFileSync(path.join(outDir, `material_${i}.bin`), mem().slice(p, p + MAT_SIZE));
}
for (let i = 0; i < w.get_texture_count(); i++) {
  const p = w.get_texture_ptr(i);
  fs.writeFileSync(path.join(outDir, `texture_${i}.bin`), mem().slice(p, p + w.get_texture_len(i)));
}
if (w.get_scene_aabb_ptr) meta.aabb = Array.from(new Float32Array(w.memory.buffer, w.get_scene_aabb_ptr(), 6));

// Pose samples: world matrices of every node + the 128 joint-matrix slots, for each [clip, time].
const skin = Number(skinArg ?? 0);
const samples = JSON.parse(samplesJson || '[]');
const poses = [];
for (const [clip, t] of samples) {
  if (w.update_scene_blended) w.update_scene_blended(clip, t, clip, t, 0, skin);
  else w.update_scene(clip, t, skin);
  const worlds = [];
  for (let n = 0; n < w.get_node_count(); n++) worlds.push(Array.from(new Float32Array(w.memory.buffer, w.get_node_world_matrix_ptr(n), 16)));
  const joints = Array.from(new Float32Array(w.memory.buffer, w.get_joint_matrices_ptr(), 128 * 16));
  poses.push({ clip, t, worlds, joints });
}
fs.writeFileSync(path.join(outDir, 'poses.json'), JSON.stringify(poses));
fs.writeFileSync(path.join(outDir, 'meta.json'), JSON.stringify(meta, null, 1));
console.log(JSON.stringify({ ...meta, exports: meta.exports.length }, null, 1));
