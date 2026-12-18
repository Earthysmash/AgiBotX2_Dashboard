"""Run every test file (no robot needed); exit code 0 only if all pass.  python tests/run_all.py"""
import os
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
failed, total = [], [0, 0]
env = dict(os.environ, PYTHONIOENCODING="utf-8")
for f in sorted(here.glob("test_*.py")):
    r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, encoding="utf-8", env=env)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    last = lines[-1] if lines else "(no output)"
    print(f"{f.name:28s} {'ok    ' if r.returncode == 0 else 'FAILED'} {last}")
    if "/" in last and last.endswith("passed"):
        a, b = last.split()[0].split("/")
        total[0] += int(a)
        total[1] += int(b)
    if r.returncode:
        failed.append(f.name)
        print("\n".join(l for l in lines if l.startswith("FAIL")) or r.stdout[-2000:])
        print(r.stderr[-2000:])
print(f"\n{total[0]}/{total[1]} checks passed" + (f" - failed: {', '.join(failed)}" if failed else ""))
sys.exit(1 if failed else 0)
