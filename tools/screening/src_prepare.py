"""The Hugging Face sources -> manifests (see common.py). One sub-command per source:

    python -I src_prepare.py mask_kaggle --dir <hf/mask_kaggle> --out <work>   # 853 pictures, VOC boxes
    python -I src_prepare.py mask_rf     --dir <hf/mask_rf>     --out <work>   # Roboflow COCO export, CC BY 4.0
    python -I src_prepare.py helmet      --zip <helmet-detection-dataset.zip> --out <work> [--train 3500]
    python -I src_prepare.py skimask     --dir <hf/skimask>     --out <work>   # ImageNet "ski mask" pictures, no boxes

Sources and licences (also in tools/screening/README.md):
- hmnshudhmn24/face-mask-detection: the Kaggle "Face Mask Detection" set (andrewmvd, CC0) - with_mask and
  mask_weared_incorrect become face_mask; every face is boxed, so face_mask is complete there.
- najlatsabita/face-mask-detection: Roboflow export, CC BY 4.0 - mask becomes face_mask.
- DeBoniz/helmet-detection-dataset: CC BY 4.0, riders and workers - Helmet becomes helmet (No-Helmet is dropped).
- mlnomad/imnet1k_ski_mask: the ImageNet-1k "ski mask" class (ImageNet terms: non-commercial research) - pictures
  only; the balaclava boxes come from the open-vocabulary teacher in autolabel.py and are checked by eye.
"""
import argparse
import json
import random
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import IMAGE_EXT, box_ok, write_manifest  # noqa: E402


def image_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def mask_kaggle(args):
    root = Path(args.dir)
    rows = []
    for xml in sorted((root / "annotations").glob("*.xml")):
        tree = ET.parse(xml).getroot()
        image = root / "images" / tree.findtext("filename", "")
        if not image.is_file():
            image = (root / "images" / xml.stem).with_suffix(".png")
        if not image.is_file():
            continue
        w, h = image_size(image)
        boxes = []
        for obj in tree.iter("object"):
            name = (obj.findtext("name") or "").strip()
            bb = obj.find("bndbox")
            if bb is None or name not in ("with_mask", "mask_weared_incorrect", "without_mask"):
                continue
            b = [float(bb.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax")]
            if name != "without_mask" and box_ok(*b, w, h, min_px=3):
                boxes.append(["face_mask", *b])
        rows.append({"image": str(image), "w": w, "h": h, "source": "mask_kaggle", "boxes": boxes,
                     "labeled": ["face_mask"], "license": "CC0-1.0 (Kaggle andrewmvd/face-mask-detection)"})
    return rows


def mask_rf(args):
    root = Path(args.dir)
    rows = []
    for split in ("train", "valid", "test"):
        ann = root / split / "_annotations.coco.json"
        if not ann.is_file():
            continue
        d = json.loads(ann.read_text(encoding="utf-8"))
        cats = {c["id"]: c["name"] for c in d["categories"]}
        by_image = {}
        for a in d["annotations"]:
            by_image.setdefault(a["image_id"], []).append(a)
        for im in d["images"]:
            path = root / split / im["file_name"]
            if not path.is_file():
                continue
            w, h = im["width"], im["height"]
            boxes = []
            for a in by_image.get(im["id"], []):
                if cats.get(a["category_id"]) != "mask":
                    continue
                x, y, bw, bh = a["bbox"]
                b = [x, y, x + bw, y + bh]
                if box_ok(*b, w, h, min_px=3):
                    boxes.append(["face_mask", *b])
            # Its "no_mask" pictures are labelled per video, not per picture: many show a mask that is on (checked by
            # eye 2026-12-20), and some pictures have no label at all. Only the pictures with a mask box are used.
            if not boxes:
                continue
            rows.append({"image": str(path), "w": w, "h": h, "source": "mask_rf", "subset": split, "boxes": boxes,
                         "labeled": ["face_mask"], "license": "CC BY 4.0 (najlatsabita/face-mask-detection)"})
    return rows


def unzip_short(zip_path, dest):
    """Unzip a YOLO-layout archive (<split>/images|labels/<name>) under short names: the Roboflow names inside are
    longer than Windows' 260-character path limit. A picture and its label keep one shared short stem."""
    import hashlib
    import zipfile
    dest = Path(dest)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            parts = info.filename.replace("\\", "/").split("/")
            if info.is_dir() or "__MACOSX" in parts or len(parts) < 3 or parts[-2] not in ("images", "labels"):
                continue
            split, kind, name = parts[-3], parts[-2], parts[-1]
            stem, ext = (name.rsplit(".", 1) + [""])[:2]
            # only <split>/<images|labels>/<file>: the target path is built from these fixed names, never from the
            # archive's own folders, so no entry can land outside `dest`
            if split not in ("train", "val", "valid", "test") or not ext.isalnum():
                continue
            if kind == "images" and "." + ext.lower() not in IMAGE_EXT:
                continue
            short = hashlib.sha1(stem.encode("utf-8")).hexdigest()[:16]
            target = dest / split / kind / f"{short}.{ext.lower()}"
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                target.write_bytes(z.read(info))
    return dest


def helmet(args):
    root = Path(args.extracted) if args.extracted else unzip_short(args.zip, Path(args.out) / "extract" / "helmet")
    rng = random.Random(7)
    rows = []
    want = {"train": args.train, "val": args.val, "valid": args.val, "test": args.test}
    for split_dir in sorted(p for p in root.iterdir() if p.is_dir() and p.name in want and (p / "images").is_dir()):
        images = sorted(p for p in (split_dir / "images").iterdir() if p.suffix.lower() in IMAGE_EXT)
        rng.shuffle(images)
        for image in images[: want[split_dir.name]]:
            label = split_dir / "labels" / (image.stem + ".txt")
            w, h = image_size(image)
            boxes = []
            if label.is_file():
                for line in label.read_text(encoding="utf-8", errors="replace").splitlines():
                    f = line.split()
                    if len(f) != 5 or f[0] != "0":
                        continue
                    cx, cy, bw, bh = (float(v) for v in f[1:])
                    b = [(cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h]
                    b = [max(0.0, b[0]), max(0.0, b[1]), min(float(w), b[2]), min(float(h), b[3])]
                    if box_ok(*b, w, h, min_px=3):
                        boxes.append(["helmet", *b])
            rows.append({"image": str(image), "w": w, "h": h, "source": "helmet",
                         "subset": "val" if split_dir.name == "valid" else split_dir.name, "boxes": boxes,
                         "labeled": ["helmet"], "license": "CC BY 4.0 (DeBoniz/helmet-detection-dataset)"})
    return rows


def yolo_source(args):
    """Any YOLO-layout set (<...>/images/<pic> + <...>/labels/<pic>.txt): classes remapped with --map
    ("1:gun,3:knife" - unmapped ids are dropped, so a person or a decoy such as an umbrella stays unboxed background).
    Splits: --split-dirs keeps the set's own train/val folders (its val is halved into val/test by scene); otherwise
    pictures of one scene (the file name without its trailing number) all go to one split, so near-copies of a scene
    are never in both train and test."""
    import hashlib
    import re
    root = Path(args.dir)
    mapping = dict(kv.split(":", 1) for kv in args.map.split(","))
    rows = []
    for image in sorted(p for p in root.rglob("*") if p.suffix.lower() in IMAGE_EXT and "images" in p.parts
                        and ".cache" not in p.parts):
        parts = list(image.parts)
        i = len(parts) - 1 - parts[::-1].index("images")
        label = Path(*parts[:i], "labels", *parts[i + 1:]).with_suffix(".txt")
        if not label.is_file() and not args.allow_unlabeled:
            continue
        try:
            w, h = image_size(image)
        except Exception:
            continue
        boxes = []
        for line in (label.read_text(encoding="utf-8", errors="replace").splitlines() if label.is_file() else []):
            f = line.split()
            if len(f) < 5 or f[0] not in mapping:
                continue
            cx, cy, bw, bh = (float(v) for v in f[1:5])
            b = [max(0.0, (cx - bw / 2) * w), max(0.0, (cy - bh / 2) * h), min(float(w), (cx + bw / 2) * w),
                 min(float(h), (cy + bh / 2) * h)]
            if box_ok(*b, w, h, min_px=3):
                boxes.append([mapping[f[0]], *b])
        group = re.sub(args.group_regex, "", image.stem, flags=re.I) or image.stem
        x = int(hashlib.sha1(f"{args.name}/{group}".encode()).hexdigest()[:8], 16) % 100
        if args.split_dirs:
            own = next((s for s in ("train", "valid", "val", "test") if s in parts[:i]), "train")
            subset = "train" if own == "train" else ("val" if x < 50 else "test")
        else:
            subset = "train" if x < 80 else "val" if x < 90 else "test"
        rows.append({"image": str(image), "w": w, "h": h, "source": args.name, "subset": subset, "boxes": boxes,
                     "labeled": args.labeled.split(","), "license": args.license})
    return rows


def skimask(args):
    import pyarrow.parquet as pq
    out = Path(args.out) / "images" / "skimask"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for parquet in sorted(Path(args.dir).glob("*.parquet")):
        table = pq.read_table(parquet, columns=["image"])
        for n, cell in enumerate(table.column("image").to_pylist()):
            data = cell.get("bytes") if isinstance(cell, dict) else None
            if not data:
                continue
            dest = out / f"{parquet.stem}_{n:05d}.jpg"
            if not dest.is_file():
                import io
                from PIL import Image
                try:
                    Image.open(io.BytesIO(data)).convert("RGB").save(dest, quality=92)
                except Exception:
                    continue
            w, h = image_size(dest)
            rows.append({"image": str(dest), "w": w, "h": h, "source": "skimask", "boxes": [], "labeled": [],
                         "license": "ImageNet-1k terms: non-commercial research (mlnomad/imnet1k_ski_mask)"})
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("mask_kaggle", "mask_rf", "skimask"):
        s = sub.add_parser(name)
        s.add_argument("--dir", required=True)
        s.add_argument("--out", required=True)
    s = sub.add_parser("helmet")
    s.add_argument("--zip", required=True)
    s.add_argument("--extracted", help="use an already extracted folder instead of unzipping again")
    s.add_argument("--out", required=True)
    s.add_argument("--train", type=int, default=3500)
    s.add_argument("--val", type=int, default=400)
    s.add_argument("--test", type=int, default=300)
    s = sub.add_parser("yolo")
    s.add_argument("--dir", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--name", required=True, help="the manifest's name (one per source)")
    s.add_argument("--map", required=True, help='label id -> our class, e.g. "1:gun,3:knife"')
    s.add_argument("--labeled", required=True, help="classes this set boxes on every picture, e.g. gun,knife")
    s.add_argument("--license", required=True)
    s.add_argument("--split-dirs", action="store_true", help="keep the set's own train/val folders")
    s.add_argument("--allow-unlabeled", action="store_true", help="a picture without a label file is a negative")
    s.add_argument("--group-regex", default=r"([_\-\s]?(img|frame)?\d+)$",
                   help="cut from a file name to get its scene (default: a trailing number); (?!) = every file its own")
    args = p.parse_args()
    rows = {"mask_kaggle": mask_kaggle, "mask_rf": mask_rf, "helmet": helmet, "skimask": skimask,
            "yolo": yolo_source}[args.cmd](args)
    path = write_manifest(Path(args.out) / "manifests" / f"{args.name if args.cmd == 'yolo' else args.cmd}.jsonl", rows)
    boxes = sum(len(r["boxes"]) for r in rows)
    print(f"{args.cmd}: {len(rows)} pictures, {boxes} boxes -> {path}")


if __name__ == "__main__":
    main()
