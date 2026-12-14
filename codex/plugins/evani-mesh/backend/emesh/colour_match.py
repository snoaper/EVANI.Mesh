"""Colour match: bring a generated model's base colours back to the picture's when the texture bake darkened them.

TRELLIS.2 sometimes bakes a texture much darker and more saturated than the picture it was given. On the robot
gardener (December 2026) the hands came out 27 against the picture's 90, and the helmet 26/136/112 against
85/190/174: the same as linear-light values shown as sRGB, all three channels alike (exponent about 2.1-2.2).
Other models come out right: the apple bowl matched as it was (exponent about 0.95). So nothing is changed
blindly. The colours of the model's front (the side TRELLIS rebuilds from the picture, glTF +Z), as a camera there
would see them, are compared with the cut-out picture, percentile by percentile. Only a clear darkening, alike in
all three channels, is undone, with one curve for all of them so hues stay as they are. Run again on a matched
model, it finds nothing to do.

Only the base colour texture inside the GLB changes; the mesh, the other textures, the skeleton and the clips stay
byte for byte, so a rigged model can be matched as well. Switch it off with EMESH_COLOUR_MATCH=0.

    python -m emesh.colour_match <prepared.png> <model.glb> [<rigged.glb> ...] [--dry-run]
"""
from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path

import numpy as np

PERCENTILES = (20, 35, 50, 65, 80)
MIN_EXPONENT = 1.4    # darker than this before anything is changed
MAX_EXPONENT = 2.4    # never lift harder than one sRGB step
MAX_SPREAD = 0.7      # the three channels must agree this well (a colour cast is not a brightness curve)
GRID = 256            # front view cells for the visibility test


# ---------------------------------------------------------------- reading a GLB

def _read_glb(path: Path) -> tuple[dict, bytes]:
    data = Path(path).read_bytes()
    magic, version, _length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2:
        raise ValueError(f"{path} is not a GLB 2.0 file")
    off, doc, binary = 12, None, b""
    while off < len(data):
        n, kind = struct.unpack_from("<I4s", data, off)
        chunk = data[off + 8: off + 8 + n]
        if kind == b"JSON":
            doc = json.loads(chunk.decode("utf-8"))
        elif kind == b"BIN\x00":
            binary = chunk
        off += 8 + n
    if doc is None:
        raise ValueError(f"{path} has no JSON chunk")
    return doc, binary


def _write_glb(path: Path, doc: dict, binary: bytes) -> None:
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    binary += b"\x00" * (-len(binary) % 4)
    total = 12 + 8 + len(js) + (8 + len(binary) if binary else 0)
    out = struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
    if binary:
        out += struct.pack("<I4s", len(binary), b"BIN\x00") + binary
    tmp = Path(str(path) + ".colour.tmp")
    tmp.write_bytes(out)
    tmp.replace(path)


def _view(doc: dict, binary: bytes, i: int) -> bytes:
    v = doc["bufferViews"][i]
    o = v.get("byteOffset", 0)
    return binary[o: o + v["byteLength"]]


def _base_color_images(doc: dict) -> list[int]:
    """Indices of the images used as a base colour texture."""
    out = []
    for mat in doc.get("materials", []):
        t = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if t is not None:
            src = doc["textures"][t["index"]].get("source")
            if src is not None and src not in out and "bufferView" in doc["images"][src]:
                out.append(src)
    return out


# ---------------------------------------------------------------- measuring

def front_colours(glb: Path) -> np.ndarray:
    """Base colours (N x 3, 0-255) of the model's surface as seen from the front (+Z), one point per cell."""
    import trimesh
    from PIL import Image

    mesh = trimesh.load(str(glb), force="scene").dump()
    mesh = trimesh.util.concatenate([m for m in mesh if hasattr(m.visual, "uv") and m.visual.uv is not None])
    V, uv = np.asarray(mesh.vertices), np.asarray(mesh.visual.uv)
    tex = getattr(mesh.visual.material, "baseColorTexture", None)
    if tex is None:
        raise ValueError("no base colour texture")
    a = np.asarray(tex.convert("RGB")).astype(np.float64)
    h, w = a.shape[:2]
    # trimesh flips glTF's v; the texture's first row is v = 1 here.
    col = a[np.clip((1 - uv[:, 1] % 1) * (h - 1), 0, h - 1).astype(int), np.clip((uv[:, 0] % 1) * (w - 1), 0, w - 1).astype(int)]
    lo, hi = V.min(0), V.max(0)
    span = float(max(hi[0] - lo[0], hi[1] - lo[1])) or 1.0
    u = np.clip((V[:, 0] - lo[0]) / span * (GRID - 1), 0, GRID - 1).astype(int)
    v = np.clip((V[:, 1] - lo[1]) / span * (GRID - 1), 0, GRID - 1).astype(int)
    order = np.argsort(-V[:, 2])  # nearest to a camera on +Z first
    _, first = np.unique((v * GRID + u)[order], return_index=True)
    return col[order[first]]


def picture_colours(picture: Path) -> np.ndarray:
    """The object's pixels in the cut-out picture TRELLIS was given (it sits on black)."""
    from PIL import Image
    a = np.asarray(Image.open(picture).convert("RGBA")).astype(np.float64)
    keep = (a[:, :, 3] > 200) & (a[:, :, :3].max(axis=2) > 10)
    return a[keep][:, :3]


def fit(model: np.ndarray, picture: np.ndarray) -> dict:
    """One exponent e with model = picture ** e (0-1 scale), from matching percentiles in each channel."""
    if len(model) < 500 or len(picture) < 500:
        return {"applied": False, "reason": "too little to compare", "exponent": None, "per_channel": None}
    per = []
    for c in range(3):
        pm = np.percentile(picture[:, c], PERCENTILES)
        mm = np.percentile(model[:, c], PERCENTILES)
        ok = (pm > 15) & (pm < 240) & (mm > 1) & (mm < 254)
        if ok.sum() < 3:
            per.append(None)
            continue
        per.append(float(np.median(np.log(mm[ok] / 255) / np.log(pm[ok] / 255))))
    known = [e for e in per if e is not None]
    out = {"per_channel": [None if e is None else round(e, 2) for e in per], "exponent": None, "applied": False}
    if len(known) < 3:
        out["reason"] = "not enough mid-tones to compare"
        return out
    e = float(np.median(known))
    out["exponent"] = round(e, 2)
    if e < MIN_EXPONENT:
        out["reason"] = "colours already match the picture"
    elif max(known) - min(known) > MAX_SPREAD:
        out["reason"] = "the channels disagree, so it is left as it is"
    else:
        out["applied"] = True
        out["exponent"] = round(min(e, MAX_EXPONENT), 2)
        out["reason"] = "the texture was darker than the picture: lifted to match"
    return out


# ---------------------------------------------------------------- changing the texture

def lift(png: bytes, exponent: float, mime: str = "image/png") -> bytes:
    """colour ** (1 / exponent) on the 0-1 scale, the same curve for R, G and B; alpha kept."""
    from PIL import Image
    im = Image.open(io.BytesIO(png))
    im.load()
    lut = [round(255 * (i / 255) ** (1 / exponent)) for i in range(256)]
    mode = im.mode
    if mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in mode else "RGB")
    bands = list(im.split())
    for i in range(3):
        bands[i] = bands[i].point(lut)
    out = Image.merge(im.mode, bands)
    buf = io.BytesIO()
    if mime == "image/jpeg":
        out.convert("RGB").save(buf, "JPEG", quality=95)
    else:
        out.save(buf, "PNG", optimize=False, compress_level=6)
    return buf.getvalue()


def lift_glb(path: Path, exponent: float) -> int:
    """Lift every base colour texture in a GLB in place. Returns how many images changed."""
    doc, binary = _read_glb(path)
    images = _base_color_images(doc)
    if not images:
        return 0
    new = {}
    for i in images:
        img = doc["images"][i]
        new[img["bufferView"]] = lift(_view(doc, binary, img["bufferView"]), exponent, img.get("mimeType", "image/png"))
    # Rebuild the binary chunk: every view keeps its place in the order, the changed ones get their new bytes.
    order = sorted(range(len(doc["bufferViews"])), key=lambda k: doc["bufferViews"][k].get("byteOffset", 0))
    parts, off = [], 0
    for k in order:
        v = doc["bufferViews"][k]
        if v.get("buffer", 0) != 0:
            continue
        data = new.get(k, _view(doc, binary, k))
        pad = -off % 8
        parts.append(b"\x00" * pad)
        off += pad
        v["byteOffset"] = off
        v["byteLength"] = len(data)
        parts.append(data)
        off += len(data)
    binary = b"".join(parts)
    doc["buffers"][0]["byteLength"] = len(binary)
    doc.setdefault("asset", {}).setdefault("extras", {})["emesh_colour_match"] = round(exponent, 2)
    _write_glb(path, doc, binary)
    return len(new)


def match(picture: Path, glbs: list[Path], dry_run: bool = False) -> dict:
    """Measure the first GLB against the picture; when it is clearly darker, lift the base colour of every GLB
    given (the model and its rigged copy). Never raises: a problem is reported and nothing changes."""
    try:
        if not Path(picture).exists():
            return {"applied": False, "reason": "no cut-out picture to compare with"}
        doc, _ = _read_glb(glbs[0])
        done = (doc.get("asset", {}).get("extras") or {}).get("emesh_colour_match")
        if done:
            return {"applied": False, "reason": "already matched", "exponent": done}
        r = fit(front_colours(glbs[0]), picture_colours(picture))
        if r["applied"] and not dry_run:
            r["files"] = {Path(g).name: lift_glb(Path(g), r["exponent"]) for g in glbs if Path(g).exists()}
        elif r["applied"]:
            r["applied"] = False
            r["reason"] = "dry run: " + r["reason"]
        return r
    except Exception as e:  # noqa: BLE001
        return {"applied": False, "reason": f"skipped: {e}"}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        print(__doc__)
        sys.exit(2)
    print(json.dumps(match(Path(args[0]), [Path(a) for a in args[1:]], dry_run="--dry-run" in sys.argv), indent=1))
