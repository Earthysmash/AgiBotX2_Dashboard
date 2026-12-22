"""Teacher models fill in the classes a source does not draw (see common.py), in two steps:

    python -I autolabel.py infer --work <work> --teachers <teachers folder> [--profile weapons]  # GPU; caches boxes
    python -I autolabel.py merge --work <work> [--profile weapons]                                # -> labeled/

Teachers (none of them ships with the console; they only label training pictures):
- attire profile (the screening model):
  - person: Ultralytics YOLO11x (COCO), AGPL-3.0;
  - sunglasses / glasses / hat / helmet: Ultralytics YOLOv8x trained on Open Images V7 (the same class meanings as the
    Open Images boxes we train on), AGPL-3.0;
  - balaclava (ski-mask pictures): Grounding DINO base (IDEA-Research/grounding-dino-base on Hugging Face,
    Apache-2.0), an open-vocabulary detector driven by a text prompt.
- weapons profile (the weapon model): gun / knife / phone from the same Open Images YOLOv8x, for the sources that
  do not box all three (the weapon sets box no phones; that is exactly the look-alike the model must learn).

`merge` can be re-run with other thresholds without the GPU step: infer stores every box above a low score.
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CLASSES, box_ok, iou, read_manifest, write_manifest  # noqa: E402

OIV7 = {"Sunglasses": "sunglasses", "Glasses": "glasses", "Hat": "hat", "Fedora": "hat", "Cowboy hat": "hat",
        "Sun hat": "hat", "Sombrero": "hat", "Helmet": "helmet", "Bicycle helmet": "helmet",
        "Football helmet": "helmet"}
GDINO_JOBS = {          # source -> [(class, prompt)]
    "skimask": [("balaclava", "a balaclava. a ski mask.")],
}
# Checked by eye on 2026-12-20: "a face mask." on the helmet pictures boxed helmets, visors and bare faces (nearly
# every box wrong), so face masks there are not filled in; the job and its cache are not used.
IGNORED_CACHE = {"gdino_face_mask_helmet.jsonl"}
# Scores a teacher box needs: to fill a class the source does not draw / to add to a class the source does draw
FILL = {"person": 0.40, "sunglasses": 0.40, "glasses": 0.45, "hat": 0.45, "helmet": 0.45, "face_mask": 0.40,
        "balaclava": 0.35}
EXTRA = {"person": 1.1, "sunglasses": 0.70, "glasses": 0.75, "hat": 0.75, "helmet": 0.75, "face_mask": 0.80,
         "balaclava": 1.1}
LOW = 0.15

OIV7_WEAPONS = {"Handgun": "gun", "Rifle": "gun", "Shotgun": "gun", "Knife": "knife", "Kitchen knife": "knife",
                "Dagger": "knife", "Mobile phone": "phone", "Telephone": "phone"}
PROFILES = {
    "attire": {"jobs": [("coco", "yolo11x.pt", {"person": "person"}), ("oiv7", "yolov8x-oiv7.pt", OIV7)],
               "gdino": GDINO_JOBS, "fill": FILL, "extra": EXTRA, "classes": CLASSES},
    # a weapon set that misses a gun is filled only by a sure teacher box (0.6); phones (never boxed in the weapon sets)
    # are filled from 0.45 - a phone in a hand is the look-alike the D1's old model called a gun
    "weapons": {"jobs": [("oiv7", "yolov8x-oiv7.pt", OIV7_WEAPONS)], "gdino": {},
                "fill": {"gun": 0.60, "knife": 0.55, "phone": 0.45},
                "extra": {"gun": 0.80, "knife": 0.75, "phone": 0.70}, "classes": ["gun", "knife", "phone"]},
}


def manifests(work):
    return {p.stem: read_manifest(p) for p in sorted((Path(work) / "manifests").glob("*.jsonl"))}


def infer(args):
    import torch
    from ultralytics import YOLO
    work, teachers = Path(args.work), Path(args.teachers)
    cache = work / "teacher_cache"
    cache.mkdir(parents=True, exist_ok=True)
    srcs = manifests(work)
    prof = PROFILES[args.profile]
    for tag, weights, mapping in prof["jobs"]:
        model = YOLO(str(teachers / weights))
        keep = {i: mapping[n] for i, n in model.names.items() if n in mapping}
        for source, rows in srcs.items():
            out = cache / f"{tag}_{source}.jsonl"
            if out.is_file() and not args.force:
                continue
            res = []
            paths = [r["image"] for r in rows]
            for start in range(0, len(paths), 64):
                chunk = paths[start:start + 64]
                for path, r in zip(chunk, model.predict(chunk, imgsz=640, conf=LOW, classes=list(keep), half=True,
                                                        device=0, verbose=False, batch=32)):
                    boxes = [[keep[int(c)], *[round(v, 1) for v in b], round(float(s), 3)]
                             for b, c, s in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist(), r.boxes.conf.tolist())]
                    res.append({"image": path, "boxes": boxes})
            write_manifest(out, res)
            print(tag, source, len(res), "pictures", flush=True)
        del model
        torch.cuda.empty_cache()

    if not prof["gdino"]:
        return
    from PIL import Image
    from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
    proc = AutoProcessor.from_pretrained(str(teachers / "grounding-dino-base"))
    model = AutoModelForZeroShotObjectDetection.from_pretrained(str(teachers / "grounding-dino-base")).to("cuda").eval()
    for source, todo in prof["gdino"].items():
        if source not in srcs:
            continue
        for cls, prompt in todo:
            out = cache / f"gdino_{cls}_{source}.jsonl"
            if out.is_file() and not args.force:
                continue
            res = []
            for n, r in enumerate(srcs[source]):
                im = Image.open(r["image"]).convert("RGB")
                inputs = proc(images=im, text=prompt, return_tensors="pt").to("cuda")
                with torch.no_grad(), torch.autocast("cuda", dtype=torch.float16):
                    outputs = model(**inputs)
                det = proc.post_process_grounded_object_detection(
                    outputs, inputs["input_ids"], threshold=LOW, text_threshold=0.20, target_sizes=[im.size[::-1]])[0]
                boxes = [[cls, *[round(float(v), 1) for v in b], round(float(s), 3)]
                         for b, s in zip(det["boxes"].tolist(), det["scores"].tolist())]
                res.append({"image": r["image"], "boxes": boxes})
                if n % 500 == 0:
                    print("gdino", cls, source, n, flush=True)
            write_manifest(out, res)
            print("gdino", cls, source, len(res), "pictures", flush=True)


def nms_same_class(boxes, thr=0.6):
    out = []
    for b in sorted(boxes, key=lambda b: -b[5]):
        if all(o[0] != b[0] or iou(o[1:5], b[1:5]) < thr for o in out):
            out.append(b)
    return out


def center_in(inner, outer):
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def skin_share(img, box):
    """Share of skin-coloured pixels in the face part of a head box (its middle, lower part): a balaclava shows only
    the eyes (and maybe the mouth); a beanie, which the ImageNet "ski mask" pictures and the teacher also call a ski
    mask, leaves the whole face bare. Same YCrCb ranges as x2console/greeter.py (light and dark skin)."""
    import cv2
    import numpy as np
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    w, h = x2 - x1, y2 - y1
    xa, xb, ya, yb = x1 + w // 5, x2 - w // 5, y1 + int(h * 0.35), y2 - h // 10
    if xb - xa < 6 or yb - ya < 6:
        return None
    ycc = cv2.cvtColor(img[max(0, ya):yb, max(0, xa):xb], cv2.COLOR_BGR2YCrCb).astype(np.int16)
    if ycc.size == 0:
        return None
    lum, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    return float(((lum > 40) & (cr >= 133) & (cr <= 180) & (cb >= 77) & (cb <= 135)).mean())


def balaclava_ok(img, box, max_skin=0.40):
    """A teacher balaclava box worth keeping: head-shaped (not a ski held up, not a whole body) and not a bare face."""
    w, h = box[2] - box[0], box[3] - box[1]
    if not (0.45 <= w / max(h, 1) <= 1.6):
        return False
    s = skin_share(img, box)
    return s is None or s <= max_skin


def resolve(boxes):
    """One object, one class: sunglasses beat glasses, a balaclava beats a hat/helmet/face mask it covers, and the
    surer of hat/helmet wins. Ground-truth boxes (score 2.0) always beat teacher boxes."""
    out = []
    rank = lambda b: -b[5]  # noqa: E731
    for b in sorted(boxes, key=rank):
        clash = False
        for o in out:
            pair, ov = {b[0], o[0]}, iou(b[1:5], o[1:5])
            if pair == {"glasses", "sunglasses"} and ov > 0.4:
                clash = True
            elif pair == {"hat", "helmet"} and (ov > 0.4 or center_in(b[1:5], o[1:5]) or center_in(o[1:5], b[1:5])):
                clash = True
            elif "balaclava" in pair and pair & {"hat", "helmet", "face_mask"} and \
                    (ov > 0.25 or center_in(b[1:5], o[1:5]) or center_in(o[1:5], b[1:5])):
                clash = True
            elif pair == {"gun", "phone"} and ov > 0.4:            # one object: the surer class (ground truth wins)
                clash = True
            if clash:
                break
        if not clash:
            out.append(b)
    return out


def merge(args):
    work = Path(args.work)
    cache = work / "teacher_cache"
    prof = PROFILES[args.profile]
    fill, extra = prof["fill"], prof["extra"]
    import cv2
    teacher = defaultdict(list)                     # image -> teacher boxes
    for f in sorted(cache.glob("*.jsonl")):
        if f.name in IGNORED_CACHE:
            continue
        for r in read_manifest(f):
            teacher[r["image"]].extend(r["boxes"])
    stats = Counter()
    for source, rows in manifests(work).items():
        out_rows = []
        for r in rows:
            labeled = set(r.get("labeled", []))
            gt = [[c, *b, 2.0] for c, *b in r["boxes"]]
            add = []
            img = None
            for c, *b, s in teacher.get(r["image"], []):
                if not box_ok(*b, r["w"], r["h"], min_px=6):
                    continue
                if c == "balaclava":
                    img = cv2.imread(r["image"]) if img is None else img
                    if img is None or not balaclava_ok(img, b):
                        stats[(source, "balaclava", "dropped")] += 1
                        continue
                if c not in fill:
                    continue
                if c not in labeled and s >= fill[c]:
                    add.append([c, *b, s])
                elif c in labeled and s >= extra[c] and all(iou(b, g[1:5]) < 0.3 for g in gt if g[0] == c):
                    add.append([c, *b, s])
            boxes = resolve(gt + nms_same_class(add))
            if source == "skimask" and not any(b[0] == "balaclava" for b in boxes):
                stats[(source, "_picture", "dropped")] += 1     # no sure balaclava: a beanie or a product photo
                continue
            for b in boxes:
                stats[(source, b[0], "gt" if b[5] == 2.0 else "teacher")] += 1
            out_rows.append({**r, "boxes": [[b[0], *b[1:5], b[5]] for b in boxes]})
        write_manifest(work / "labeled" / f"{source}.jsonl", out_rows)
    for k in sorted(k for k in stats if k[2] == "dropped"):
        print("dropped:", k[0], k[1], stats[k])
    for source in sorted({k[0] for k in stats}):
        print(source, {f"{c}:{o}": stats[(source, c, o)] for c in prof["classes"] for o in ("gt", "teacher")
                       if stats[(source, c, o)]})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("infer")
    s.add_argument("--work", required=True)
    s.add_argument("--teachers", required=True)
    s.add_argument("--force", action="store_true")
    s.add_argument("--profile", choices=sorted(PROFILES), default="attire")
    s = sub.add_parser("merge")
    s.add_argument("--work", required=True)
    s.add_argument("--profile", choices=sorted(PROFILES), default="attire")
    args = p.parse_args()
    (infer if args.cmd == "infer" else merge)(args)


if __name__ == "__main__":
    main()
