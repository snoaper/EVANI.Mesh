"""Make a test copy of a GLB where ONE channel of one clip ends early (cut at `cut` seconds), so the clip's
channels end at different times. glTF says the clip still loops at its full length and the short channel holds
its last key; a per-channel loop would instead restart that channel early (drift).
usage: py make_drift_glb.py <in.glb> <out.glb> <clip name> <node name> <path> <cut seconds>"""
import json, struct, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from glb import Glb
src, dst, clip, node_name, path_, cut = sys.argv[1:7]; cut = float(cut)
g = Glb(src); j = g.j
an = next(a for a in j['animations'] if a['name'] == clip)
node = next(i for i, n in enumerate(j['nodes']) if n.get('name') == node_name)
ch = next(c for c in an['channels'] if c['target']['node'] == node and c['target']['path'] == path_)
s = an['samplers'][ch['sampler']]
times = g.accessor(s['input']).ravel()
k = int((times <= cut).sum())
for key in ('input', 'output'):
    a = dict(j['accessors'][s[key]]); a['count'] = k
    if key == 'input': a['min'] = [float(times[0])]; a['max'] = [float(times[k - 1])]
    else: a.pop('min', None); a.pop('max', None)
    j['accessors'].append(a); s[key] = len(j['accessors']) - 1
# give the edited sampler its own entry so no other channel shares it
an['samplers'].append(dict(s)); ch['sampler'] = len(an['samplers']) - 1
js = json.dumps(j, separators=(',', ':')).encode(); js += b' ' * (-len(js) % 4)
b = g.bin + b'\0' * (-len(g.bin) % 4)
out = b'glTF' + struct.pack('<II', 2, 12 + 8 + len(js) + 8 + len(b)) + struct.pack('<I', len(js)) + b'JSON' + js + struct.pack('<I', len(b)) + b'BIN\0' + b
open(dst, 'wb').write(out)
print(json.dumps({'clip': clip, 'node': node, 'node_name': node_name, 'path': path_, 'keys_kept': k, 'of': len(times), 'channel_end': float(times[k - 1]), 'clip_end': float(max(g.accessor(x['input']).max() for x in an['samplers']))}))
