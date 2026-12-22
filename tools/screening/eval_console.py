"""Score the console's screening as installed: the ONNX models in data\\models\\screening, the console's own code
(x2console.screening: OnnxDetector, TierEngine) and its rules, on held-out test pictures no model trained on.
One still = three looks (a thing counts after 3 of 5 looks), as try_stills.py does. Run it with the console's own
Python, so onnxruntime is the console's:

    .venv\\Scripts\\python.exe -I tools\\screening\\eval_console.py --attire <dataset> --weapons <dataset_weapons_v1>
                                    --out <folder> [--part all|attire|weapons|speed] [--limit N] [--speed-n 100]

1. attire - the screening model's test split (person, sunglasses, glasses, hat, helmet, face_mask, balaclava):
   - each class at the console's own score: found = labelled boxes the console matched (IoU >= 0.5, same class),
     right = the console's boxes of that class that match a label;
   - tiers: the labels and the console's detections each go through the same TierEngine, people are paired by box
     overlap (IoU >= 0.5): the tier from the labels vs the tier the console gives (people missed / made up apart);
   - the highest tier in each picture (what the dashboard would show): labels vs console.
2. weapons - the weapon model's test split (set A = Open Images + Simuletic, set B = Haris, mostly held in a hand):
   - guns and knives found at the console's red scores;
   - pictures that ring red: with a gun or knife (should) / without one (should not; phones on their own line).
3. speed - one frame at a time as the console's loop runs it: both models, the TierEngine, the drawing and the JPEG.

Labels of a class a source does not draw were made by teacher models (README): found / tier here are measured
against those labels, which are good but not perfect - look at the sheets of wrong pictures before trusting a number.
"""
import argparse
import csv
import io
import json
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from x2console import config  # noqa: E402
from x2console.screening import (RANK, TIER_TH, TIERS, WEAPONS, Det, OnnxDetector, Screening,  # noqa: E402
                                 TierEngine, check_rules, default_rules, iou, tag_font)

EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
LOOKS, STEP_S, MAX_W = 3, 0.2, 960


def names_of(data_yaml):
    """Class names from a data.yaml as build_dataset.py writes it ("names:" then "  0: person" lines)."""
    names, inside = {}, False
    for line in Path(data_yaml).read_text(encoding="utf-8").splitlines():
        if line.strip() == "names:":
            inside = True
        elif inside:
            if not line.startswith((" ", "\t")):
                break
            k, _, v = line.strip().partition(":")
            names[int(k)] = v.strip()
    return names


def load(path, label_dir=None, names=None):
    """A test picture shrunk like the D1 preview (at most 960 px wide) and its labels as Dets in those pixels."""
    import cv2
    img = cv2.imread(str(path))
    if img is None:
        return None, []
    if img.shape[1] > MAX_W:
        img = cv2.resize(img, (MAX_W, round(img.shape[0] * MAX_W / img.shape[1])), interpolation=cv2.INTER_AREA)
    H, W = img.shape[:2]
    labels = []
    lab = Path(label_dir) / (Path(path).stem + ".txt") if label_dir else None
    for line in (lab.read_text().splitlines() if lab and lab.is_file() else []):
        p = line.split()
        if len(p) != 5 or int(p[0]) not in names:
            continue
        cx, cy, w, h = (float(v) for v in p[1:])
        labels.append(Det(names[int(p[0])], 1.0, ((cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H)))
    return img, labels


def console(base, det, wdet, rules):
    """A fresh Screening (the console's own class) in a folder of its own, with these rules."""
    folder = Path(tempfile.mkdtemp(dir=base))
    (folder / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
    return Screening(dict(config.DEFAULTS), None, folder, detector=det, weapons=wdet)


def detect(img, det, wdet):
    """What the console's loop hands the TierEngine for one frame (Screening._analyse)."""
    return det.detect(img) + ([d for d in wdet.detect(img) if d.cls in WEAPONS] if wdet else [])


def people_of(dets, rules):
    """[(box, tier, items)] after LOOKS looks at the same still."""
    eng = TierEngine(rules)
    people = []
    for k in range(LOOKS):
        people, _, _ = eng.step(list(dets), k * STEP_S)
    return [(p.box, p.tier, eng.present(p, (LOOKS - 1) * STEP_S)) for p in people]


def pair(a, b, thr=0.5):
    """Greedy one-to-one pairs of boxes, best overlap first, IoU >= thr."""
    cand = sorted(((iou(x, y), i, j) for i, x in enumerate(a) for j, y in enumerate(b)), reverse=True)
    used_a, used_b, out = set(), set(), []
    for ov, i, j in cand:
        if ov < thr:
            break
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            out.append((i, j))
    return out


def count_class(stats, cls, labels, dets, score):
    L = [d.box for d in labels if d.cls == cls]
    P = [d.box for d in dets if d.cls == cls and d.score >= score]
    stats[cls].update(labels=len(L), said=len(P), matched=len(pair(L, P)))


def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def top(people):
    return max((p[1] for p in people), key=RANK.get, default="green")


def class_table(stats, rules):
    return {c: {"score": rules["scores"].get(c), "labels": s["labels"], "said": s["said"],
                "found_pct": pct(s["matched"], s["labels"]), "right_pct": pct(s["matched"], s["said"])}
            for c, s in stats.items()}


def test_pictures(ds, limit):
    pics = sorted(q for q in (Path(ds) / "images" / "test").iterdir() if q.suffix.lower() in EXT)
    return pics[:limit] if limit else pics


# ------------------------------------------------------------------------------------------------------------ parts
def attire(ds, det, wdet, rules, limit):
    ds = Path(ds)
    names = names_of(ds / "data.yaml")
    pics = test_pictures(ds, limit)
    per_class, people_cm, picture_cm, by_source = defaultdict(Counter), Counter(), Counter(), defaultdict(Counter)
    wrong, red = [], []
    t0 = time.time()
    for n, q in enumerate(pics, 1):
        img, labels = load(q, ds / "labels" / "test", names)
        if img is None:
            continue
        dets = detect(img, det, wdet)
        for c in names.values():
            count_class(per_class, c, labels, dets, rules["scores"][c])
        lp, cp = people_of(labels, rules), people_of(dets, rules)
        pairs = pair([p[0] for p in lp], [p[0] for p in cp])
        for i, j in pairs:
            people_cm[(lp[i][1], cp[j][1])] += 1
        for i in sorted(set(range(len(lp))) - {i for i, _ in pairs}):
            people_cm[(lp[i][1], "missed")] += 1
        for j in sorted(set(range(len(cp))) - {j for _, j in pairs}):
            people_cm[("none", cp[j][1])] += 1
        tl, tc = top(lp), top(cp)
        picture_cm[(tl, tc)] += 1
        src = q.stem.rsplit("_", 1)[0]
        by_source[src].update(pictures=1, right=int(tl == tc))
        if tl != tc:
            wrong.append({"file": str(q), "labels": tl, "console": tc,
                          "label_items": sorted({i for p in lp for i in p[2]}),
                          "console_items": sorted({i for p in cp for i in p[2]})})
        if tc == "red":
            red.append(str(q))
        if n % 250 == 0:
            print(f"  attire {n}/{len(pics)} ({time.time() - t0:.0f} s)", flush=True)
    rows = ["green", "yellow", "orange", "red", "none"]
    return {
        "pictures": len(pics),
        "per_class": class_table(per_class, rules),
        "people": {a: {b: people_cm[(a, b)] for b in list(TIERS) + ["missed"] if people_cm[(a, b)]} for a in rows},
        "pictures_top_tier": {a: {b: picture_cm[(a, b)] for b in TIERS if picture_cm[(a, b)]} for a in TIERS},
        "pictures_right_pct": pct(sum(v for (a, b), v in picture_cm.items() if a == b), sum(picture_cm.values())),
        "by_source": {s: {"pictures": c["pictures"], "right_pct": pct(c["right"], c["pictures"])} for s, c in sorted(by_source.items())},
        "wrong": wrong,
        "red_pictures": red,
        "seconds": round(time.time() - t0),
    }


def weapons(ds, det, wdet, rules, limit):
    ds = Path(ds)
    names = names_of(ds / "data.yaml")
    with (ds / "sources.csv").open(newline="", encoding="utf-8") as f:
        source = {r["file"]: r["source"] for r in csv.DictReader(f) if r["split"] == "test"}
    pics = test_pictures(ds, limit)
    stats = {s: defaultdict(Counter) for s in "AB"}
    rang = {s: defaultdict(Counter) for s in "AB"}
    by_source = defaultdict(Counter)                # pictures with no gun or knife: how many ring red, per source
    missed, false_red = [], []
    t0 = time.time()
    for n, q in enumerate(pics, 1):
        s = "B" if source.get(q.name) == "haris" else "A"
        img, labels = load(q, ds / "labels" / "test", names)
        if img is None:
            continue
        dets = detect(img, det, wdet)
        for c in WEAPONS:
            count_class(stats[s], c, labels, dets, rules["scores"][c])
        cp = people_of(dets, rules)
        is_red = any(p[1] == "red" for p in cp)
        said = sorted({i for p in cp if p[1] == "red" for i in p[2] if i in WEAPONS})
        held = sorted({d.cls for d in labels if d.cls in WEAPONS})
        kind = "weapon" if held else ("phone" if any(d.cls == "phone" for d in labels) else "other")
        rang[s][kind].update(pictures=1, red=int(is_red))
        for i in said:
            rang[s][kind]["said_" + i] += 1
        if not held:
            by_source[source.get(q.name, "?")].update(pictures=1, red=int(is_red))
        best = {c: round(max((d.score for d in dets if d.cls == c), default=0.0), 3) for c in WEAPONS}
        if held and not is_red:
            missed.append({"file": str(q), "set": s, "labels": held, "best_scores": best})
        if not held and is_red:
            false_red.append({"file": str(q), "set": s, "kind": kind, "said": said, "best_scores": best})
        if n % 250 == 0:
            print(f"  weapons {n}/{len(pics)} ({time.time() - t0:.0f} s)", flush=True)
    out = {"pictures": len(pics), "scores": {c: rules["scores"][c] for c in WEAPONS}, "sets": {}}
    for s in "AB":
        out["sets"][s] = {
            "per_class": class_table(stats[s], rules),
            "pictures": {k: {"pictures": c["pictures"], "red": c["red"], "red_pct": pct(c["red"], c["pictures"]),
                             **{x: c[x] for x in c if x.startswith("said_")}} for k, c in rang[s].items()},
        }
    out["no_weapon_by_source"] = {k: {"pictures": c["pictures"], "red": c["red"], "red_pct": pct(c["red"], c["pictures"])}
                                  for k, c in sorted(by_source.items())}
    out["missed"], out["false_red"], out["seconds"] = missed, false_red, round(time.time() - t0)
    return out


def speed(pics, det, wdet, rules, n, base):
    """Each picture held for LOOKS frames (a person standing in front of the camera), timed per frame."""
    svc = console(base, det, wdet, rules)
    frames = [img for img in (load(q)[0] for q in pics[:n]) if img is not None]
    parts = defaultdict(list)
    now, warm = 1000.0, 3
    for img in frames:
        for _ in range(LOOKS):
            a = time.perf_counter()
            d1 = det.detect(img)
            b = time.perf_counter()
            d2 = [d for d in wdet.detect(img) if d.cls in WEAPONS] if wdet else []
            c = time.perf_counter()
            svc.analyse_frame(img, d1 + d2, now, (c - a) * 1000)
            e = time.perf_counter()
            now += 1 / 6
            if warm:
                warm -= 1
                continue
            for k, v in (("screening.onnx", b - a), ("weapons.onnx", c - b), ("tiers + drawing + JPEG", e - c),
                         ("whole frame", e - a)):
                parts[k].append(v * 1000)
        now += 2.0                                  # the next picture's people are new people
    out = {}
    for k, t in parts.items():
        t.sort()
        out[k] = {"mean_ms": round(statistics.mean(t), 1), "median_ms": round(statistics.median(t), 1),
                  "p90_ms": round(t[int(len(t) * 0.9) - 1], 1)}
    whole = out["whole frame"]["mean_ms"]
    out["frames"] = len(parts["whole frame"])
    out["fps_possible"] = round(1000 / whole, 1)
    out["console_fps"] = float(config.DEFAULTS.get("screening_fps", 6))
    return out


# ----------------------------------------------------------------------------------------------------------- sheets
def sheet(cases, det, wdet, rules, base, path, cols=5):
    """cases: [(picture, caption)] -> the console's own view of each (after LOOKS looks), the caption under it."""
    from PIL import Image, ImageDraw
    if not cases:
        return None
    cw, ch, cap = 420, 300, 46
    font, thai = tag_font(17)
    tiles = []
    for pic, caption in cases:
        img, _ = load(pic)
        if img is None:
            continue
        svc = console(base, det, wdet, rules)
        dets = detect(img, det, wdet)
        for i in range(LOOKS):
            svc.analyse_frame(img, dets, i * STEP_S)
        _, jpg = svc.view_jpeg()
        im = Image.open(io.BytesIO(jpg)).convert("RGB")
        im.thumbnail((cw, ch))
        tiles.append((im, caption if thai else caption.encode("ascii", "replace").decode()))
    rows = (len(tiles) + cols - 1) // cols
    out = Image.new("RGB", (cols * cw, rows * (ch + cap)), (24, 24, 27))
    d = ImageDraw.Draw(out)
    for i, (im, caption) in enumerate(tiles):
        x, y = (i % cols) * cw, (i // cols) * (ch + cap)
        out.paste(im, (x + (cw - im.width) // 2, y + (ch - im.height) // 2))
        for n, line in enumerate(caption.split("\n")[:2]):
            d.text((x + 8, y + ch + 2 + n * 21), line, fill=(226, 232, 240), font=font)
    out.save(path, quality=88)
    return str(path)


def th(tier):
    return TIER_TH.get(tier, tier)


def attire_cases(res, n):
    """The worst misses first (labels high, console low), then the worst over-calls."""
    gap = lambda w: RANK[w["labels"]] - RANK[w["console"]]  # noqa: E731
    low = sorted((w for w in res["wrong"] if gap(w) > 0), key=lambda w: -gap(w))[:n]
    high = sorted((w for w in res["wrong"] if gap(w) < 0), key=gap)[:n]
    fmt = lambda w: (w["file"], f"ป้ายบอก {th(w['labels'])} ({', '.join(w['label_items']) or '-'})\n"  # noqa: E731
                                f"console {th(w['console'])} ({', '.join(w['console_items']) or '-'}) · {Path(w['file']).stem}")
    return [fmt(w) for w in low], [fmt(w) for w in high]


def weapon_cases(res, n):
    miss = [(m["file"], f"มี {', '.join(m['labels'])} แต่ไม่แดง · ชุด {m['set']}\n"
                        f"คะแนนสูงสุด gun {m['best_scores']['gun']} knife {m['best_scores']['knife']}") for m in res["missed"]]
    false = [(f["file"], f"ไม่มีอาวุธ แต่แดง ({', '.join(f['said'])}) · ชุด {f['set']}\n"
                         f"{f['kind']} · gun {f['best_scores']['gun']} knife {f['best_scores']['knife']}") for f in res["false_red"]]
    step = lambda xs: xs[:: max(1, len(xs) // n)][:n]  # noqa: E731  (spread over the set, not just the first files)
    return step(miss), step(false)


# ------------------------------------------------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--attire", help="the screening dataset folder (data.yaml, images/test, labels/test)")
    p.add_argument("--weapons", help="the weapon dataset folder (data.yaml, images/test, labels/test, sources.csv)")
    p.add_argument("--out", required=True)
    p.add_argument("--part", choices=("all", "attire", "weapons", "speed"), default="all")
    p.add_argument("--limit", type=int, default=0, help="only the first N test pictures of a set (a quick try)")
    p.add_argument("--speed-n", type=int, default=100)
    p.add_argument("--sheet-n", type=int, default=10, help="wrong pictures drawn per kind")
    p.add_argument("--weapons-model", help="another weapon model to score in the console's place (an ONNX export, "
                                           "e.g. a new one before it is installed); default: the console's own")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    models = ROOT / "data" / "models" / "screening"
    det = OnnxDetector(models / "screening.onnx", threads=4)
    wpath = Path(args.weapons_model) if args.weapons_model else models / "weapons.onnx"
    wdet = OnnxDetector(wpath, threads=4) if wpath.is_file() else None
    saved = ROOT / "data" / "screening" / "rules.json"
    rules = check_rules(json.loads(saved.read_text(encoding="utf-8"))) if saved.is_file() else default_rules()
    print("models:", det.name, "|", f"{wdet.name} from {wpath}" if wdet else "no weapon model",
          "| rules:", "data/screening/rules.json" if saved.is_file() else "the defaults", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        if args.part in ("all", "attire"):
            res = attire(args.attire, det, wdet, rules, args.limit)
            low, high = attire_cases(res, args.sheet_n)
            res["sheets"] = {"tier_too_low": sheet(low, det, wdet, rules, base, out / "attire_tier_too_low.jpg"),
                             "tier_too_high": sheet(high, det, wdet, rules, base, out / "attire_tier_too_high.jpg")}
            (out / "eval_attire.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({k: v for k, v in res.items() if k not in ("wrong", "red_pictures")}, indent=2,
                             ensure_ascii=False), flush=True)
            print("red pictures in the attire set:", len(res["red_pictures"]), flush=True)
        if args.part in ("all", "weapons"):
            res = weapons(args.weapons, det, wdet, rules, args.limit)
            miss, false = weapon_cases(res, args.sheet_n)
            res["sheets"] = {"missed": sheet(miss, det, wdet, rules, base, out / "weapons_missed.jpg"),
                             "false_red": sheet(false, det, wdet, rules, base, out / "weapons_false_red.jpg")}
            (out / "eval_weapons.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({k: v for k, v in res.items() if k not in ("missed", "false_red")}, indent=2,
                             ensure_ascii=False), flush=True)
            print("missed:", len(res["missed"]), "| false red:", len(res["false_red"]), flush=True)
        if args.part in ("all", "speed"):
            pics = test_pictures(args.attire, 0)
            pics = pics[:: max(1, len(pics) // args.speed_n)][: args.speed_n]
            res = speed(pics, det, wdet, rules, args.speed_n, base)
            (out / "eval_speed.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
            print(json.dumps(res, indent=2), flush=True)


if __name__ == "__main__":
    main()
