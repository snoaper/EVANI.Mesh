"""A minimal GLB reader for the procedural model converter."""
from pathlib import Path
import json
import struct
import numpy as np

CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NC = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}

class Glb:
    def __init__(self, path):
        b = Path(path).read_bytes()
        if b[:4] != b'glTF':
            raise ValueError("Invalid GLB magic.")
        off = 12; self.json = None; self.bin = b''
        while off < len(b):
            ln, typ = struct.unpack('<II', b[off:off + 8]); data = b[off + 8: off + 8 + ln]
            if typ == 0x4E4F534A: self.json = json.loads(data)
            elif typ == 0x004E4942: self.bin = data
            off += 8 + ln
        self.j = self.json

    def view_bytes(self, vi):
        v = self.j['bufferViews'][vi]
        o = v.get('byteOffset', 0)
        return self.bin[o:o + v['byteLength']]

    def accessor(self, ai, normalize=True):
        a = self.j['accessors'][ai]; n = NC[a['type']]; dt = np.dtype(CT[a['componentType']])
        cnt = a['count']
        if 'bufferView' not in a:
            out = np.zeros((cnt, n), dt)
        else:
            v = self.j['bufferViews'][a['bufferView']]
            stride = v.get('byteStride', 0) or dt.itemsize * n
            base = v.get('byteOffset', 0) + a.get('byteOffset', 0)
            if cnt < 1 or stride < dt.itemsize * n or base < 0:
                raise ValueError("Invalid accessor size or stride.")
            out = np.ndarray((cnt, n), dtype=dt, buffer=self.bin, offset=base, strides=(stride, dt.itemsize)).copy()
        if 'sparse' in a: raise NotImplementedError('sparse accessor')
        if normalize and a.get('normalized') and dt.kind in 'iu':
            mx = float(np.iinfo(dt).max)
            out = np.maximum(out.astype(np.float32) / mx, -1.0).astype(np.float32)
        return out
