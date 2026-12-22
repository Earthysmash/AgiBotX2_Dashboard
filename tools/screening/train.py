"""Train the screening model, score it on the test split, export it for the console.

    python -I train.py train  --data <dataset>/data.yaml --base <yolo26s.pt> --project <runs> --name screening_v1
    python -I train.py test   --weights <runs>/screening_v1/weights/best.pt --data <dataset>/data.yaml
    python -I train.py export --weights <runs>/screening_v1/weights/best.pt --to <console>/data/models/screening

The console runs the exported ONNX with onnxruntime on the CPU (no PyTorch needed there): YOLO26 exports end to end,
so the file already gives at most 300 final boxes (x1, y1, x2, y2, score, class) - no NMS to write in the console.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path


def train(args):
    from ultralytics import YOLO
    model = YOLO(args.base)
    model.train(data=args.data, epochs=args.epochs, imgsz=args.imgsz, batch=args.batch, device=args.device,
                workers=args.workers, project=args.project, name=args.name, exist_ok=False, seed=42,
                cache=args.cache, cos_lr=True, close_mosaic=10, patience=0, plots=True)
    print("TRAINED", model.trainer.save_dir)


def test(args):
    from ultralytics import YOLO
    model = YOLO(args.weights)
    m = model.val(data=args.data, split="test", imgsz=args.imgsz, batch=16, device=args.device, plots=False,
                  verbose=False)
    names = model.names
    per = {}
    for i, c in enumerate(m.box.ap_class_index):
        p, r, ap50, ap = m.box.class_result(i)
        per[names[int(c)]] = {"precision": round(p, 3), "recall": round(r, 3), "mAP50": round(ap50, 3),
                              "mAP50-95": round(ap, 3), "instances": int(m.nt_per_class[int(c)])}
    out = {"all": {"precision": round(m.box.mp, 3), "recall": round(m.box.mr, 3), "mAP50": round(m.box.map50, 3),
                   "mAP50-95": round(m.box.map, 3)}, "per_class": per}
    Path(args.weights).with_name("test_metrics.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


def export(args):
    from ultralytics import YOLO
    model = YOLO(args.weights)
    # nms=False: YOLO26's NMS-free one-to-one head (output 1 x 300 x 6). The default (None) would export the raw
    # 1 x (4 + classes) x 8400 head that needs NMS written in the console (checked with ultralytics 8.4.208).
    onnx = Path(model.export(format="onnx", imgsz=args.imgsz, simplify=True, dynamic=False, opset=17, nms=False,
                             device="cpu"))
    dest = Path(args.to)
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / args.name
    shutil.copy2(onnx, target)
    metrics = Path(args.weights).with_name("test_metrics.json")
    if metrics.is_file():
        shutil.copy2(metrics, dest / f"{target.stem}_test_metrics.json")
    import onnxruntime as ort
    s = ort.InferenceSession(str(target), providers=["CPUExecutionProvider"])
    meta = s.get_modelmeta().custom_metadata_map
    print("EXPORTED", target, [(i.name, i.shape) for i in s.get_inputs()], [(o.name, o.shape) for o in s.get_outputs()])
    print("names:", meta.get("names"), "| end2end:", meta.get("end2end"), "| imgsz:", meta.get("imgsz"))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("train")
    s.add_argument("--data", required=True)
    s.add_argument("--base", required=True)
    s.add_argument("--project", required=True)
    s.add_argument("--name", default="screening_v1")
    s.add_argument("--epochs", type=int, default=80)
    s.add_argument("--batch", type=int, default=32)
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--cache", default="ram")
    for s in (s, sub.add_parser("test"), sub.add_parser("export")):
        s.add_argument("--imgsz", type=int, default=640)
        s.add_argument("--device", default="0")
    for name in ("test", "export"):
        s = sub.choices[name]
        s.add_argument("--weights", required=True)
        if name == "test":
            s.add_argument("--data", required=True)
        else:
            s.add_argument("--to", required=True)
            s.add_argument("--name", default="screening.onnx", help="file name in --to (the weapon model: weapons.onnx)")
    args = p.parse_args()
    {"train": train, "test": test, "export": export}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
