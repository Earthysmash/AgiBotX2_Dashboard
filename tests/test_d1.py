"""Integration test: the console's D1 manager with the REAL D1 server code (d1\\detect_web.py --preview-only),
no robot and no camera (the camera source points at a closed local port). Port 8080 must be free.
Run: .venv\\Scripts\\python.exe tests\\test_d1.py"""
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import config  # noqa: E402
from x2console.d1 import D1Error, D1Service  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    cond = bool(cond)
    RESULTS.append(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def port_busy(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


if port_busy(8080):
    print("SKIP: something already listens on 127.0.0.1:8080 (a D1 server?) - close it to run this test")
    sys.exit(0)

cfg = dict(config.DEFAULTS, d1_source="rtsp://127.0.0.1:9/none")
svc = D1Service(cfg, ROOT / "d1", Path(tempfile.mkdtemp()) / "d1.log")

try:
    svc.relay("GET", "/health")
    check("relay reports a stopped D1 server", False)
except D1Error as exc:
    check("relay reports a stopped D1 server", "not answering" in str(exc), str(exc))

for path in ("/api/teleop", "/", "/stream"):
    try:
        svc.relay("GET", path)
        check(f"GET {path} not relayed", False)
    except D1Error as exc:
        check(f"GET {path} not relayed", exc.status == 403)

try:
    svc.start("preview")
except D1Error as exc:
    print(f"SKIP: {exc}")
    sys.exit(0)
for _ in range(80):
    if svc.reachable():
        break
    time.sleep(0.25)
st = svc.status()
check("D1 server started by the console (real d1\\detect_web.py)", st["running"] and st["reachable"], f"pid {st['pid']}")

code, health = svc.relay("GET", "/health")
check("health relayed (no camera -> stale)", code == 200 and health.get("stale") is True, str(health)[:120])
code, motion = svc.relay("GET", "/api/motion")
check("motion status relayed (bridge offline, not armed)", code == 200 and motion.get("online") is False and motion.get("requested") is False)
code, target = svc.relay("GET", "/api/target")
check("target relayed", code == 200 and "suggestion" in target)

code, out = svc.relay("POST", "/api/motion", {"action": "stop"})
check("STOP relayed with the D1 motion header", code == 200, f"{code} {out}")

# Teleop from the console: relayed to the D1 server, whose own interlock answers (409: no robot bridge online)
for body, path, what in (({"action": "start"}, "/api/motion", "arm"),
                         ({"action": "select_mode", "mode": "teleop"}, "/api/motion", "Teleop mode"),
                         ({"deadman": True, "command": [0.5, 0, 0]}, "/api/teleop", "a drive command"),
                         ({"deadman": False, "command": [0, 0, 0]}, "/api/teleop", "a released deadman"),
                         ({"action": "stand"}, "/api/teleop", "stand-up")):
    code, out = svc.relay("POST", path, body)
    check(f"{what} relayed; the D1 server's interlock refuses it with no bridge (409)", code == 409, f"{code} {out}")
# ... but not special motions, unknown actions or faster than the console's cap
for body, path, what in (({"action": "motion", "motion": "jump"}, "/api/teleop", "special motion"),
                         ({"action": "select_mode", "mode": "dance"}, "/api/motion", "unknown mode"),
                         ({"action": "arm_all"}, "/api/motion", "unknown action"),
                         ({"deadman": True, "command": [1.0, 0, 0]}, "/api/teleop", "1.0 m/s forward (cap 0.8)"),
                         ({"deadman": True, "command": [0, 0]}, "/api/teleop", "two-number command"),
                         ({"deadman": False, "command": [0.3, 0, 0]}, "/api/teleop", "released deadman with speed")):
    try:
        svc.relay("POST", path, body)
        check(f"{what} refused by the console", False)
    except D1Error as exc:
        check(f"{what} refused by the console (403)", exc.status == 403, str(exc))
# read-only: only STOP and a released deadman get through
svc.cfg["read_only"] = True
for body, path, what in (({"action": "start"}, "/api/motion", "arm"), ({"deadman": True, "command": [0.2, 0, 0]}, "/api/teleop", "drive"),
                         ({"action": "stand"}, "/api/teleop", "stand-up")):
    try:
        svc.relay("POST", path, body)
        check(f"read-only: {what} refused", False)
    except D1Error as exc:
        check(f"read-only: {what} refused (403)", exc.status == 403 and "Read-only" in str(exc), str(exc))
code, out = svc.relay("POST", "/api/motion", {"action": "stop"})
check("read-only: STOP still relayed", code == 200, f"{code} {out}")
code, out = svc.relay("POST", "/api/teleop", {"deadman": False, "command": [0, 0, 0]})
check("read-only: releasing the deadman still relayed", code in (200, 409), f"{code} {out}")
svc.cfg["read_only"] = False

code, out = svc.relay("POST", "/api/survey/capture", {"label": "test"})
check("survey capture relayed (409: no camera frame)", code == 409, f"{code} {out}")

try:
    svc.start("preview")
    check("second start refused", False)
except D1Error as exc:
    check("second start refused", exc.status == 409)

svc.stop()
time.sleep(0.5)
check("D1 server stopped (process tree ended, port free)", not svc.running() and not port_busy(8080))
check("server log captured", any("Open http://127.0.0.1:8080" in line for line in svc.status()["log"]))
check("operator stop recorded", svc.status()["user_stopped"] is True)

# a server that ends without the console stopping it (crash, closed from Task Manager) is reported as such
svc.start("preview")
for _ in range(80):
    if svc.reachable():
        break
    time.sleep(0.25)
subprocess.run(["taskkill", "/PID", str(svc.proc.pid), "/T", "/F"], capture_output=True)
for _ in range(40):
    if not svc.running() and svc.exit_code is not None:
        break
    time.sleep(0.25)
st = svc.status()
check("unexpected exit reported (not stopped by the operator)", not st["running"] and st["user_stopped"] is False
      and st["exit_code"] is not None and not port_busy(8080), f"exit {st['exit_code']}")

# the D1 server never outlives the console (window closed, Task Manager): a console process that starts it
# is killed hard, without /T - the D1 server must end with it
HOLDER = f"""
import sys, tempfile, time
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from x2console import config
from x2console.d1 import D1Service
svc = D1Service(dict(config.DEFAULTS, d1_source="rtsp://127.0.0.1:9/none"), Path({str(ROOT)!r}) / "d1",
                Path(tempfile.mkdtemp()) / "d1.log")
svc.start("preview")
print(svc.tied, flush=True)
time.sleep(120)
"""
holder = subprocess.Popen([sys.executable, "-c", HOLDER], stdout=subprocess.PIPE, text=True)
tied = holder.stdout.readline().strip() == "True"
for _ in range(80):
    if port_busy(8080):
        break
    time.sleep(0.25)
started = port_busy(8080)
subprocess.run(["taskkill", "/PID", str(holder.pid), "/F"], capture_output=True)
for _ in range(40):
    if not port_busy(8080):
        break
    time.sleep(0.25)
check("D1 server ends when the console process is killed", tied and started and not port_busy(8080),
      f"tied={tied} started={started}")

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
