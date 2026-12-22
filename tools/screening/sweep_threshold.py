"""Alarm score sweep for one weapon class: one prediction pass at a low score, then found% / false-alarm% per threshold.

    python -I sweep_threshold.py --weights <runs/weapons_v1/weights/best.pt> --dataset <dataset_weapons_v0>
                                 --oi-dir <Open Images CSVs> --out <report.json> [--sweep knife] [--fixed 0.65]
                                 [--only-source haris]

Only the swept class's threshold moves; the other weapon class stays at --fixed (the D1's red-event score, 0.65).
Counting as in compare_weapons.py: found = a boxed weapon matched by the same class at IoU >= 0.5; false alarm = a
picture with no weapon where the model still says gun or knife at or above its threshold ("said <class>": the swept
class was among them). One still is one look: the console's 3-of-5 frame confirmation is not applied here.
"""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import iou  # noqa: E402
from compare_weapons import LOOKALIKE, WEAPONS, predict  # noqa: E402

STEPS = (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--weights", required=True)
    p.add_argument("--dataset", required=True)
    p.add_argument("--oi-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--sweep", default="knife", choices=WEAPONS)
    p.add_argument("--fixed", type=float, default=0.65, help="threshold of the other weapon class")
    p.add_argument("--only-source", help="only this source's test pictures (from the dataset's sources.csv)")
    args = p.parse_args()
    from PIL import Image
    from ultralytics import YOLO
    ds = Path(args.dataset)
    names = {}
    for line in (ds / "data.yaml").read_text(encoding="utf-8").splitlines():
        if line.startswith("  ") and ":" in line:
            k, v = line.strip().split(":", 1)
            names[int(k)] = v.strip()
    original = {}
    with (ds / "sources.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["split"] == "test":
                original[str(ds / "images" / "test" / r["file"])] = (r["source"], Path(r["original"]).stem)
    gt = {}
    for img in sorted((ds / "images" / "test").iterdir()):
        if args.only_source and original.get(str(img), ("",))[0] != args.only_source:
            continue
        lab = ds / "labels" / "test" / (img.stem + ".txt")
        rows = [ln.split() for ln in lab.read_text().splitlines() if ln.strip()] if lab.is_file() else []
        gt[str(img)] = [(names[int(r[0])], *map(float, r[1:5])) for r in rows]
    if not gt:
        raise SystemExit(f"no test pictures{' from ' + args.only_source if args.only_source else ''}")
    kinds = defaultdict(set)
    for sub in ("test-annotations-bbox.csv", "validation-annotations-bbox.csv"):
        with open(Path(args.oi_dir) / sub, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["LabelName"] in LOOKALIKE:
                    kinds[r["ImageID"]].add(LOOKALIKE[r["LabelName"]])
    sizes = {q: Image.open(q).size for q in gt}
    preds = predict(YOLO(args.weights), list(gt), min(STEPS + (args.fixed,)) - 0.05)
    other = next(c for c in WEAPONS if c != args.sweep)
    rows = []
    for t in STEPS:
        found, total, fp, neg = Counter(), Counter(), Counter(), Counter()
        for path, boxes in gt.items():
            w, h = sizes[path]
            dets = [(c, s, b) for c, s, b in preds[path] if s >= (t if c == args.sweep else args.fixed)]
            weapons = [(c, (x - bw / 2) * w, (y - bh / 2) * h, (x + bw / 2) * w, (y + bh / 2) * h)
                       for c, x, y, bw, bh in boxes if c in WEAPONS]
            for c, *b in weapons:
                total[c] += 1
                if any(dc == c and iou(b, db) >= 0.5 for dc, _, db in dets):
                    found[c] += 1
            if not weapons:
                source, stem = original.get(path, ("", ""))
                ks = set(kinds.get(stem, set())) if source == "oi_weapons" else set()
                if not ks:
                    ks = {"phone"} if any(c == "phone" for c, *_ in boxes) else {"other"}
                said = any(c == args.sweep for c, _, _ in dets)
                for k in ks | {"ALL"}:
                    neg[k] += 1
                    fp[k] += bool(dets)
                    fp[k + " said"] += said
        pct = lambda a, b: f"{a}/{b} = {a / max(1, b):.1%}"  # noqa: E731
        rows.append({"threshold": t,
                     f"{args.sweep}_found": pct(found[args.sweep], total[args.sweep]),
                     f"{other}_found (at {args.fixed})": pct(found[other], total[other]),
                     "false_alarm_pictures": pct(fp["ALL"], neg["ALL"]),
                     f"of which said {args.sweep}": pct(fp["ALL said"], neg["ALL"]),
                     f"said {args.sweep}, by kind": {k: f"{fp[k + ' said']}/{neg[k]}" for k in
                                                     sorted(neg, key=lambda k: -neg[k]) if k != "ALL" and fp[k + " said"]}})
    meta = {"weights": args.weights, "dataset": str(ds), "only_source": args.only_source, "pictures": len(gt),
            "sweep": args.sweep, "fixed": args.fixed}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"meta": meta, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    for r in rows:
        print(" | ".join(f"{k} {v}" for k, v in r.items()))


if __name__ == "__main__":
    main()
