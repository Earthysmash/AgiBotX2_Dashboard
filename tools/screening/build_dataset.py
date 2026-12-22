"""labeled/*.jsonl -> an Ultralytics YOLO dataset (images/<split>, labels/<split>, data.yaml).

    python -I build_dataset.py --work <work> --out <dataset folder>

Splits follow each source's own split where it has one (Open Images train/validation/test, the helmet and Roboflow
sets' train/val/test) so near-copies made by a source's augmentation never land in two splits; the others (the Kaggle
face-mask set, the ski-mask pictures) are split at random with a fixed seed. Pictures are hard-linked, not copied.
"""
import argparse
import os
import random
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CLASSES, read_manifest  # noqa: E402

SUBSET = {"train": "train", "validation": "val", "valid": "val", "val": "val", "test": "test"}


def split_of(row, rng):
    if row.get("subset") in SUBSET:
        return SUBSET[row["subset"]]
    x = rng.random()
    return "train" if x < 0.82 else "val" if x < 0.93 else "test"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=11)
    p.add_argument("--classes", default=",".join(CLASSES),
                   help="class names in model order (the weapon model: gun,knife,phone)")
    args = p.parse_args()
    classes = [c.strip() for c in args.classes.split(",") if c.strip()]
    cid = {c: i for i, c in enumerate(classes)}
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    rng = random.Random(args.seed)
    stats = Counter()
    out.mkdir(parents=True, exist_ok=True)
    index = (out / "sources.csv").open("w", encoding="utf-8", newline="")     # dataset file -> original picture
    index.write("split,file,source,original\n")
    for manifest in sorted((Path(args.work) / "labeled").glob("*.jsonl")):
        source = manifest.stem
        for n, row in enumerate(read_manifest(manifest)):
            split = split_of(row, rng)
            src = Path(row["image"])
            stem = f"{source}_{n:05d}"
            img = out / "images" / split / (stem + src.suffix.lower())
            lab = out / "labels" / split / (stem + ".txt")
            img.parent.mkdir(parents=True, exist_ok=True)
            lab.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, img)
            except OSError:
                shutil.copy2(src, img)
            w, h = row["w"], row["h"]
            lines = []
            for c, x1, y1, x2, y2, *_ in row["boxes"]:
                x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
                if x2 - x1 < 2 or y2 - y1 < 2:
                    continue
                if c not in cid:
                    continue
                lines.append(f"{cid[c]} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
                stats[(split, c)] += 1
            lab.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            stats[(split, "_images")] += 1
            index.write(f"{split},{img.name},{source},\"{src}\"\n")
    index.close()
    names = "\n".join(f"  {i}: {c}" for i, c in enumerate(classes))
    (out / "data.yaml").write_text(f"path: {out.resolve().as_posix()}\ntrain: images/train\nval: images/val\n"
                                   f"test: images/test\nnames:\n{names}\n", encoding="utf-8")
    for split in ("train", "val", "test"):
        print(split, stats[(split, "_images")], "pictures;", {c: stats[(split, c)] for c in classes})


if __name__ == "__main__":
    main()
