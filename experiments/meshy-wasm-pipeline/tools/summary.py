"""Print a compact summary of a check_data.py result file."""
import json, sys
r = json.load(open(sys.argv[1]))
print('==', r['model'], r['version'])
for m in r['meshes']:
    print(f" mesh{m['mesh']}/prim{m['prim']}: orig {m['orig_vertices']} verts, {m['orig_triangles']} tris, tangents={m['orig_has_tangents']}, attrs={m['orig_attributes']}")
    for L in m['lods']:
        extra = {k: L[k] for k in L if k not in ('lod', 'vertices', 'triangles')}
        print(f"   {L['lod']:5s} {L['vertices']:8d} verts {L['triangles']:8d} tris {extra}")
for t in r['textures']:
    print(f" texture {t['image']} {t['mime']} {t['bytes']} B wasm_identical={t['wasm_identical']} file_identical={t['file_identical']}")
for m in r['materials']:
    print(f" material {m['material']} identical={m['identical']} diffs={m['diffs']} dropped_ext={m['extensions_dropped']} dropped_tt={m['texture_transforms_dropped']}")
n = r['nodes']; print(f" nodes {n['count_gen']}/{n['count_orig']} trs_mismatch={len(n['trs_mismatch'])} hierarchy_mismatch={len(n['hierarchy_mismatch'])} matrix_nodes={n.get('nodes_with_matrix')}")
for s in r['skins']: print(' skin', s)
for a in r['animations']: print(' anim', a)
for p in r['poses_vs_spec']: print(' pose', p)
