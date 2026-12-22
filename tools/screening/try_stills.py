"""Try the console's screening on still pictures - exactly the code the Screening page runs, no camera needed.

    .venv\\Scripts\\python.exe tools\\screening\\try_stills.py <folder or list.txt> --out sheet.jpg [--no-weapons]

Each picture is shrunk like the D1 preview (at most 960 px wide), looked at three times (a thing counts after 3 of 5
looks) and drawn with the console's own tier boxes. Uses data\\models\\screening\\screening.onnx and, when present,
weapons.onnx (red for guns and knives). Prints each picture's people: tier and what they wear or hold.
"""
import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("pictures")
    p.add_argument("--out", required=True)
    p.add_argument("--no-weapons", action="store_true")
    p.add_argument("--cols", type=int, default=5)
    args = p.parse_args()
    import cv2
    from PIL import Image
    from x2console import config
    from x2console.screening import OnnxDetector, Screening
    models = ROOT / "data" / "models" / "screening"
    det = OnnxDetector(models / "screening.onnx", threads=4)
    weapons = None if args.no_weapons or not (models / "weapons.onnx").is_file() else OnnxDetector(models / "weapons.onnx", threads=4)
    src = Path(args.pictures)
    paths = sorted(q for q in src.iterdir() if q.suffix.lower() in EXT) if src.is_dir() else \
        [Path(line.strip()) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    tiles = []
    for path in paths:
        img = cv2.imread(str(path))
        if img is None:
            continue
        if img.shape[1] > 960:
            img = cv2.resize(img, (960, round(img.shape[0] * 960 / img.shape[1])), interpolation=cv2.INTER_AREA)
        svc = Screening(dict(config.DEFAULTS), None, Path(tempfile.mkdtemp()), detector=det, weapons=weapons)
        t0 = time.time()
        for k in range(3):
            dets = det.detect(img) + ([d for d in weapons.detect(img) if d.cls in ("gun", "knife")] if weapons else [])
            svc.analyse_frame(img, dets, t0 + k * 0.2)
        people = [(q["tier"], q["items"]) for q in svc.snapshot()["people"]]
        print(path.name[:40], people)
        _, jpg = svc.view_jpeg()
        out = Path(tempfile.mkdtemp()) / "v.jpg"
        out.write_bytes(jpg)
        im = Image.open(out)
        im.thumbnail((420, 300))
        tiles.append(im)
    cols, cw, ch = args.cols, 420, 300
    sheet = Image.new("RGB", (cols * cw, max(1, (len(tiles) + cols - 1) // cols) * ch), (24, 24, 27))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * cw + (cw - t.width) // 2, (i // cols) * ch + (ch - t.height) // 2))
    sheet.save(args.out, quality=88)
    print("sheet:", args.out, "| weapon model:", "on" if weapons else "off")


if __name__ == "__main__":
    main()
