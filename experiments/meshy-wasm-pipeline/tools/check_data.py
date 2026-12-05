"""Fidelity check: compare what a built wasm_asset serves (dumped by dump_wasm.mjs) and the generated
model_asset.rs against the ORIGINAL .glb read independently with tools/glb.py.

usage: py -I check_data.py <original.glb> <dumpDir> <generatedDir> <v1|v02> <out.json>
"""
import hashlib, json, math, os, re, struct, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from glb import Glb  # noqa: E402

orig_path, dump_dir, gen_dir, ver, out_path = sys.argv[1:6]
g = Glb(orig_path)
j = g.j
rep = {'model': os.path.basename(orig_path), 'version': ver}
f32 = np.float32

# ---------------------------------------------------------------- vertex layout of the generated buffers
if ver.startswith('v1'):
    VDT = np.dtype([('pos', '<f4', 3), ('nrm', '<f4', 3), ('uv0', '<f4', 2), ('uv1', '<f4', 2), ('tan', '<f4', 4), ('jnt', '<u2', 4), ('wgt', '<f4', 4)])
else:
    VDT = np.dtype([('pos', '<f4', 3), ('nrm', '<f4', 3), ('uv0', '<f4', 2), ('uv1', '<f4', 2), ('tan', '<f4', 4), ('col', '<f4', 4), ('jnt', '<u2', 4), ('wgt', '<f4', 4)])
CMP = [n for n in VDT.names if n != 'tan']  # tangents are generated when the source has none
CDT = np.dtype([(n, VDT.fields[n][0]) for n in CMP])


def corner_records(attrs):
    n = len(attrs['pos'])
    rec = np.zeros(n, CDT)
    for k in CMP:
        rec[k] = attrs[k]
    return rec


def tri_keys(rec, idx):
    """Order-independent triangle identity: the 3 corner records, rotated so the smallest corner comes first
    (winding preserved), hashed to bytes. Returns a sorted array of 16-byte digests."""
    tris = idx.reshape(-1, 3)
    rb = rec.view(np.uint8).reshape(len(rec), -1)
    a, b, c = rb[tris[:, 0]], rb[tris[:, 1]], rb[tris[:, 2]]
    keys = []
    for i in range(len(tris)):
        cs = [a[i].tobytes(), b[i].tobytes(), c[i].tobytes()]
        k = cs.index(min(cs))
        keys.append(hashlib.blake2b(b''.join(cs[k:] + cs[:k]), digest_size=16).digest())
    keys.sort()
    return keys


def multiset_diff(a, b):
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    only_a = sum((ca - cb).values()); only_b = sum((cb - ca).values())
    return only_a, only_b


meta = json.load(open(os.path.join(dump_dir, 'meta.json')))
mesh_rep = []
for mi, mesh in enumerate(j['meshes']):
    for pi, prim in enumerate(mesh['primitives']):
        at = prim['attributes']
        pos = g.accessor(at['POSITION']); n = len(pos)
        attrs = {
            'pos': pos,
            'nrm': g.accessor(at['NORMAL']) if 'NORMAL' in at else np.tile(f32([0, 1, 0]), (n, 1)),
            'uv0': g.accessor(at['TEXCOORD_0']) if 'TEXCOORD_0' in at else np.zeros((n, 2), f32),
            'uv1': g.accessor(at['TEXCOORD_1']) if 'TEXCOORD_1' in at else np.zeros((n, 2), f32),
            'jnt': g.accessor(at['JOINTS_0'], normalize=False).astype(np.uint16) if 'JOINTS_0' in at else np.zeros((n, 4), np.uint16),
            'wgt': g.accessor(at['WEIGHTS_0']) if 'WEIGHTS_0' in at else np.zeros((n, 4), f32),
        }
        if 'col' in CMP:
            if 'COLOR_0' in at:
                c = g.accessor(at['COLOR_0'])
                attrs['col'] = c if c.shape[1] == 4 else np.hstack([c, np.ones((n, 1), f32)])
            else:
                attrs['col'] = np.ones((n, 4), f32)
        idx = g.accessor(prim['indices'], normalize=False).ravel().astype(np.int64) if 'indices' in prim else np.arange(n)
        orig_rec = corner_records(attrs)
        orig_keys = tri_keys(orig_rec, idx)
        prep = {'mesh': mi, 'prim': pi, 'orig_vertices': n, 'orig_triangles': len(idx) // 3,
                'orig_has_tangents': 'TANGENT' in at, 'orig_attributes': sorted(at.keys()), 'lods': []}
        for lod in range(4):
            v = np.frombuffer(open(os.path.join(dump_dir, f'm{mi}_p{pi}_lod{lod}.verts'), 'rb').read(), VDT)
            ix = np.frombuffer(open(os.path.join(dump_dir, f'm{mi}_p{pi}_lod{lod}.indices'), 'rb').read(), '<u4').astype(np.int64)
            L = {'lod': ['full', 'near', 'mid', 'far'][lod], 'vertices': len(v), 'triangles': len(ix) // 3,
                 'index_max_ok': bool(len(ix) == 0 or ix.max() < len(v)), 'zero_vertices': int((v.view(np.uint8).reshape(len(v), -1) == 0).all(1).sum()) if len(v) else 0}
            if lod == 0:
                gen_rec = np.zeros(len(v), CDT)
                for k in CMP:
                    gen_rec[k] = v[k]
                gen_keys = tri_keys(gen_rec, ix)
                only_o, only_g = multiset_diff(orig_keys, gen_keys)
                L['triangles_identical_to_original'] = len(orig_keys) - only_o
                L['triangles_missing_vs_original'] = only_o
                L['triangles_extra_vs_original'] = only_g
                # tangents the converter made (original has none): unit length, how many distinct per original vertex
                t = v['tan']
                L['tangent_len_min_max'] = [float(np.linalg.norm(t[:, :3], axis=1).min()), float(np.linalg.norm(t[:, :3], axis=1).max())]
                L['vertex_count_ratio_vs_original'] = round(len(v) / n, 3)
            prep['lods'].append(L)
        mesh_rep.append(prep)
rep['meshes'] = mesh_rep

# ---------------------------------------------------------------- textures (bytes inside the .wasm and on disk)
tex = []
for i, im in enumerate(j.get('images', [])):
    src = g.view_bytes(im['bufferView'])
    h0 = hashlib.sha256(src).hexdigest()
    wb = open(os.path.join(dump_dir, f'texture_{i}.bin'), 'rb').read()
    ext = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}.get(im.get('mimeType'), 'bin')
    fb = open(os.path.join(gen_dir, f'tex_{i}.{ext}'), 'rb').read()
    tex.append({'image': i, 'mime': im.get('mimeType'), 'bytes': len(src), 'sha256_glb': h0,
                'wasm_identical': hashlib.sha256(wb).hexdigest() == h0, 'file_identical': hashlib.sha256(fb).hexdigest() == h0})
rep['textures'] = tex

# ---------------------------------------------------------------- materials (struct read from wasm memory)
WR = 10497
mats = []
for i, m in enumerate(j.get('materials', [])):
    b = open(os.path.join(dump_dir, f'material_{i}.bin'), 'rb').read()
    F = lambda o: struct.unpack_from('<f', b, o)[0]
    I = lambda o: struct.unpack_from('<i', b, o)[0]
    pbr = m.get('pbrMetallicRoughness', {})
    def tinfo(t):
        return (j['textures'][t['index']]['source'], t.get('texCoord', 0)) if t else (-1, 0)
    def wrap(t):
        if not t: return [WR, WR]
        s = j['textures'][t['index']].get('sampler')
        sm = j['samplers'][s] if s is not None else {}
        return [sm.get('wrapS', WR), sm.get('wrapT', WR)]
    exp = {
        'base_color_factor': [float(f32(x)) for x in pbr.get('baseColorFactor', [1, 1, 1, 1])],
        'metallic_factor': float(f32(pbr.get('metallicFactor', 1.0))), 'roughness_factor': float(f32(pbr.get('roughnessFactor', 1.0))),
        'emissive_factor': [float(f32(x)) for x in m.get('emissiveFactor', [0, 0, 0])],
        'emissive_strength': float(f32(m.get('extensions', {}).get('KHR_materials_emissive_strength', {}).get('emissiveStrength', 1.0))),
        'alpha_mode': {'OPAQUE': 0, 'MASK': 1, 'BLEND': 2}[m.get('alphaMode', 'OPAQUE')], 'alpha_cutoff': float(f32(m.get('alphaCutoff', 0.5))),
        'double_sided': bool(m.get('doubleSided', False)),
        'base_color_tex': list(tinfo(pbr.get('baseColorTexture'))), 'mr_tex': list(tinfo(pbr.get('metallicRoughnessTexture'))),
        'normal_tex': list(tinfo(m.get('normalTexture'))), 'normal_scale': float(f32(m.get('normalTexture', {}).get('scale', 1.0))),
        'occ_tex': list(tinfo(m.get('occlusionTexture'))), 'occ_strength': float(f32(m.get('occlusionTexture', {}).get('strength', 1.0))),
        'emissive_tex': list(tinfo(m.get('emissiveTexture'))),
    }
    if ver.startswith('v1'):
        got = {'base_color_factor': [F(0), F(4), F(8), F(12)], 'metallic_factor': F(16), 'roughness_factor': F(20),
               'emissive_factor': [F(24), F(28), F(32)], 'emissive_strength': F(36), 'alpha_mode': I(40), 'alpha_cutoff': F(44),
               'double_sided': b[48] != 0, 'base_color_tex': [I(52), I(56)], 'mr_tex': [I(60), I(64)], 'normal_tex': [I(68), I(72)],
               'normal_scale': F(76), 'occ_tex': [I(80), I(84)], 'occ_strength': F(88), 'emissive_tex': [I(92), I(96)]}
    else:
        got = {'base_color_factor': [F(0), F(4), F(8), F(12)], 'metallic_factor': F(16), 'roughness_factor': F(20),
               'emissive_factor': [F(24), F(28), F(32)], 'emissive_strength': F(36), 'alpha_mode': I(40), 'alpha_cutoff': F(44),
               'double_sided': b[48] != 0, 'base_color_tex': [I(52), I(56)], 'mr_tex': [I(68), I(72)], 'normal_tex': [I(84), I(88)],
               'normal_scale': F(92), 'occ_tex': [I(104), I(108)], 'occ_strength': F(112), 'emissive_tex': [I(124), I(128)],
               'wraps': [[I(60), I(64)], [I(76), I(80)], [I(96), I(100)], [I(116), I(120)], [I(132), I(136)]]}
        exp['wraps'] = [wrap(pbr.get('baseColorTexture')), wrap(pbr.get('metallicRoughnessTexture')), wrap(m.get('normalTexture')),
                        wrap(m.get('occlusionTexture')), wrap(m.get('emissiveTexture'))]
    diffs = {k: [exp[k], got[k]] for k in exp if exp[k] != got[k]}
    ignored = sorted(set(m.get('extensions', {}).keys()) - {'KHR_materials_emissive_strength'})
    tt = [k for k in ('baseColorTexture', 'metallicRoughnessTexture', 'normalTexture', 'occlusionTexture', 'emissiveTexture')
          if (pbr.get(k) or m.get(k) or {}).get('extensions', {}).get('KHR_texture_transform')]
    mats.append({'material': i, 'name': m.get('name'), 'identical': not diffs, 'diffs': diffs, 'extensions_dropped': ignored, 'texture_transforms_dropped': tt})
rep['materials'] = mats
rep['samplers_in_glb'] = j.get('samplers', [])

# ---------------------------------------------------------------- nodes / skins / animation keyframes from model_asset.rs
rs = open(os.path.join(gen_dir, 'model_asset.rs'), encoding='utf-8').read()
NUM = r'-?(?:\d+\.?\d*(?:e-?\d+)?|NaN|inf)'
nums = lambda s: [float(np.float32(x)) for x in re.findall(NUM, s)]  # generated literals are f32


def block(name):
    i = rs.index(f'pub const {name}')
    k = rs.index('\n];', i)
    return rs[i:k]


nodes_rs = re.findall(r'NodeDef \{(.*?)\n    \},', block('NODES'), re.S)
node_rep = {'count_orig': len(j['nodes']), 'count_gen': len(nodes_rs), 'trs_mismatch': [], 'hierarchy_mismatch': []}
parents = [None] * len(j['nodes'])
for i, nd in enumerate(j['nodes']):
    for c in nd.get('children', []):
        parents[c] = i
for i, (nd, txt) in enumerate(zip(j['nodes'], nodes_rs)):
    tr = nums(re.search(r'translation: \[(.*?)\]', txt).group(1))
    ro = nums(re.search(r'rotation: \[(.*?)\]', txt).group(1))
    sc = nums(re.search(r'scale: \[(.*?)\]', txt).group(1))
    if 'matrix' in nd:
        node_rep.setdefault('nodes_with_matrix', []).append(i)
        continue
    et = [float(f32(x)) for x in nd.get('translation', [0, 0, 0])]
    er = [float(f32(x)) for x in nd.get('rotation', [0, 0, 0, 1])]
    es = [float(f32(x)) for x in nd.get('scale', [1, 1, 1])]
    if (tr, ro, sc) != (et, er, es):
        node_rep['trs_mismatch'].append({'node': i, 'orig': [et, er, es], 'gen': [tr, ro, sc]})
    par = re.search(r'parent: (None|Some\((\d+)\))', txt)
    gp = None if par.group(1) == 'None' else int(par.group(2))
    ch = [int(x) for x in re.findall(r'\d+', re.search(r'children: &\[(.*?)\]', txt).group(1))]
    if gp != parents[i] or ch != nd.get('children', []):
        node_rep['hierarchy_mismatch'].append(i)
rep['nodes'] = node_rep

skins_rs = re.findall(r'SkinDef \{(.*?)\n    \},', block('SKINS'), re.S)
skin_rep = []
for si, (sk, txt) in enumerate(zip(j.get('skins', []), skins_rs)):
    jn = [int(x) for x in re.findall(r'\d+', re.search(r'joints: &\[(.*?)\]', txt).group(1))]
    ib = np.array(nums(re.search(r'inverse_bind_matrices: &(\[.*\])', txt, re.S).group(1)), f32)
    ob = g.accessor(sk['inverseBindMatrices']).ravel() if 'inverseBindMatrices' in sk else None
    skin_rep.append({'skin': si, 'joints_identical': jn == sk['joints'], 'ibm_identical': ob is not None and ib.shape == ob.shape and bool((ib == ob).all()),
                     'skeleton_root_field': sk.get('skeleton')})
rep['skins'] = skin_rep

anims_rs = re.split(r'\n    AnimationDef \{', block('ANIMATIONS'))[1:]
anim_rep = []
for ai, (an, txt) in enumerate(zip(j.get('animations', []), anims_rs)):
    chans = re.findall(r'AnimChannelDef \{(.*?)\n        \},', txt, re.S)
    same_t = same_v = 0; bad = []
    for ci, (ch, ctxt) in enumerate(zip(an['channels'], chans)):
        s = an['samplers'][ch['sampler']]
        ot = g.accessor(s['input']).ravel(); ov = g.accessor(s['output']).ravel()
        gt = np.array(nums(re.search(r'timestamps: &\[(.*?)\]', ctxt, re.S).group(1)), f32)
        gv = np.array(nums(re.search(r'values: &\[(.*?)\]', ctxt, re.S).group(1)), f32)
        tn = int(re.search(r'target_node: (\d+)', ctxt).group(1))
        st = ot.shape == gt.shape and bool((ot == gt).all()); sv = ov.shape == gv.shape and bool((ov == gv).all())
        same_t += st; same_v += sv
        if not (st and sv and tn == ch['target']['node']):
            bad.append(ci)
    ends = sorted({round(float(g.accessor(s['input']).max()), 5) for s in an['samplers']})
    anim_rep.append({'clip': an.get('name'), 'channels_orig': len(an['channels']), 'channels_gen': len(chans),
                     'timestamps_identical': same_t, 'values_identical': same_v, 'channels_with_diffs': bad, 'channel_end_times': ends})
rep['animations'] = anim_rep

# ---------------------------------------------------------------- poses: wasm-evaluated world/joint matrices vs an independent spec sampler
def quat_slerp(a, b, u):
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    d = float(np.dot(a, b))
    if d < 0: b = -b; d = -d
    if d > 0.9995:
        r = a + (b - a) * u
        return r / np.linalg.norm(r)
    th = math.acos(d)
    return (math.sin((1 - u) * th) * a + math.sin(u * th) * b) / math.sin(th)


def trs_mat(t, r, s):
    x, y, z, w = r
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4); M[:3, :3] = R * np.array(s)[None, :]; M[:3, 3] = t
    return M


def spec_pose(clip, t):
    """glTF semantics: the CLIP loops over its full length (max input time); a channel holds its first/last key outside its own range."""
    T = [np.array(n.get('translation', [0, 0, 0]), float) for n in j['nodes']]
    R = [np.array(n.get('rotation', [0, 0, 0, 1]), float) for n in j['nodes']]
    S = [np.array(n.get('scale', [1, 1, 1]), float) for n in j['nodes']]
    anims = j.get('animations', [])
    if 0 <= clip < len(anims):
        an = anims[clip]
        dur = max(float(g.accessor(s['input']).max()) for s in an['samplers'])
        tc = t % dur if dur > 0 else 0.0
        for ch in an['channels']:
            s = an['samplers'][ch['sampler']]
            ti = g.accessor(s['input']).ravel().astype(float); vo = g.accessor(s['output']).astype(float)
            path_ = ch['target']['path']; node = ch['target']['node']
            if path_ == 'weights': continue
            if tc <= ti[0]: val = vo[0]
            elif tc >= ti[-1]: val = vo[-1]
            else:
                k = int(np.searchsorted(ti, tc, side='right') - 1); u = (tc - ti[k]) / (ti[k + 1] - ti[k])
                val = quat_slerp(vo[k], vo[k + 1], u) if path_ == 'rotation' else vo[k] + (vo[k + 1] - vo[k]) * u
            {'translation': T, 'rotation': R, 'scale': S}[path_][node] = np.array(val, float)
    W = [None] * len(j['nodes'])
    def walk(i, P):
        W[i] = P @ trs_mat(T[i], R[i], S[i])
        for c in j['nodes'][i].get('children', []): walk(c, W[i])
    for i in range(len(j['nodes'])):
        if parents[i] is None: walk(i, np.eye(4))
    return W


poses = json.load(open(os.path.join(dump_dir, 'poses.json')))
pose_rep = []
for p in poses:
    W = spec_pose(p['clip'], p['t'])
    gw = [np.array(m, float).reshape(4, 4).T for m in p['worlds']]  # column-major
    werr = max(float(np.abs(a - b).max()) for a, b in zip(W, gw))
    jerr = None
    if j.get('skins'):
        sk = j['skins'][0]
        mesh_node = next(i for i, n in enumerate(j['nodes']) if n.get('skin') == 0)
        ibm = g.accessor(sk['inverseBindMatrices']).reshape(-1, 4, 4).transpose(0, 2, 1).astype(float)
        inv = np.linalg.inv(W[mesh_node])
        gj = np.array(p['joints'], float).reshape(128, 4, 4).transpose(0, 2, 1)
        jerr = max(float(np.abs(inv @ W[jn] @ ibm[k] - gj[k]).max()) for k, jn in enumerate(sk['joints']))
    pose_rep.append({'clip': p['clip'], 't': p['t'], 'max_world_matrix_err': werr, 'max_joint_matrix_err': jerr})
rep['poses_vs_spec'] = pose_rep
json.dump(rep, open(out_path, 'w'), indent=1)
print(json.dumps(rep, indent=1)[:6000])
