"""Offline test of X2 On-Prem inside the console (x2console/onprem.py) with a fake On-Prem - no robot:
- status of a missing folder, and refusing to start it;
- start: runs run.py --no-browser on the configured port, answers within seconds, "ours";
  a second start uses the running one; stop ends it;
- an On-Prem that dies at start shows its exit code and its last lines;
- the routes (status for anyone on this PC, start only with the console's header);
- the licence line of the readiness list no longer says "see the Dashboard" (the page puts an On-Prem button there).
Run: .venv\\Scripts\\python.exe tests\\test_onprem.py"""
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import uvicorn  # noqa: E402

from x2console import config, rooms  # noqa: E402
from x2console.aimdk import ActivityLog, AimDK  # noqa: E402
from x2console.bridge import BridgeState  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.onprem import OnPrem  # noqa: E402
from x2console.robot import Robot  # noqa: E402

RESULTS = []
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


FAKE = '''import argparse, http.server, json
ap = argparse.ArgumentParser(); ap.add_argument("--no-browser", action="store_true"); ap.add_argument("--port", type=int, default=8785); ap.add_argument("--console")
a = ap.parse_args()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"version": "fake-1", "mode": "idle", "bridge": {"status": "connected"}, "maps": [{"name": "Lab"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *args): pass
print("fake On-Prem on", a.port, flush=True)
http.server.HTTPServer(("127.0.0.1", a.port), H).serve_forever()
'''
DIES = 'import sys\nprint("ModuleNotFoundError: No module named cv2", flush=True)\nsys.exit(1)\n'

tmp = Path(tempfile.mkdtemp())
(tmp / "ok").mkdir()
(tmp / "ok" / "run.py").write_text(FAKE, encoding="utf-8")
(tmp / "dies").mkdir()
(tmp / "dies" / "run.py").write_text(DIES, encoding="utf-8")
(tmp / "empty").mkdir()

# ------------------------------------------------------------------ not there
gone = OnPrem({"onprem_url": f"http://127.0.0.1:{free_port()}", "onprem_dir": str(tmp / "empty")})
st = gone.status()
check("no On-Prem folder: not running, not found", not st["running"] and not st["found"], str(st))
try:
    gone.start()
    msg = None
except RuntimeError as exc:
    msg = str(exc)
check("... and it refuses to start, saying where it looked", msg and "run.py" in msg, msg)

# ------------------------------------------------------------------ start, use, stop
port = free_port()
op = OnPrem({"onprem_url": f"http://127.0.0.1:{port}", "onprem_dir": str(tmp / "ok")})
r = op.start()
end = time.time() + 15
while not op.status()["running"] and time.time() < end:
    time.sleep(0.2)
st = op.status()
check("start: runs run.py on its port and answers within seconds", r.get("started") and st["running"] and st["ours"]
      and st["version"] == "fake-1", f"{r} {st}")
check("... status shows its robot link and maps", st["bridge"] == "connected" and st["maps"] == 1, str(st))
check("a second start uses the running one", op.start().get("already") is True)
op.stop()
end = time.time() + 5
while op.status()["running"] and time.time() < end:
    time.sleep(0.2)
check("stop: it no longer answers", not op.status()["running"] and not op.running())

# ------------------------------------------------------------------ dies at start
bad = OnPrem({"onprem_url": f"http://127.0.0.1:{free_port()}", "onprem_dir": str(tmp / "dies")})
bad.start()
end = time.time() + 10
while bad.running() and time.time() < end:
    time.sleep(0.2)
time.sleep(0.3)
st = bad.status()
check("an On-Prem that dies at start: exit code and its last lines shown", st["exit_code"] == 1 and not st["running"]
      and any("No module named cv2" in line for line in st["log"]), str(st)[:300])

# ------------------------------------------------------------------ routes and the readiness line
cfg = dict(config.DEFAULTS, api_host="127.0.0.1", map_port=9, pnc_port=9, loc_state="127.0.0.1:9",
           mqtt="127.0.0.1:9", bridge_url="", read_only=False, onprem_url=f"http://127.0.0.1:{free_port()}",
           onprem_dir=str(tmp / "empty"))
config.DATA_DIR, config.CONFIG_PATH = tmp, tmp / "config.json"
log = ActivityLog(tmp / "activity.log")
api = AimDK(cfg, log)
robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"))
robot.api_error = ("GetCurrentWorkingMap: HTTP 404 from 10.0.1.41:50000 The resource "
                   "'/rpc/aimdk.protocol.MappingService/GetCurrentWorkingMap' was not found.")
line = robot._api_problem()
check("the licence line: no 'see the Dashboard' (the page adds an On-Prem button)", line == "Robot map service off (robot license)", line)


class NoAsr:
    def info(self):
        return {"installed": False, "model": "", "downloaded": False, "loaded": False, "state": "off", "error": "", "device": ""}


from x2console.server import create_app  # noqa: E402

app = create_app(cfg, api, robot, log, background=False, asr=NoAsr())
sport = free_port()
srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=sport, log_level="error"))
threading.Thread(target=srv.run, daemon=True).start()
for _ in range(100):
    if srv.started:
        break
    time.sleep(0.05)


def call(method, path, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{sport}{path}", method=method, headers=headers or {},
                                 data=b"{}" if method == "POST" else None)
    req.add_header("Content-Type", "application/json")
    try:
        with NO_PROXY.open(req, timeout=8) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, st = call("GET", "/api/onprem")
check("GET /api/onprem answers (not found here, not running)", code == 200 and st.get("found") is False and st.get("running") is False, f"{code} {st}")
code, r = call("POST", "/api/onprem/start")
check("starting it needs the console's header (another site can't)", code == 403, f"{code} {r.get('error')}")
code, r = call("POST", "/api/onprem/start", {"X-X2-Console": "1"})
check("start with the header, no On-Prem folder: refused with the reason", code == 409 and "run.py" in r.get("error", ""), f"{code} {r.get('error')}")
srv.should_exit = True

# ------------------------------------------------------------------ Go with On-Prem from the console's pages
import http.server  # noqa: E402

seen = {"go": [], "stop": 0, "headers": []}


class FakeOnPrem(http.server.BaseHTTPRequestHandler):
    def _json(self, d, code=200):
        body = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json({"version": "fake", "mode": "localizing", "bridge": {"status": "connected"}, "maps": [{"name": "Lab"}],
                    "localizing": {"map": "Lab", "status": "tracking"}, "waypoints": [{"name": "Desk", "x": 1, "y": 2, "yaw": 0}],
                    "nav": None})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        seen["headers"].append(self.headers.get("X-X2-OnPrem"))
        if self.path == "/api/nav/go":
            if body.get("name") != "Desk":
                return self._json({"detail": "no waypoint " + str(body.get("name"))}, 409)
            seen["go"].append(body["name"])
            return self._json({"state": "turning", "target": "Desk"})
        if self.path == "/api/nav/stop":
            seen["stop"] += 1
            return self._json({"state": "stopped"})
        self._json({}, 404)

    def log_message(self, *args):
        pass


fport = free_port()
threading.Thread(target=http.server.HTTPServer(("127.0.0.1", fport), FakeOnPrem).serve_forever, daemon=True).start()
cfg2 = dict(cfg, onprem_url=f"http://127.0.0.1:{fport}")
app2 = create_app(cfg2, api, robot, log, background=False, asr=NoAsr())
sport = free_port()
srv = uvicorn.Server(uvicorn.Config(app2, host="127.0.0.1", port=sport, log_level="error"))
threading.Thread(target=srv.run, daemon=True).start()
for _ in range(100):
    if srv.started:
        break
    time.sleep(0.05)
code, nav = call("GET", "/api/onprem/nav")
check("the pages see On-Prem's map, how sure it is and its waypoints", code == 200 and nav.get("map") == "Lab"
      and nav.get("status") == "tracking" and nav.get("waypoints", [{}])[0].get("name") == "Desk", str(nav))
code, r = call("POST", "/api/onprem/nav/go", {"X-X2-Console": "1"})
check("Go without the operator's confirmation: refused", code == 403, f"{code} {r.get('error')}")
req = urllib.request.Request(f"http://127.0.0.1:{sport}/api/onprem/nav/go", method="POST", data=json.dumps({"name": "Desk"}).encode(),
                             headers={"Content-Type": "application/json", "X-X2-Console": "1", "X-X2-Confirm": "yes"})
try:
    with NO_PROXY.open(req, timeout=10) as r_:
        code, r = r_.status, json.loads(r_.read())
except urllib.error.HTTPError as e:
    code, r = e.code, json.loads(e.read() or b"{}")
check("Go when Teleop can't switch on (no robot bridge): refused, On-Prem not asked", code == 409 and "Can't drive" in r.get("error", "")
      and not seen["go"], f"{code} {r.get('error')}")
app2.state.teleop.state = "on"                                  # as if the operator's Teleop were on
with NO_PROXY.open(urllib.request.Request(req.full_url, method="POST", data=req.data, headers=dict(req.header_items())), timeout=10) as r_:
    code, r = r_.status, json.loads(r_.read())
check("Go with Teleop on: On-Prem walks there, asked with its own header", code == 200 and seen["go"] == ["Desk"]
      and seen["headers"][-1] == "1", f"{code} {r}")
app2.state.teleop.state = "off"
code, r = call("POST", "/api/onprem/nav/stop", {"X-X2-Console": "1"})
check("Stop reaches On-Prem", code == 200 and seen["stop"] == 1, f"{code} {r}")

# ------------------------------------------------------------------ the console in On-Prem mode (slam = "onprem")
import asyncio  # noqa: E402

asyncio.run(robot.poll_onprem())
check("On-Prem mode by default: the map and the robot's place come from On-Prem", robot.onprem_mode()
      and robot.working == "onprem:Lab" and robot.localization()["id"] == "onprem:Lab", f"{robot.working} {robot.localization()}")
check("... On-Prem's waypoints are the console's rooms (voice commands)", [r["name"] for r in robot.rooms.list(robot.working)] == ["Desk"])
code, st = call("GET", "/api/state")
texts = [r["text"] for r in st.get("readiness", [])]
check("readiness: On-Prem, its map, the robot found on it - no AgiBot map service", code == 200 and "Map: Lab" in texts
      and any("found on Lab" in t for t in texts) and not any("Robot API" in t for t in texts), str(texts))
conf = {"X-X2-Console": "1", "X-X2-Confirm": "yes"}
code, r = call("POST", "/api/cmd/navigate", conf)
check("AgiBot's navigation and map commands: refused, pointing to On-Prem", code == 410 and "On-Prem" in r.get("error", ""), f"{code} {r.get('error')}")
code, r = call("POST", "/api/cmd/start-mapping", conf)
check("... mapping too", code == 410, str(code))
code, r = call("POST", "/api/cmd/nav-cancel", conf)
check("STOP stops On-Prem's trip", code == 200 and seen["stop"] == 2, f"{code} {r}")
srv.should_exit = True

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
