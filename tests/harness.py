"""Shared by the test files: check(name, ok, detail) prints PASS / FAIL; done() prints the total and sets the exit code.
Run one file (python tests/test_mapper.py) or all of them (python tests/run_all.py). No robot is needed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def done():
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    sys.exit(0 if RESULTS and all(RESULTS) else 1)
