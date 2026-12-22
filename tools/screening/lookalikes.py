"""More pictures with no weapon for the weapon model (weapons_v2): the things weapons_v1 called a gun or a knife.

The full evaluation on 2026-12-21 (eval_console.py) found v1 ringing red on helmets shown alone (gun or knife up to
0.95), on the backs of heads close up, on violins, banjos, bicycles and sports sticks. Two new sources, both "no gun,
knife or phone boxed" (the teacher still fills in a sure one - autolabel.py, profile weapons):

    python -I lookalikes.py oi     --oi-dir downloads\\openimages --work work_weapons [--name oi_lookalike3]
    python -I lookalikes.py helmet --helmet-manifest work\\manifests\\helmet.jsonl --work work_weapons
                                   --v1 runs\\weapons_v1\\weights\\best.pt [--train-n 1200]

- oi -> manifests/oi_lookalike2.jsonl: Open Images pictures of helmets, heads and hair, musical instruments, bicycles,
  bats, rackets, skis, paddles, tripods - none with a gun, knife or phone box, nor a generic "Weapon" or sword box,
  nor a picture already in oi_weapons. Mostly from Open Images train (to learn from), some from validation and test
  (to measure). Downloads as oi_build.py does (CVDF bucket, at most 1024 px); attribution in attribution/.
- oi --name oi_lookalike3 (weapons_v2b): what v2 still called a weapon - wind and string instruments, paddles, bats,
  handbags and small cases held like a wallet, coins, envelopes, books, microphones, cameras, pens. Open Images train
  only, so the test split stays as v2's.
- helmet -> manifests/helmet_neg.jsonl: the helmet set of the screening model (DeBoniz, CC BY 4.0): riders, workers,
  helmets on their own, bare heads. Its own split is kept (its test pictures are the screening test pictures the
  evaluation used). From train: every picture v1 scores a gun or knife on (>= 0.25: the hard ones) plus a random
  share, up to --train-n; train pictures that look like a test picture (same photo, dHash) are left out.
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
from common import read_manifest, write_manifest  # noqa: E402
from oi_build import BOX_CSV, IMG_CSV, MAX_SIDE, PROFILES, read_boxes  # noqa: E402

# Open Images class -> (name, pictures from train, validation, test)
OI_LOOKALIKES = {
    "/m/0zvk5": ("helmet", 220, 30, 60), "/m/03p3bw": ("bicycle helmet", 140, 20, 40),
    "/m/07qxg_": ("football helmet", 60, 10, 20), "/m/04hgtk": ("human head", 200, 25, 50),
    "/m/03q69": ("human hair", 150, 20, 40), "/m/07y_7": ("violin", 90, 10, 25), "/m/0342h": ("guitar", 140, 20, 40),
    "/m/01xqw": ("cello", 40, 5, 10), "/m/018j2": ("banjo", 25, 3, 8), "/m/06ncr": ("saxophone", 45, 5, 12),
    "/m/07gql": ("trumpet", 45, 5, 12), "/m/0l14j_": ("flute", 30, 4, 8), "/m/07c6l": ("trombone", 30, 4, 8),
    "/m/026t6": ("drum", 45, 5, 12), "/m/0199g": ("bicycle", 180, 25, 50), "/m/01bqk0": ("bicycle wheel", 40, 5, 10),
    "/m/03g8mr": ("baseball bat", 60, 8, 15), "/m/0h8my_4": ("tennis racket", 60, 8, 15), "/m/071p9": ("ski", 35, 5, 10),
    "/m/014y4n": ("paddle", 35, 5, 10), "/m/073bxn": ("tripod", 45, 6, 12), "/m/05441v": ("crutch", 15, 2, 4),
}
# weapons_v2b: what v2 still called a gun or knife (2026-12-21) - wind and string instruments, long things, handbags
# and small cases held like a wallet, microphones, cameras, pens. Open Images train only: the test split stays as v2's.
OI_LOOKALIKES_3 = {
    "/m/06ncr": ("saxophone", 120, 0, 0), "/m/07gql": ("trumpet", 80, 0, 0), "/m/07c6l": ("trombone", 50, 0, 0),
    "/m/0l14j_": ("flute", 60, 0, 0), "/m/05kms": ("oboe", 30, 0, 0), "/m/0319l": ("french horn", 30, 0, 0),
    "/m/07y_7": ("violin", 150, 0, 0), "/m/0342h": ("guitar", 150, 0, 0), "/m/01xqw": ("cello", 60, 0, 0),
    "/m/03qjg": ("harmonica", 30, 0, 0), "/m/0mkg": ("accordion", 40, 0, 0), "/m/018j2": ("banjo", 40, 0, 0),
    "/m/014y4n": ("paddle", 80, 0, 0), "/m/071p9": ("ski", 50, 0, 0), "/m/03g8mr": ("baseball bat", 80, 0, 0),
    "/m/0h8my_4": ("tennis racket", 60, 0, 0), "/m/080hkjn": ("handbag", 200, 0, 0),
    "/m/05676x": ("pencil case", 80, 0, 0), "/m/0242l": ("coin", 80, 0, 0), "/m/0frqm": ("envelope", 60, 0, 0),
    "/m/0bt_c3": ("book", 100, 0, 0), "/m/0hg7b": ("microphone", 100, 0, 0), "/m/0dv5r": ("camera", 100, 0, 0),
    "/m/0k1tl": ("pen", 80, 0, 0),
}
# name -> (classes and caps, the Open Images manifests whose pictures it must not repeat)
OI_SETS = {"oi_lookalike2": (OI_LOOKALIKES, ("oi_weapons",)),
           "oi_lookalike3": (OI_LOOKALIKES_3, ("oi_weapons", "oi_lookalike2"))}
CAP_INDEX = {"train": 1, "validation": 2, "test": 3}


def oi(args):
    oi_dir, work = Path(args.oi_dir), Path(args.work)
    rng = random.Random(args.seed)
    table, before = OI_SETS[args.name]
    prof = dict(PROFILES["weapons"], negatives={m: 1 for m in table})
    have = {Path(r["image"]).stem for name in before for r in read_manifest(work / "manifests" / f"{name}.jsonl")}
    picked, count = {}, Counter()
    for subset in ("validation", "test", "train"):
        if not any(spec[CAP_INDEX[subset]] for spec in table.values()):
            continue
        print("reading", subset, flush=True)
        boxes, skip, negs = read_boxes(oi_dir / BOX_CSV[subset], prof)
        wanted = set().union(*negs.values())
        rows = {}
        with open(oi_dir / IMG_CSV[subset], newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["ImageID"] in wanted:
                    rows[r["ImageID"]] = r
        for mid, spec in table.items():
            cap = spec[CAP_INDEX[subset]]
            cands = sorted(i for i in negs.get(mid, ()) if i in rows and i not in boxes and i not in skip
                           and i not in have and i not in picked and rows[i]["Rotation"] in ("", "0", "0.0"))
            rng.shuffle(cands)
            for image in cands[:cap]:
                picked[image] = (subset, spec[0], rows[image])
                count[(subset, spec[0])] += 1
        print(" ", {k[1]: v for k, v in count.items() if k[0] == subset}, flush=True)
    img_dir = work / "images" / args.name
    img_dir.mkdir(parents=True, exist_ok=True)

    def fetch(image):
        subset, kind, r = picked[image]
        dest = img_dir / f"{image}.jpg"
        try:
            from PIL import Image
            if not dest.is_file():
                with urllib.request.urlopen(f"https://open-images-dataset.s3.amazonaws.com/{subset}/{image}.jpg",
                                            timeout=60) as resp:
                    im = Image.open(io.BytesIO(resp.read())).convert("RGB")
                if max(im.size) > MAX_SIDE:
                    s = MAX_SIDE / max(im.size)
                    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
                im.save(dest, quality=90)
            with Image.open(dest) as im:
                w, h = im.size
        except Exception as exc:                            # a missing or broken picture: leave it out
            return None, f"{image}: {exc}"
        return {"image": str(dest), "w": w, "h": h, "source": args.name, "subset": subset, "kind": kind,
                "boxes": [], "labeled": ["gun", "knife", "phone"], "license": r["License"], "author": r["Author"],
                "url": r["OriginalLandingURL"]}, None

    print("downloading", len(picked), "pictures", flush=True)
    out, errors = [], []
    with ThreadPoolExecutor(args.workers) as ex:
        for row, err in ex.map(fetch, sorted(picked)):
            (out.append(row) if row else errors.append(err))
    write_manifest(work / "manifests" / f"{args.name}.jsonl", out)
    att = work / "attribution"
    att.mkdir(parents=True, exist_ok=True)
    with (att / f"{args.name}.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "license", "author", "source_page"])
        for row in out:
            w.writerow([Path(row["image"]).name, row["license"], row["author"], row["url"]])
    print("done:", len(out), "pictures,", len(errors), "failed;",
          dict(Counter(r["subset"] for r in out)), dict(Counter(r["kind"] for r in out)))
    for e in errors[:10]:
        print("  failed:", e)


def dhash(path):
    from PIL import Image
    with Image.open(path) as im:
        g = im.convert("L").resize((9, 8), Image.BILINEAR)
    px = list(g.getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def helmet(args):
    work = Path(args.work)
    rng = random.Random(args.seed)
    rows = read_manifest(args.helmet_manifest)
    by = defaultdict(list)
    for r in rows:
        by[r["subset"]].append(r)
    tests = [dhash(r["image"]) for r in by["test"]]
    near = lambda h: any(bin(h ^ t).count("1") <= args.same_photo for t in tests)  # noqa: E731
    train = [r for r in by["train"] if not near(dhash(r["image"]))]
    print(f"helmet set: {len(rows)} pictures; train {len(by['train'])}, of which {len(by['train']) - len(train)}"
          " look like a test picture and are left out", flush=True)
    from ultralytics import YOLO
    model = YOLO(args.v1)
    arms = {i for i, n in model.names.items() if n in ("gun", "knife")}
    score = {}
    paths = [r["image"] for r in train]
    for start in range(0, len(paths), 64):
        for path, res in zip(paths[start:start + 64], model.predict(paths[start:start + 64], imgsz=640, conf=0.25,
                                                                   classes=sorted(arms), half=True, device=0,
                                                                   verbose=False, batch=32)):
            score[path] = max(res.boxes.conf.tolist(), default=0.0)
    hard = [r for r in train if score[r["image"]] >= 0.25]
    rest = [r for r in train if score[r["image"]] < 0.25]
    rng.shuffle(rest)
    keep = hard + rest[:max(0, args.train_n - len(hard))]
    print(f"train: {len(hard)} that v1 calls a gun or knife (>= 0.25), "
          f"{sum(score[r['image']] >= 0.65 for r in train)} of them at red; kept {len(keep)}", flush=True)
    out = []
    for r in sorted(keep, key=lambda r: r["image"]) + by["val"] + by["test"]:
        out.append({"image": r["image"], "w": r["w"], "h": r["h"], "source": "helmet_neg", "subset": r["subset"],
                    "boxes": [], "labeled": [], "license": r.get("license", ""),
                    "v1_arm_score": round(score.get(r["image"], -1.0), 3)})
    write_manifest(work / "manifests" / "helmet_neg.jsonl", out)
    print("done:", dict(Counter(r["subset"] for r in out)))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("oi")
    s.add_argument("--name", choices=sorted(OI_SETS), default="oi_lookalike2")
    s.add_argument("--oi-dir", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--workers", type=int, default=32)
    s.add_argument("--seed", type=int, default=23)
    s = sub.add_parser("helmet")
    s.add_argument("--helmet-manifest", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--v1", required=True)
    s.add_argument("--train-n", type=int, default=1200)
    s.add_argument("--same-photo", type=int, default=6, help="dHash bits that may differ for 'the same photo'")
    s.add_argument("--seed", type=int, default=23)
    args = p.parse_args()
    (oi if args.cmd == "oi" else helmet)(args)


if __name__ == "__main__":
    main()
