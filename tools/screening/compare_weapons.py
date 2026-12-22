"""Old weapon model vs new, at the score that raises a red event (the D1's --event-conf, 0.65 by default).

    python -I compare_weapons.py --old <d1/models/best.pt> --new <runs/weapons_v1/weights/best.pt>
                                 --dataset <dataset_weapons> --oi-dir <Open Images CSVs> --out <report folder>
                                 [--extra v0=<runs/weapons_v0/weights/best.pt> ...] [--new-tag v1]
                                 [--field <picture or folder> ...] [--field-only] [--conf 0.65]

Three questions, the same pictures for every model (no frame-to-frame confirmation: one still is one look):
1. Weapons found: on the held-out test pictures with a gun or knife, the share of boxed weapons found (IoU >= 0.5);
2. False alarms: on the held-out pictures with NO weapon (phones, cameras, motorcycles, microphones, umbrellas, ...),
   the share of pictures where the model still says gun or knife - per kind of look-alike;
3. Field cases: given pictures (the D1's own false alarms, ...) drawn side by side, one column per model (old on the
   left, --extra models in the middle, new on the right). Pastel red = at or above --conf (an alarm), grey = seen
   but below it (no alarm); every box carries its class and score.
--field-only skips 1 and 2 (quick: just the sheet).
"""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import iou  # noqa: E402

LOOKALIKE = {"/m/050k8": "phone", "/m/07cx4": "phone", "/m/0dv5r": "camera", "/m/04_sv": "motorcycle",
             "/m/0hg7b": "microphone", "/m/0hnnb": "umbrella", "/m/0k1tl": "pen", "/m/0qjjc": "remote control",
             "/m/01lsmm": "scissors", "/m/01kb5b": "torch", "/m/07dd4": "torch", "/m/03wvsk": "hair dryer",
             "/m/0lt4_": "binoculars", "/m/024d2": "calculator", "/m/0bh9flk": "tablet", "/m/01j5ks": "wrench",
             "/m/03l9g": "hammer", "/m/01bms0": "screwdriver", "/m/025fsf": "stapler", "/m/02d1br": "spatula"}
WEAPONS = ("gun", "knife")
FONTS = ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/LeelaUIb.ttf", "DejaVuSans-Bold.ttf")
ALARM, BELOW, QUIET = (252, 165, 165), (190, 190, 190), (200, 200, 205)


def predict(model, paths, conf):
    """path -> [(class name, score, box)] for gun/knife only (other classes, like phone, are not alarms)."""
    out = {}
    names = {i: str(n).lower() for i, n in model.names.items()}
    keep = [i for i, n in names.items() if n in WEAPONS or n in ("pistol", "handgun", "rifle", "firearm")]
    for start in range(0, len(paths), 32):
        chunk = paths[start:start + 32]
        for p, r in zip(chunk, model.predict(chunk, imgsz=640, conf=conf, classes=keep, device=0, verbose=False,
                                              half=True, batch=16)):
            dets = []
            for b, c, s in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist(), r.boxes.conf.tolist()):
                n = names[int(c)]
                dets.append(("knife" if n == "knife" else "gun", float(s), b))
            out[p] = dets
    return out


def font(size):
    from PIL import ImageFont
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def models_of(args):
    """[(column tag, weights)] in sheet order: old, extras, new."""
    models = [("old", args.old)]
    for item in args.extra:
        tag, _, weights = item.partition("=")
        if not tag or not weights:
            raise SystemExit(f"--extra wants tag=weights, got {item!r}")
        models.append((tag, weights))
    models.append((args.new_tag, args.new))
    tags = [t for t, _ in models]
    if len(set(tags)) != len(tags):
        raise SystemExit(f"model tags must differ: {tags}")
    return models


def field_sheet(models, field, conf, out):
    """One row per picture, one column per model; boxes drawn after shrinking, so labels stay readable."""
    from PIL import Image, ImageDraw
    from ultralytics import YOLO
    res = {tag: predict(YOLO(w), [str(f) for f in field], 0.25) for tag, w in models}
    cell, head = 400, 30
    sheet = Image.new("RGB", (cell * len(models), (cell + head) * len(field)), (24, 24, 27))
    d0 = ImageDraw.Draw(sheet)
    f_head, f_box = font(17), font(15)
    lines = []
    for i, f in enumerate(field):
        for j, (tag, _) in enumerate(models):
            im = Image.open(f).convert("RGB")
            s = min((cell - 8) / im.width, (cell - 8) / im.height)
            im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
            d = ImageDraw.Draw(im)
            for c, sc, b in sorted(res[tag][str(f)], key=lambda t: t[1]):  # strongest drawn last, on top
                col = ALARM if sc >= conf else BELOW
                bb = [v * s for v in b]
                d.rectangle(bb, outline=col, width=3 if sc >= conf else 2)
                label = f"{c} {sc:.3f}"  # 3 decimals: 0.648 must not read as 0.65
                ty = bb[1] - 19 if bb[1] >= 19 else bb[1] + 2
                d.rectangle([bb[0], ty, bb[0] + d.textlength(label, font=f_box) + 6, ty + 18], fill=(24, 24, 27))
                d.text((bb[0] + 3, ty + 1), label, fill=col, font=f_box)
            x0, y0 = j * cell, i * (cell + head)
            sheet.paste(im, (x0 + 4, y0 + head))
            alarms = [f"{c} {sc:.3f}" for c, sc, _ in res[tag][str(f)] if sc >= conf]
            d0.text((x0 + 6, y0 + 6), f"{tag}: " + (", ".join(alarms) if alarms else "no alarm"),
                    fill=ALARM if alarms else QUIET, font=f_head)
        lines.append({"picture": f.name, **{tag: [(c, round(sc, 3)) for c, sc, _ in res[tag][str(f)]] for tag, _ in models}})
    sheet.save(out / "field_cases.jpg", quality=88)
    (out / "field_cases.json").write_text(json.dumps(lines, indent=2), encoding="utf-8")
    for ln in lines:
        print(ln)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--new-tag", default="new", help="column name of --new (e.g. v1)")
    p.add_argument("--extra", nargs="*", default=[], help="more models between old and new, as tag=weights")
    p.add_argument("--dataset")
    p.add_argument("--oi-dir")
    p.add_argument("--out", required=True)
    p.add_argument("--field", nargs="*", default=[])
    p.add_argument("--field-only", action="store_true", help="only draw the field sheet")
    p.add_argument("--conf", type=float, default=0.65)
    args = p.parse_args()
    models = models_of(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    field = []
    for f in args.field:
        fp = Path(f)
        field += sorted(q for q in fp.iterdir() if q.suffix.lower() in (".jpg", ".jpeg", ".png")) if fp.is_dir() else [fp]
    if args.field_only:
        if not field:
            raise SystemExit("--field-only needs --field pictures")
        field_sheet(models, field, args.conf, out)
        return
    if not args.dataset or not args.oi_dir:
        raise SystemExit("--dataset and --oi-dir are needed (or --field-only)")
    from ultralytics import YOLO
    ds = Path(args.dataset)
    names = {}
    for line in (ds / "data.yaml").read_text(encoding="utf-8").splitlines():
        if line.startswith("  ") and ":" in line:
            k, v = line.strip().split(":", 1)
            names[int(k)] = v.strip()
    tests = sorted(p for p in (ds / "images" / "test").iterdir())
    gt = {}
    for img in tests:
        lab = ds / "labels" / "test" / (img.stem + ".txt")
        rows = [ln.split() for ln in lab.read_text().splitlines() if ln.strip()] if lab.is_file() else []
        gt[str(img)] = [(names[int(r[0])], *map(float, r[1:5])) for r in rows]
    # what each held-out Open Images look-alike picture shows (its Open Images labels, via the original file name)
    original = {}
    with (ds / "sources.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["split"] == "test":
                original[str(ds / "images" / "test" / r["file"])] = (r["source"], Path(r["original"]).stem)
    kinds = defaultdict(set)
    for sub in ("test-annotations-bbox.csv", "validation-annotations-bbox.csv"):
        with open(Path(args.oi_dir) / sub, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["LabelName"] in LOOKALIKE:
                    kinds[r["ImageID"]].add(LOOKALIKE[r["LabelName"]])
    from PIL import Image
    sizes = {p: Image.open(p).size for p in gt}
    report = {}
    for tag, weights in models:
        model = YOLO(weights)
        preds = predict(model, list(gt), args.conf)
        found, total, fp_pics, neg_pics = Counter(), Counter(), Counter(), Counter()
        for path, boxes in gt.items():
            w, h = sizes[path]
            weapons = [(c, (x - bw / 2) * w, (y - bh / 2) * h, (x + bw / 2) * w, (y + bh / 2) * h)
                       for c, x, y, bw, bh in boxes if c in WEAPONS]
            dets = preds[path]
            for c, *b in weapons:
                total[c] += 1
                if any(dc == c and iou(b, db) >= 0.5 for dc, _, db in dets):
                    found[c] += 1
            if not weapons:
                source, stem = original.get(path, ("", ""))
                kind_set = set(kinds.get(stem, set())) if source == "oi_weapons" else set()
                if source.startswith("sim_umbrella"):
                    kind_set = {"umbrella (CCTV)"}
                if not kind_set:
                    phones = any(c == "phone" for c, *_ in boxes)
                    kind_set = {"phone"} if phones else {"other (no weapon)"}
                for k in kind_set:
                    neg_pics[k] += 1
                    if dets:
                        fp_pics[k] += 1
                neg_pics["ALL look-alike pictures"] += 1
                if dets:
                    fp_pics["ALL look-alike pictures"] += 1
        report[tag] = {"found": {c: f"{found[c]}/{total[c]} = {found[c] / max(1, total[c]):.0%}" for c in WEAPONS},
                       "false_alarm_pictures": {k: f"{fp_pics[k]}/{n} = {fp_pics[k] / max(1, n):.1%}"
                                                for k, n in sorted(neg_pics.items(), key=lambda kv: -kv[1])}}
        del model
    (out / "comparison.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if field:
        field_sheet(models, field, args.conf, out)


if __name__ == "__main__":
    main()
