"""More people holding guns and knives for the weapon model (weapons_v3), aimed at what v2b missed (defects_v2b):
small guns on CCTV, big close-up knives, knives cutting food. Each source becomes a manifest in work_weapons\\manifests
(autolabel.py then fills the classes a source does not box, build_dataset.py splits by the "subset" given here).

    python -I v3_sources.py coco --ann downloads\\weapons\\coco\\annotations_trainval2017.zip --work work_weapons
    python -I v3_sources.py mgd  --zip downloads\\weapons\\mgd\\MGD.zip --work work_weapons --test-dir dataset_weapons_v2
    python -I v3_sources.py mock --zip downloads\\weapons\\mock_attack\\weapons_images_2fps.zip --work work_weapons
                                 --test-dir dataset_weapons_v2

- coco: COCO 2017 pictures with a knife (boxes: knife, cell phone -> phone; COCO boxes every knife and phone in a
  picture). Only pictures whose Flickr licence allows commercial use (CC BY, CC BY-SA, no known restrictions, US
  government). Kept: a knife on or by a person (held, >= 0.3% of the picture) and big knives (>= 2%, e.g. cutting food).
  train2017 -> train, val2017 -> test (a new "knives in daily use" test).
- mgd: Monash Guns Dataset (MGD2020, Pascal VOC, pistols in CCTV-like scenes). Licence of the pictures not stated
  (MIT covers the code). Its own ImageSets split when there is one.
- mock: Mock Attack (Univ. of Seville, CC BY-NC 4.0: NOT for commercial use) - real indoor CCTV, small handguns.
For mgd and mock, pictures that look like a picture of the existing test split (same scene, dHash) are left out of
training: the Haris set already holds some of their frames, some of them in its test split.
"""
import argparse
import io
import json
import random
import sys
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import write_manifest  # noqa: E402

MAX_SIDE = 1024
COCO_OK_LICENSES = {4: "CC BY 2.0", 5: "CC BY-SA 2.0", 7: "No known copyright restrictions", 8: "United States Government Work"}


def shrink_save(data_or_path, dest):
    """bytes, a path or a PIL picture -> at most MAX_SIDE px, saved as JPEG; returns (size, scale)"""
    from PIL import Image
    if isinstance(data_or_path, Image.Image):
        im = data_or_path.convert("RGB")
    else:
        im = Image.open(io.BytesIO(data_or_path) if isinstance(data_or_path, bytes) else data_or_path).convert("RGB")
    s = min(1.0, MAX_SIDE / max(im.size))
    if s < 1.0:
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    im.save(dest, quality=90)
    return im.size, s


# ------------------------------------------------------------------------------------------------------------- coco
def inside(k, p, margin=0.1):
    """knife box centre within the person box grown by margin (x, y, w, h boxes)"""
    cx, cy = k[0] + k[2] / 2, k[1] + k[3] / 2
    return p[0] - margin * p[2] <= cx <= p[0] + p[2] * (1 + margin) and p[1] - margin * p[3] <= cy <= p[1] + p[3] * (1 + margin)


def coco(args):
    work = Path(args.work)
    rng = random.Random(args.seed)
    zf = zipfile.ZipFile(args.ann)
    picked = []
    for split, subset, cap_held, cap_big in (("train2017", "train", args.held, args.big), ("val2017", "test", 10 ** 6, 10 ** 6)):
        d = json.loads(zf.read(f"annotations/instances_{split}.json"))
        anns = {}
        for a in d["annotations"]:
            if a["category_id"] in (1, 49, 77) and not a["iscrowd"]:
                anns.setdefault(a["image_id"], []).append(a)
        held, big = [], []
        for img in d["images"]:
            if img["license"] not in COCO_OK_LICENSES:
                continue
            al = anns.get(img["id"], [])
            knives = [a["bbox"] for a in al if a["category_id"] == 49]
            if not knives:
                continue
            area = max(k[2] * k[3] for k in knives) / (img["width"] * img["height"])
            persons = [a["bbox"] for a in al if a["category_id"] == 1]
            if area >= 0.003 and any(inside(k, p) for k in knives for p in persons):
                held.append(img)
            elif area >= 0.02:
                big.append(img)
        rng.shuffle(held)
        rng.shuffle(big)
        for img in held[:cap_held] + big[:cap_big]:
            picked.append((subset, img, anns.get(img["id"], [])))
        print(split, "held:", len(held), "big:", len(big), "-> kept", min(len(held), cap_held) + min(len(big), cap_big), flush=True)
    img_dir = work / "images" / "coco_knife"
    img_dir.mkdir(parents=True, exist_ok=True)

    def fetch(item):
        subset, img, al = item
        dest = img_dir / img["file_name"]
        try:
            if not dest.is_file():
                with urllib.request.urlopen(img["coco_url"], timeout=60) as r:
                    shrink_save(r.read(), dest)
            from PIL import Image
            with Image.open(dest) as im:
                w, h = im.size
        except Exception as exc:
            return None, f"{img['file_name']}: {exc}"
        s = w / img["width"]
        boxes = []
        for a in al:
            c = {49: "knife", 77: "phone"}.get(a["category_id"])
            if c:
                x, y, bw, bh = (v * s for v in a["bbox"])
                if bw >= 4 and bh >= 4:
                    boxes.append([c, round(x, 1), round(y, 1), round(x + bw, 1), round(y + bh, 1)])
        return {"image": str(dest), "w": w, "h": h, "source": "coco_knife", "subset": subset, "boxes": boxes,
                "labeled": ["knife", "phone"], "license": COCO_OK_LICENSES[img["license"]], "url": img.get("flickr_url", "")}, None

    rows, errors = [], []
    with ThreadPoolExecutor(32) as ex:
        for row, err in ex.map(fetch, picked):
            (rows.append(row) if row else errors.append(err))
    write_manifest(work / "manifests" / "coco_knife.jsonl", rows)
    print("coco_knife:", len(rows), "pictures,", len(errors), "failed;", dict(Counter(r["subset"] for r in rows)),
          dict(Counter(b[0] for r in rows for b in r["boxes"])))


# ------------------------------------------------------------------------------------------------------ shared bits
def dhash_img(im):
    from PIL import Image
    g = im.convert("L").resize((9, 8), Image.BILINEAR)
    px = list(g.tobytes())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def test_hashes(test_dir):
    from PIL import Image
    out = []
    for q in sorted((Path(test_dir) / "images" / "test").iterdir()):
        with Image.open(q) as im:
            out.append(dhash_img(im))
    return out


def near_any(h, hashes, bits):
    return any(bin(h ^ t).count("1") <= bits for t in hashes)


# ------------------------------------------------------------------------------------------------------------- mock
MOCK_CLASSES = {"Handgun": "gun", "Short_rifle": "gun", "Knife": "knife"}


def mock(args):
    """Mock Attack: Cam1/Cam5/Cam7 CCTV frames at 2 fps, a Pascal VOC .xml beside each .jpg. --test-cam goes whole to
    test (a camera no model has trained on); the others to train, minus frames like a picture of the test split."""
    import re
    import xml.etree.ElementTree as ET
    from PIL import Image
    work = Path(args.work)
    rng = random.Random(args.seed)
    zf = zipfile.ZipFile(args.zip)
    tests = test_hashes(args.test_dir)
    out_dir = work / "images" / "mock_attack"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, stats = [], Counter()
    for n in sorted(x for x in zf.namelist() if x.endswith(".xml")):
        cam = re.search(r"(Cam\d+)", n).group(1)
        root = ET.fromstring(zf.read(n))
        objs = []
        for o in root.findall("object"):
            c = MOCK_CLASSES.get((o.findtext("name") or "").strip())
            b = o.find("bndbox")
            if c and b is not None:
                objs.append([c] + [float(b.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax")])
        if not objs and rng.random() > args.empty_share:
            continue                                # most frames with nobody armed are near-copies of each other
        subset = "test" if cam == args.test_cam else "train"
        im = Image.open(io.BytesIO(zf.read(n[:-4] + ".jpg")))
        if subset == "train" and near_any(dhash_img(im), tests, args.same_photo):
            stats[(cam, "dropped: like a test picture")] += 1
            continue
        dest = out_dir / Path(n[:-4] + ".jpg").name
        (w, h), s = shrink_save(im, dest)
        boxes = [[c, round(x1 * s, 1), round(y1 * s, 1), round(x2 * s, 1), round(y2 * s, 1)] for c, x1, y1, x2, y2 in objs
                 if (x2 - x1) * s >= 3 and (y2 - y1) * s >= 3]
        rows.append({"image": str(dest), "w": w, "h": h, "source": "mock_attack", "subset": subset, "boxes": boxes,
                     "labeled": ["gun", "knife"], "license": "CC BY-NC 4.0 (Mock Attack, Univ. of Seville) - non-commercial"})
        stats[(cam, subset, "armed" if boxes else "no weapon")] += 1
    write_manifest(work / "manifests" / "mock_attack.jsonl", rows)
    for k in sorted(stats):
        print(k, stats[k])
    print("mock_attack:", len(rows), "pictures;", dict(Counter(b[0] for r in rows for b in r["boxes"])))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("mock")
    s.add_argument("--zip", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--test-dir", required=True, help="the dataset whose test split must not leak (dataset_weapons_v2)")
    s.add_argument("--test-cam", default="Cam1")
    s.add_argument("--empty-share", type=float, default=0.15, help="share of frames with no weapon to keep")
    s.add_argument("--same-photo", type=int, default=8)
    s.add_argument("--seed", type=int, default=37)
    s = sub.add_parser("coco")
    s.add_argument("--ann", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--held", type=int, default=1400)
    s.add_argument("--big", type=int, default=600)
    s.add_argument("--seed", type=int, default=31)
    args = p.parse_args()
    {"coco": coco, "mock": mock}[args.cmd](args)


if __name__ == "__main__":
    main()
