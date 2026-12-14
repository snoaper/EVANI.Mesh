"""Pack a fitted model into one self-contained HTML program.

The page carries three things: the settings the browser reads (FIT, as JSON), the compressed streams
(one data block of 7-bit text) and the runtime (page.min.js, built once by tools/build-codegen.mjs).
"""
from __future__ import annotations

import html
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
# Values a page cannot hold as plain text inside a data block: NUL, the two line breaks and "<".
ILLEGAL = (0, 10, 13, 60)


def pack122(data: bytes) -> str:
    """Bytes as text, 7 bits to a character (8/7 the size, where base85 costs 5/4).

    An illegal value is folded with the 7 bits after it into one two-byte character, so it costs nothing
    extra; only an illegal value in the very last place takes a character of its own.
    """
    bits = np.unpackbits(np.frombuffer(data, np.uint8))
    bits = np.concatenate((bits, np.zeros(-len(bits) % 7, np.uint8)))
    chunks = (bits.reshape(-1, 7) @ np.array([64, 32, 16, 8, 4, 2, 1], np.uint16)).astype(np.uint16)
    codes = chunks.copy()
    keep = np.ones(len(chunks), bool)
    index = {value: i for i, value in enumerate(ILLEGAL)}
    taken = -1
    for i in np.flatnonzero(np.isin(chunks, ILLEGAL)):
        if i <= taken:
            continue    # already folded into the character before it
        which = index[int(chunks[i])]
        if i + 1 < len(chunks):
            codes[i] = (which + 1) << 7 | chunks[i + 1]
            keep[i + 1] = False
            taken = i + 1
        else:
            codes[i] = 5 << 7 | which
    return codes[keep].astype("<u2").tobytes().decode("utf-16-le")


def unpack122(text: str) -> bytes:
    """The reverse of pack122 (the browser's copy is unpack() in runtime.js)."""
    codes = np.frombuffer(text.encode("utf-16-le"), "<u2")
    codes = codes[(codes != 10) & (codes != 13)]
    illegal = np.array(ILLEGAL, np.uint16)
    pair = (codes >= 128) & (codes < 640)
    last = codes >= 640
    first = np.where(pair, illegal[np.clip((codes >> 7).astype(int) - 1, 0, 3)],
                     np.where(last, illegal[np.clip(codes & 127, 0, 3)], codes))
    chunks = np.empty(len(codes) + int(pair.sum()), np.uint8)
    at = np.arange(len(codes)) + np.concatenate(([0], np.cumsum(pair)[:-1]))
    chunks[at] = first
    chunks[at[pair] + 1] = codes[pair] & 127
    bits = np.unpackbits(chunks[:, None], axis=1)[:, 1:].ravel()
    return np.packbits(bits[:len(bits) // 8 * 8]).tobytes()


def runtime() -> str:
    path = HERE / "page.min.js"
    if not path.exists():
        raise RuntimeError("backend/emesh/codegen/page.min.js is missing: run node tools/build-codegen.mjs")
    return path.read_text(encoding="utf-8").strip()


def program(spec: dict, streams: list, title: str = "Procedural model", seed: int = 0) -> str:
    """The whole page. `seed` is the variant the page opens with (0: the fit itself)."""
    fit = dict(spec, z=[len(s) for s in streams])
    if seed:
        fit["seed"] = int(seed)
    page = (HERE / "template.html").read_text(encoding="utf-8")
    values = {"{{TITLE}}": html.escape(title), "{{DATA}}": pack122(b"".join(streams)),
              "{{FIT}}": json.dumps(fit, separators=(",", ":")), "{{CODE}}": runtime()}
    out = []
    # One pass, so text put into the page is never read as another placeholder.
    rest = page
    while True:
        hits = [(rest.find(key), key) for key in values if key in rest]
        if not hits:
            break
        at, key = min(hits)
        out.append(rest[:at])
        out.append(values[key])
        rest = rest[at + len(key):]
    return "".join(out) + rest


def size(spec: dict, streams: list, title: str = "Procedural model", seed: int = 0) -> int:
    return len(program(spec, streams, title, seed).encode("utf-8"))


def write(path: Path, text: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return len(data)


def read_fit(text: str) -> tuple[dict, bytes]:
    """The settings and the packed streams back out of a page this module wrote."""
    start = text.index("const FIT=") + len("const FIT=")
    fit, _ = json.JSONDecoder().raw_decode(text, start)
    opening = '<script type="application/octet-stream" id="d">'
    a = text.index(opening) + len(opening)
    return fit, unpack122(text[a:text.index("</script>", a)])


def with_seed(text: str, seed: int) -> str:
    """The same program opening on another seed: only the FIT line changes, the fit is not redone."""
    start = text.index("const FIT=") + len("const FIT=")
    fit, end = json.JSONDecoder().raw_decode(text, start)
    fit.pop("seed", None)
    if seed:
        fit["seed"] = int(seed)
    return text[:start] + json.dumps(fit, separators=(",", ":")) + text[end:]
