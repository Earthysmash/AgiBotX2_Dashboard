"""Benchmark the D1's weapon model against the new one: the standard detection scores and the speed.

    python -I benchmark_weapons.py --old <d1/models/best.pt> --new-pt <runs/weapons_v0/weights/best.pt>
                                   --new-onnx <data/models/screening/weapons.onnx> --dataset <dataset_weapons_v0>
                                   --out <report folder> [--speed-n 100]

1. Accuracy - Ultralytics val on the held-out test split, gun and knife only (the D1 model has no phone class, so a
   gun/knife-only copy of the labels is used for both models): precision, recall, mAP50, mAP50-95 per class.
2. Speed - one picture at a time at 640 px, as each model really runs:
   - the D1 model as the D1 server runs it (Ultralytics on the CPU),
   - the new model the same way (Ultralytics on the CPU),
   - the new model as the console runs it (onnxruntime on the CPU, 4 threads, x2console.screening.OnnxDetector),
   - both on the GPU for reference.
   The CPU is shared with whatever else runs on this PC (a training run, the console...): read the times as an
   upper bound, and compare the models with each other rather than with a quiet machine.
"""
import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path


def gun_knife_copy(ds, out, only_source=None):
    """The test split with the phone boxes removed (pictures hard-linked); only_source: just that source's pictures
    (from the dataset's sources.csv), e.g. haris - a set the D1 model's own training data resembles."""
    import csv
    import shutil
    if out.exists():
        shutil.rmtree(out)
    (out / "images" / "test").mkdir(parents=True)
    (out / "labels" / "test").mkdir(parents=True)
    keep = None
    if only_source:
        with (ds / "sources.csv").open(newline="", encoding="utf-8") as f:
            keep = {r["file"] for r in csv.DictReader(f) if r["split"] == "test" and r["source"] == only_source}
    n = 0
    for img in (ds / "images" / "test").iterdir():
        if keep is not None and img.name not in keep:
            continue
        try:
            os.link(img, out / "images" / "test" / img.name)
        except OSError:
            shutil.copy2(img, out / "images" / "test" / img.name)
        lab = ds / "labels" / "test" / (img.stem + ".txt")
        lines = [ln for ln in (lab.read_text().splitlines() if lab.is_file() else []) if ln.split() and ln.split()[0] in ("0", "1")]
        (out / "labels" / "test" / (img.stem + ".txt")).write_text("\n".join(lines) + ("\n" if lines else ""))
        n += 1
    (out / "data.yaml").write_text(f"path: {out.resolve().as_posix()}\ntrain: images/test\nval: images/test\n"
                                   "test: images/test\nnames:\n  0: gun\n  1: knife\n", encoding="utf-8")
    return out / "data.yaml", n


def accuracy(weights, data):
    from ultralytics import YOLO
    model = YOLO(weights)
    m = model.val(data=str(data), split="test", imgsz=640, batch=16, device=0, plots=False, verbose=False)
    per = {}
    for i, c in enumerate(m.box.ap_class_index):
        name = model.names[int(c)]
        if name not in ("gun", "knife"):
            continue
        p, r, ap50, ap = m.box.class_result(i)
        per[name] = {"precision": round(p, 3), "recall": round(r, 3), "mAP50": round(ap50, 3), "mAP50-95": round(ap, 3),
                     "instances": int(m.nt_per_class[int(c)])}
    vals = list(per.values())
    mean = {k: round(sum(v[k] for v in vals) / len(vals), 3) for k in ("precision", "recall", "mAP50", "mAP50-95")}
    return {"per_class": per, "mean_gun_knife": mean,
            "speed_ms_per_image_gpu": {k: round(v, 2) for k, v in m.speed.items()}}


def timed(fn, pictures, warm=5):
    for p in pictures[:warm]:
        fn(p)
    t = []
    for p in pictures:
        a = time.perf_counter()
        fn(p)
        t.append((time.perf_counter() - a) * 1000)
    t.sort()
    return {"mean_ms": round(statistics.mean(t), 1), "median_ms": round(statistics.median(t), 1),
            "p90_ms": round(t[int(len(t) * 0.9) - 1], 1), "fps": round(1000 / statistics.mean(t), 1), "pictures": len(t)}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--old", required=True)
    p.add_argument("--new-pt", required=True)
    p.add_argument("--new-onnx", required=True)
    p.add_argument("--dataset", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--speed-n", type=int, default=100, help="0 = skip the speed part")
    p.add_argument("--only-source", help="score only this source's test pictures (needs the dataset's sources.csv)")
    p.add_argument("--console", default=str(Path(__file__).resolve().parent.parent.parent),
                   help="the console's folder (for x2console.screening.OnnxDetector)")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ds = Path(args.dataset)
    report = {"dataset": str(ds), "machine": {}}
    try:
        import torch
        report["machine"] = {"gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
                             "cpu_threads": os.cpu_count()}
    except Exception:
        pass

    data, n = gun_knife_copy(ds, out / "_gun_knife_test", args.only_source)
    report["test_pictures"] = n
    print(f"[1/2] accuracy on {n} held-out test pictures (gun + knife)", flush=True)
    report["accuracy"] = {"old_d1_best_pt": accuracy(args.old, data), "new": accuracy(args.new_pt, data)}
    print(json.dumps(report["accuracy"], indent=2), flush=True)
    if args.speed_n <= 0:
        (out / "benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("written", out / "benchmark.json")
        return

    print(f"[2/2] speed, {args.speed_n} pictures one at a time", flush=True)
    import cv2
    from ultralytics import YOLO
    pics = sorted((ds / "images" / "test").iterdir())[: args.speed_n]
    frames = []
    for q in pics:
        img = cv2.imread(str(q))
        if img is not None and img.shape[1] > 960:          # the D1 preview / console size
            img = cv2.resize(img, (960, round(img.shape[0] * 960 / img.shape[1])), interpolation=cv2.INTER_AREA)
        if img is not None:
            frames.append(img)
    speed = {}
    for tag, w in (("old_d1_best_pt", args.old), ("new_pt", args.new_pt)):
        m = YOLO(w)
        speed[f"{tag} | ultralytics CPU (how the D1 server runs it)"] = timed(
            lambda f: m.predict(f, imgsz=640, conf=0.25, device="cpu", verbose=False), frames)
        speed[f"{tag} | ultralytics GPU"] = timed(
            lambda f: m.predict(f, imgsz=640, conf=0.25, device=0, half=True, verbose=False), frames)
    sys.path.insert(0, args.console)
    from x2console.screening import OnnxDetector
    det = OnnxDetector(args.new_onnx, threads=4)
    speed["new_onnx | onnxruntime CPU 4 threads (how the console runs it)"] = timed(det.detect, frames)
    report["speed"] = speed
    print(json.dumps(speed, indent=2), flush=True)
    (out / "benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("written", out / "benchmark.json")


if __name__ == "__main__":
    main()
