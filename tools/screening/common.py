"""Shared pieces of the screening-model tools: the class list and the per-image manifest format.

Every source (Open Images, the face-mask sets, the helmet set, the ski-mask pictures) is first turned into a manifest:
one JSON line per picture with its file, size, the boxes the source itself drew (in pixels) and `labeled` - the classes
the source draws on EVERY picture it has. Classes a source does not label are filled in later by teacher models
(autolabel.py), so a sunglasses wearer in a face-mask picture is not taught as "no sunglasses".
"""
import json
from pathlib import Path

# The order is the model's class ids - never reorder (x2console/screening.py reads the names from the ONNX file).
CLASSES = ["person", "sunglasses", "glasses", "hat", "helmet", "face_mask", "balaclava"]
CID = {name: i for i, name in enumerate(CLASSES)}

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def write_manifest(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def read_manifest(path):
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def box_ok(x1, y1, x2, y2, w, h, min_px=4):
    """A box inside the picture and at least a few pixels big."""
    return 0 <= x1 < x2 <= w + 0.5 and 0 <= y1 < y2 <= h + 0.5 and (x2 - x1) >= min_px and (y2 - y1) >= min_px


def iou(a, b):
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0
