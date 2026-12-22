"""Watch a training run epoch by epoch in a terminal (refreshes itself; Ctrl+C to stop - training goes on).

    python watch_training.py <run folder, e.g. C:\\X2\\screening_train\\runs\\screening_v1> [--log train_v1.log] [--every 5]

Shows every finished epoch from results.csv (losses, precision, recall, mAP50, mAP50-95, ★ = best so far), the time
left, and the live progress line of the epoch running now (from the training log).
"""
import argparse
import csv
import re
import sys
import time
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
CLEAR = "\x1b[2J\x1b[H"


def seconds_per_epoch(rs):
    """From results.csv 'time': seconds since the training session started, so it starts again on a resumed run.
    A session's first epoch also loads the picture cache, so only later epochs count (median of the last five)."""
    times = [float(r["time"]) for r in rs]
    steps = [t - p for i, (p, t) in enumerate(zip([0.0] + times, times)) if i > 0 and t > p]
    recent = sorted(steps[-5:]) or times[-1:]
    return recent[len(recent) // 2] if recent else 0.0


def epochs_total(run):
    try:
        for line in (run / "args.yaml").read_text(encoding="utf-8").splitlines():
            if line.startswith("epochs:"):
                return int(line.split(":", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def rows(run):
    try:
        with (run / "results.csv").open(newline="", encoding="utf-8") as f:
            return [{k.strip(): v.strip() for k, v in r.items()} for r in csv.DictReader(f)]
    except OSError:
        return []


def live_line(log):
    """The newest progress line of the training log (the bars are redrawn with \\r, so cut at the last one)."""
    if not log or not log.is_file():
        return ""
    with log.open("rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 6000))
        tail = f.read().decode("utf-8", "replace")
    parts = [ANSI.sub("", p).strip() for p in re.split(r"[\r\n]", tail)]
    parts = [p for p in parts if p]
    return parts[-1] if parts else ""


def bar(v, width=20):
    n = max(0, min(width, round(v * width)))
    return "#" * n + "." * (width - n)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("--log", help="training log (default: the newest *.log next to the runs folder)")
    p.add_argument("--every", type=float, default=5.0)
    p.add_argument("--last", type=int, default=25, help="how many epochs to list")
    args = p.parse_args()
    run = Path(args.run)
    log = Path(args.log) if args.log else max(run.parent.parent.glob("*.log"), key=lambda q: q.stat().st_mtime, default=None)
    total = None
    try:
        while True:
            total = total or epochs_total(run)               # args.yaml appears once the run has started
            rs = rows(run)
            out = [f"Training: {run}   (Ctrl+C closes this view - training keeps running)", ""]
            if rs:
                best, best_at = -1.0, None
                for r in rs:
                    m = float(r["metrics/mAP50-95(B)"])
                    if m > best:
                        best, best_at = m, r["epoch"]
                done = int(rs[-1]["epoch"])
                per = seconds_per_epoch(rs)
                left = (total - done) * per if total else 0
                out.append(f"Epoch {done}/{total or '?'} done · {per:.0f} s per epoch · about {left / 60:.0f} min left · "
                           f"best mAP50-95 {best:.3f} at epoch {best_at}")
                out.append("")
                out.append(f"{'epoch':>5} {'box':>6} {'cls':>6} {'P':>6} {'R':>6} {'mAP50':>6} {'mAP50-95':>8}  mAP50")
                for r in rs[-args.last:]:
                    m50, m = float(r["metrics/mAP50(B)"]), float(r["metrics/mAP50-95(B)"])
                    star = " *" if r["epoch"] == best_at else ""
                    out.append(f"{r['epoch']:>5} {float(r['train/box_loss']):6.3f} {float(r['train/cls_loss']):6.3f} "
                               f"{float(r['metrics/precision(B)']):6.3f} {float(r['metrics/recall(B)']):6.3f} "
                               f"{m50:6.3f} {m:8.3f}  {bar(m50)}{star}")
            else:
                out.append("No finished epoch yet.")
            line = live_line(log)
            if line:
                out += ["", "Now: " + line[:160]]
            if total and rs and int(rs[-1]["epoch"]) >= total:
                out += ["", "Training finished."]
            sys.stdout.write(CLEAR + "\n".join(out) + "\n")
            sys.stdout.flush()
            time.sleep(args.every)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
