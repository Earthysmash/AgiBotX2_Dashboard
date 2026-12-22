"""Changes to a built dataset that build_dataset.py does not make (weapons_v2b). The test split is never touched.

    python -I adjust_dataset.py --dataset dataset_weapons_v2b --val-to-train "ds_5__monedero*" --clear-moved
                                --repeat knife=2

--val-to-train PATTERN  val pictures whose original file name matches (fnmatch, any case) move to train. The Haris set
                        keeps every wallet picture ("monedero", its ds_5 part) in val or test and none in train, so no
                        model had learned that a wallet in a hand is not a weapon; the test ones stay to measure.
--clear-moved           the moved pictures lose their boxes (the teacher had boxed some of those wallets as "phone").
--clear-source NAME     every picture of that source loses its boxes (the teacher boxed a flute and a pencil case
                        as "knife" and a lighter and a harmonica as "phone" in oi_lookalike3, all wrong).
--repeat CLASS=N        every train picture with a box of CLASS is there N times (hard links), so the class weighs
                        more - weapons_v2 had lost two borderline field knives.
sources.csv is updated to match. Run it right after build_dataset.py, before training (Ultralytics caches labels).
"""
import argparse
import csv
import fnmatch
import os
import shutil
from collections import Counter
from pathlib import Path


def class_ids(data_yaml):
    names, inside = {}, False
    for line in Path(data_yaml).read_text(encoding="utf-8").splitlines():
        if line.strip() == "names:":
            inside = True
        elif inside and line.startswith((" ", "\t")):
            k, _, v = line.strip().partition(":")
            names[v.strip()] = k.strip()
        elif inside:
            break
    return names


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", required=True)
    p.add_argument("--val-to-train", action="append", default=[])
    p.add_argument("--clear-moved", action="store_true")
    p.add_argument("--clear-source", action="append", default=[])
    p.add_argument("--repeat", action="append", default=[], help="CLASS=N")
    args = p.parse_args()
    ds = Path(args.dataset)
    cid = class_ids(ds / "data.yaml")
    with (ds / "sources.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    cleared = Counter()
    for r in rows:
        if r["source"] in args.clear_source:
            lab = ds / "labels" / r["split"] / f"{Path(r['file']).stem}.txt"
            cleared[r["source"]] += bool(lab.read_text(encoding="utf-8").strip())
            lab.write_text("", encoding="utf-8")
    moved = Counter()
    for r in rows:
        name = Path(r["original"]).name.lower()
        if r["split"] != "val" or not any(fnmatch.fnmatch(name, pat.lower()) for pat in args.val_to_train):
            continue
        stem, ext = Path(r["file"]).stem, Path(r["file"]).suffix
        os.replace(ds / "images" / "val" / r["file"], ds / "images" / "train" / r["file"])
        os.replace(ds / "labels" / "val" / f"{stem}.txt", ds / "labels" / "train" / f"{stem}.txt")
        if args.clear_moved:
            (ds / "labels" / "train" / f"{stem}.txt").write_text("", encoding="utf-8")
        r["split"] = "train"
        moved[r["source"]] += 1
    extra, repeated = [], Counter()
    for spec in args.repeat:
        cls, _, n = spec.partition("=")
        c, n = cid[cls], int(n)
        for r in [r for r in rows if r["split"] == "train"]:
            stem, ext = Path(r["file"]).stem, Path(r["file"]).suffix
            lab = ds / "labels" / "train" / f"{stem}.txt"
            if not any(ln.split()[0] == c for ln in lab.read_text(encoding="utf-8").splitlines() if ln.split()):
                continue
            for k in range(2, n + 1):
                new = f"{stem}_r{k}"
                try:
                    os.link(ds / "images" / "train" / r["file"], ds / "images" / "train" / (new + ext))
                except OSError:
                    shutil.copy2(ds / "images" / "train" / r["file"], ds / "images" / "train" / (new + ext))
                shutil.copy2(lab, ds / "labels" / "train" / f"{new}.txt")
                extra.append({**r, "file": new + ext})
                repeated[cls] += 1
    rows += extra
    with (ds / "sources.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["split", "file", "source", "original"])
        w.writeheader()
        w.writerows(rows)
    print("boxes cleared (pictures):", dict(cleared), "| moved val -> train:", dict(moved), "| extra copies:", dict(repeated))
    for split in ("train", "val", "test"):
        print(split, sum(1 for _ in (ds / "images" / split).iterdir()), "pictures")


if __name__ == "__main__":
    main()
