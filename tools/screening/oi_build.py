"""Open Images V7 -> pictures + manifest for one model (a profile):

    python -I oi_build.py --oi-dir <folder with the Open Images CSVs> --out <work folder> [--profile attire|weapons]

attire  (the screening model): sunglasses, glasses, hat, helmet - plus faces wearing none of them.
weapons (the weapon model):    gun, knife, phone - plus look-alikes nobody should call a weapon (cameras, microphones,
                               motorcycles, umbrellas, pens, remote controls, scissors, torches, hair dryers, ...).

Reads the box CSVs (validation, test and - if present - oidv6-train) and the image CSVs (licence, author, rotation),
picks pictures, downloads them from the CVDF bucket (open-images-dataset.s3.amazonaws.com, no account needed), shrinks
them to at most 1024 px and writes manifests/<name>.jsonl. Open Images boxes: CC BY 4.0 (Google); the pictures are
Flickr photos under the licence in their row (CC BY 2.0) - attribution goes to <out>/attribution/<name>.csv.

Skipped: rotated pictures (their boxes are for the turned picture), drawings (IsDepiction), group boxes (IsGroupOf -
one box around several objects), and pictures with a class that sits between ours (attire: goggles; weapons: the
generic "Weapon" and "Sword" boxes, which may hide an unlabelled gun or knife).
"""
import argparse
import csv
import io
import random
import sys
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import box_ok, iou, write_manifest  # noqa: E402

PROFILES = {
    "attire": {
        "name": "openimages",
        "ours": {"/m/017ftj": "sunglasses", "/m/0jyfg": "glasses",
                 "/m/02dl1y": "hat", "/m/025rp__": "hat", "/m/02fq_6": "hat", "/m/02jfl0": "hat", "/m/02wbtzl": "hat",
                 "/m/0zvk5": "helmet", "/m/03p3bw": "helmet", "/m/07qxg_": "helmet"},
        "skip": {"/m/02_n6y"},                                   # goggles
        "negatives": {"/m/0dzct": 1500},                         # human faces with none of ours
        "negatives_from_train": False,
        "caps": {"sunglasses": 4000, "glasses": 2600, "hat": 2600, "helmet": 2200},
        "order": ("sunglasses", "helmet", "hat", "glasses"),     # rarest first, so the caps leave room for them
    },
    "weapons": {
        "name": "oi_weapons",
        "ours": {"/m/0gxl3": "gun", "/m/06c54": "gun", "/m/06nrc": "gun",
                 "/m/04ctx": "knife", "/m/058qzx": "knife", "/m/02gzp": "knife",
                 "/m/050k8": "phone", "/m/07cx4": "phone"},
        "skip": {"/m/083kb", "/m/06y5r"},                        # generic "Weapon", sword
        # look-alikes (pistol-shaped, held in a hand, dark and L-shaped, long and thin): pictures with none of ours
        "negatives": {"/m/0dv5r": 450, "/m/04_sv": 700, "/m/0hg7b": 300, "/m/0hnnb": 300, "/m/0k1tl": 250,
                      "/m/0qjjc": 200, "/m/01lsmm": 250, "/m/01kb5b": 70, "/m/07dd4": 30, "/m/03wvsk": 30,
                      "/m/0lt4_": 120, "/m/024d2": 150, "/m/0bh9flk": 250, "/m/01j5ks": 60, "/m/03l9g": 110,
                      "/m/01bms0": 50, "/m/025fsf": 50, "/m/02d1br": 40},
        "negatives_from_train": True,
        "caps": {"knife": 5000, "gun": 3200, "phone": 2600},
        "order": ("knife", "gun", "phone"),
    },
}
BOX_CSV = {"validation": "validation-annotations-bbox.csv", "test": "test-annotations-bbox.csv",
           "train": "oidv6-train-annotations-bbox.csv"}
IMG_CSV = {"validation": "validation-images-with-rotation.csv", "test": "test-images-with-rotation.csv",
           "train": "train-images-boxable-with-rotation.csv"}
MAX_SIDE = 1024


def read_boxes(path, prof):
    """ImageID -> list of (class, x1, y1, x2, y2 as fractions); the pictures to skip; negative candidates by kind."""
    ours, skip_mids, neg_mids = prof["ours"], prof["skip"], prof["negatives"]
    boxes, skip, negs = defaultdict(list), set(), defaultdict(set)
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            label, image = r["LabelName"], r["ImageID"]
            if label in skip_mids:
                skip.add(image)
            elif label in neg_mids:
                negs[label].add(image)
            elif label in ours:
                if r["IsGroupOf"] == "1" or r["IsDepiction"] == "1":
                    skip.add(image)
                    continue
                boxes[image].append((ours[label], float(r["XMin"]), float(r["YMin"]), float(r["XMax"]), float(r["YMax"])))
    return boxes, skip, negs


def dedupe(items, order):
    """Parent and child classes (Hat + Fedora, Knife + Kitchen knife) give two boxes on one object; glasses and
    sunglasses, hats and helmets likewise."""
    out = []
    rank = {c: i for i, c in enumerate(order)}
    for c, *b in sorted(items, key=lambda t: rank.get(t[0], 99)):
        clash = False
        for c2, *b2 in out:
            o = iou(b, b2)
            if (c == c2 and o > 0.6) or ({c, c2} == {"glasses", "sunglasses"} and o > 0.5) or \
               ({c, c2} == {"hat", "helmet"} and o > 0.6):
                clash = True
                break
        if not clash:
            out.append((c, *b))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--oi-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", choices=sorted(PROFILES), default="attire")
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    prof = PROFILES[args.profile]
    oi, out = Path(args.oi_dir), Path(args.out)
    rng = random.Random(args.seed)
    labeled = sorted(set(prof["ours"].values()))

    picked, meta = {}, {}                                   # image -> (subset, boxes)
    neg_count = Counter()
    for subset in ("validation", "test", "train"):
        if not (oi / BOX_CSV[subset]).is_file() or not (oi / IMG_CSV[subset]).is_file():
            print("skip subset (CSV missing):", subset)
            continue
        print("reading", subset, flush=True)
        boxes, skip, negs = read_boxes(oi / BOX_CSV[subset], prof)
        wanted = set(boxes) | set().union(*negs.values()) if negs else set(boxes)
        rows = {}
        with open(oi / IMG_CSV[subset], newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["ImageID"] in wanted:
                    rows[r["ImageID"]] = r
        ok = lambda i: i in rows and i not in skip and rows[i]["Rotation"] in ("", "0", "0.0")  # noqa: E731
        by_class = defaultdict(list)
        for image, items in boxes.items():
            if ok(image):
                for c in {c for c, *_ in items}:
                    by_class[c].append(image)
        for c in by_class:
            rng.shuffle(by_class[c])
        counts = Counter()
        for image in picked:
            for c in {c for c, *_ in picked[image][1]}:
                counts[c] += 1
        for c in prof["order"]:
            for image in by_class[c]:
                if counts[c] >= prof["caps"][c]:
                    break
                if image in picked:
                    continue
                items = dedupe(boxes[image], prof["order"])
                picked[image] = (subset, items)
                meta[image] = rows[image]
                for cc in {cc for cc, *_ in items}:
                    counts[cc] += 1
        if subset != "train" or prof["negatives_from_train"]:
            for mid, cap in prof["negatives"].items():
                cands = sorted(i for i in negs.get(mid, ()) if i not in boxes and ok(i))
                rng.shuffle(cands)
                for image in cands:
                    if neg_count[mid] >= cap:
                        break
                    if image in picked:
                        continue
                    picked[image] = (subset, [])
                    meta[image] = rows[image]
                    neg_count[mid] += 1
        print("  picked so far:", dict(counts), "| negatives:", sum(neg_count.values()), flush=True)

    img_dir = out / "images" / prof["name"]
    img_dir.mkdir(parents=True, exist_ok=True)

    def fetch(image):
        subset, items = picked[image]
        dest = img_dir / f"{image}.jpg"
        try:
            if not dest.is_file():
                url = f"https://open-images-dataset.s3.amazonaws.com/{subset}/{image}.jpg"
                with urllib.request.urlopen(url, timeout=60) as r:
                    data = r.read()
                from PIL import Image
                im = Image.open(io.BytesIO(data)).convert("RGB")
                if max(im.size) > MAX_SIDE:
                    s = MAX_SIDE / max(im.size)
                    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
                im.save(dest, quality=90)
            from PIL import Image
            with Image.open(dest) as im:
                w, h = im.size
        except Exception as exc:                            # a missing or broken picture: leave it out
            return None, f"{image}: {exc}"
        out_boxes = []
        for c, x1, y1, x2, y2 in items:
            b = [round(x1 * w, 1), round(y1 * h, 1), round(x2 * w, 1), round(y2 * h, 1)]
            if box_ok(*b, w, h):
                out_boxes.append([c, *b])
        r = meta[image]
        row = {"image": str(dest), "w": w, "h": h, "source": prof["name"], "subset": subset,
               "boxes": out_boxes, "labeled": labeled,
               "license": r["License"], "author": r["Author"], "url": r["OriginalLandingURL"]}
        return row, None

    print("downloading", len(picked), "pictures", flush=True)
    rows, errors = [], []
    with ThreadPoolExecutor(args.workers) as ex:
        for n, (row, err) in enumerate(ex.map(fetch, list(picked)), 1):
            (rows.append(row) if row else errors.append(err))
            if n % 500 == 0:
                print(f"  {n}/{len(picked)}", flush=True)
    write_manifest(out / "manifests" / f"{prof['name']}.jsonl", rows)
    att = out / "attribution"
    att.mkdir(parents=True, exist_ok=True)
    with (att / f"{prof['name']}.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "license", "author", "source_page"])
        for row in rows:
            w.writerow([Path(row["image"]).name, row["license"], row["author"], row["url"]])
    per = Counter(c for row in rows for c in {b[0] for b in row["boxes"]} or {"negative"})
    print("done:", len(rows), "pictures,", len(errors), "failed;", dict(per))
    for e in errors[:10]:
        print("  failed:", e)


if __name__ == "__main__":
    main()
