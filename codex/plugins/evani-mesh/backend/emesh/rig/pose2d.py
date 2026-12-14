"""Finds the 17 body joints (COCO order) on a front picture of the model with RTMPose-m (ONNX, on the CPU).

RTMPose is OpenMMLab's open pose model (Apache-2.0); setup puts its ONNX file in <models>/rtmpose/.
The picture is a flat front render of the 3D model with a transparent background, so the person box
is simply the visible pixels.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

KEYPOINTS = ["nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder", "right_shoulder",
             "left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_hip", "right_hip",
             "left_knee", "right_knee", "left_ankle", "right_ankle"]
INPUT_W, INPUT_H = 192, 256
SIMCC_SPLIT = 2.0
MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)

_SESSIONS: dict[str, object] = {}


def find_model(models_dir: Path) -> Path | None:
    hits = sorted((Path(models_dir) / "rtmpose").glob("**/end2end.onnx"))
    if not hits:
        return None
    from ..setup_gpu import verified, PINS
    if not verified(hits[0], {"sha256": PINS["pose"]["model_sha256"]}):
        raise ValueError("RTMPose does not match the pinned ONNX file.")
    return hits[0]


def _session(model: Path):
    import onnxruntime as ort
    key = str(model)
    if key not in _SESSIONS:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        _SESSIONS[key] = ort.InferenceSession(key, sess_options=opts, providers=["CPUExecutionProvider"])
    return _SESSIONS[key]


def detect(picture: str | Path, model: Path, background=(128, 128, 128)) -> dict:
    """Returns {name: [x, y, score]} in picture pixels, plus the box used."""
    from PIL import Image

    im = Image.open(picture).convert("RGBA")
    alpha = np.asarray(im)[:, :, 3]
    ys, xs = np.nonzero(alpha > 10)
    if len(xs) == 0:
        raise RuntimeError("the front picture of the model is empty")
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    # A box around the figure, padded and made 3:4 like the model's input.
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = (x1 - x0) * 1.25, (y1 - y0) * 1.25
    if w / h > INPUT_W / INPUT_H:
        h = w * INPUT_H / INPUT_W
    else:
        w = h * INPUT_W / INPUT_H
    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    flat = Image.new("RGBA", im.size, background + (255,))
    flat.alpha_composite(im)
    crop = flat.convert("RGB").transform((INPUT_W, INPUT_H), Image.EXTENT, box, Image.BILINEAR, fillcolor=background)
    arr = (np.asarray(crop, dtype=np.float32) - MEAN) / STD
    blob = arr.transpose(2, 0, 1)[None].astype(np.float32)
    sess = _session(model)
    outs = sess.run(None, {sess.get_inputs()[0].name: blob})
    simcc_x, simcc_y = outs[0][0], outs[1][0]
    px = simcc_x.argmax(axis=1) / SIMCC_SPLIT
    py = simcc_y.argmax(axis=1) / SIMCC_SPLIT
    score = np.minimum(simcc_x.max(axis=1), simcc_y.max(axis=1))
    sx = (box[2] - box[0]) / INPUT_W
    sy = (box[3] - box[1]) / INPUT_H
    points = {}
    for i, name in enumerate(KEYPOINTS):
        points[name] = [float(box[0] + px[i] * sx), float(box[1] + py[i] * sy), float(score[i])]
    return {"points": points, "box": [float(v) for v in box], "size": list(im.size)}
