"""Draw boxes on a sample of pictures, several to a sheet, to check the labels by eye.

    python -I contact_sheet.py --manifest <labeled/x.jsonl> --out <sheet.jpg> [--only balaclava] [--n 24] [--seed 1]
"""
import argparse
import json
import random
from pathlib import Path

COLOURS = {"person": (90, 90, 90), "sunglasses": (255, 60, 60), "glasses": (60, 160, 255), "hat": (255, 170, 0),
           "helmet": (180, 0, 255), "face_mask": (0, 200, 120), "balaclava": (255, 0, 140),
           "gun": (255, 40, 40), "knife": (255, 140, 0), "phone": (0, 190, 255)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--only", help="only pictures with this class")
    p.add_argument("--n", type=int, default=24)
    p.add_argument("--cols", type=int, default=6)
    p.add_argument("--cell", type=int, default=320)
    p.add_argument("--seed", type=int, default=1)
    args = p.parse_args()
    from PIL import Image, ImageDraw
    rows = [json.loads(line) for line in Path(args.manifest).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        rows = [r for r in rows if any(b[0] == args.only for b in r["boxes"])]
    random.Random(args.seed).shuffle(rows)
    rows = rows[: args.n]
    cols = args.cols
    sheet = Image.new("RGB", (cols * args.cell, ((len(rows) + cols - 1) // cols) * args.cell), (20, 20, 20))
    for i, r in enumerate(rows):
        im = Image.open(r["image"]).convert("RGB")
        d = ImageDraw.Draw(im)
        lw = max(2, round(max(im.size) / 300))
        for c, x1, y1, x2, y2, *s in r["boxes"]:
            if c == "person" and args.only and args.only != "person":
                continue
            col = COLOURS[c]
            d.rectangle([x1, y1, x2, y2], outline=col, width=lw)
            tag = c if not s or s[0] >= 2 else f"{c} {s[0]:.2f}"
            d.text((x1 + 3, max(0, y1 - 12)), tag, fill=col)
        im.thumbnail((args.cell, args.cell))
        sheet.paste(im, ((i % cols) * args.cell, (i // cols) * args.cell))
    sheet.save(args.out, quality=88)
    print(args.out, len(rows), "pictures")


if __name__ == "__main__":
    main()
