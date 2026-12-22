"""Offline tests for the JSON API safety rules (no robot: the robot address is 127.0.0.1:9, and the
navigation call is replaced by a recorder). Run: .venv\\Scripts\\python.exe tests\\test_server.py"""
import json
import math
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
from x2console.aimdk import ActivityLog, AimDK, RpcError  # noqa: E402
from x2console.bridge import BridgeState  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402
from x2console.server import create_app  # noqa: E402

RESULTS = []
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, extra=""):
    cond = bool(cond)
    RESULTS.append(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def request(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, method=method, headers=headers or {},
                                 data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with NO_PROXY.open(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


# ------------------------------------------------------------------ set up
tmp = Path(tempfile.mkdtemp())
cfg = dict(config.DEFAULTS, slam="agibot", api_host="127.0.0.1", map_port=9, pnc_port=9, loc_state="127.0.0.1:9",
           mqtt="127.0.0.1:9", bridge_url="", read_only=False)
config.DATA_DIR = tmp
config.CONFIG_PATH = tmp / "config.json"
log = ActivityLog(tmp / "activity.log")
api = AimDK(cfg, log)
live = LiveState()
robot = Robot(cfg, api, live, BridgeState(), rooms.Rooms(tmp / "rooms.json"))
sent, actions = [], []
api.navigate_to = lambda map_id, x, y, yaw, confirmed=False, task_id=None: (sent.append((map_id, x, y, yaw, confirmed, task_id)),
                                                                              str(task_id))[1]
api.navigation_state = lambda task_id="0": (task_id, "RUNNING")
api.navigation_action = lambda action, task_id, confirmed=False: actions.append((action, task_id, confirmed))

port = free_port()
BASE = f"http://127.0.0.1:{port}"
class FakeAsr:                                           # Thai speech-to-text stand-in: no model needed in tests
    def __init__(self):
        self.calls, self.script = [], []                 # script: texts to hear next (voice commands)

    def info(self):
        return {"installed": True, "model": "fake", "downloaded": True, "loaded": True, "state": "ready", "error": "", "device": "CPU"}

    def transcribe(self, audio, prompt="", hints=None):
        self.calls.append((len(audio), hints["th"] if hints else prompt, hints))
        self.last_language = "th"
        return (self.script.pop(0) if self.script else "พาไปห้อง Lab หน่อยครับ"), 0.01

    def transcribe_command(self, audio):                 # voice commands and the tests: the fast Thai-model pass
        self.calls.append((len(audio), "command", None))
        return (self.script.pop(0) if self.script else "พาไปห้อง Lab หน่อยครับ"), 0.01, {"logprob": -0.1, "no_speech": 0.01}

    def speech_seconds(self, audio, threshold=0.5):
        return 1.0


FAKE_ASR = FakeAsr()
APP = create_app(cfg, api, robot, log, background=False, asr=FAKE_ASR)
server = uvicorn.Server(uvicorn.Config(APP, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)

C = {"X-X2-Console": "1"}
CC = {"X-X2-Console": "1", "X-X2-Confirm": "yes"}


def make_ready(ready=True):
    robot.api_ok, robot.working, robot.nav_state = True, "42", "IDLE"
    robot.maps = [{"id": "42", "name": "lobby"}]
    with live.lock:
        live.status, live.mode, live.last_at = "online", "STAND_DEFAULT", time.time()
        live.task = {"loc_map_id": 42 if ready else 7, "loc_map_name": "lobby", "main_state": 0, "slam_state": 3}


# ------------------------------------------------------------------- tests
st, s = request("GET", "/api/state")
check("state answers", st == 200 and {"api", "live", "readiness", "ready", "bridge", "maps"} <= set(s), str(st))

st, s = request("POST", "/api/cmd/start-mapping", {})
check("command without console header refused", st == 403 and "X-X2-Console" in s.get("error", ""), str(s))

st, s = request("POST", "/api/cmd/start-mapping", {}, C)
check("command without confirmation refused", st == 403 and "confirmation" in s.get("error", ""), str(s))

st, s = request("GET", "/api/state", headers={"Host": "evil.example"})
check("non-local Host refused (DNS rebinding)", st == 403, str(st))

st, s = request("POST", "/api/cmd/start-mapping", {}, {**CC, "Origin": "http://evil.example"})
check("cross-site Origin refused", st == 403 and "Cross-site" in s.get("error", ""), str(s))

st, s = request("POST", "/api/cmd/jump", {}, CC)
check("unknown command refused", st == 404, str(st))

make_ready()
st, s = request("POST", "/api/rooms", {"name": "Meeting A", "x": 1.5, "y": -2, "yaw_deg": 90}, C)
check("room saved", st == 200 and robot.rooms.list("42")[0]["name"] == "Meeting A", str(s))
st, s = request("POST", "/api/rooms", {"name": "Meeting A", "x": 0, "y": 0}, C)
check("duplicate room refused", st == 400, str(s))

make_ready(ready=False)
st, s = request("POST", "/api/cmd/navigate", {"room": "Meeting A"}, CC)
check("Go refused when not localized", st == 409 and "not localized" in s.get("error", "") and not sent, str(s))
check("refusal explains why and what to do", s.get("title") == "Couldn't start the trip"
      and s.get("reason", "").startswith("Some checks before guiding failed") and "Relocalize" in s.get("hint", ""), str(s))

st, s = request("POST", "/api/cmd/start-mapping", {}, CC)      # real call to 127.0.0.1:9 - nothing listens there
check("unreachable robot: 502 with the reason", st == 502 and s.get("title") == "Couldn't start mapping"
      and "127.0.0.1:9" in s.get("reason", "") and s.get("hint"), f"{st} {s.get('reason')}")

make_ready()
st, s = request("POST", "/api/cmd/navigate", {"room": "Meeting A"}, C)
check("Go without confirmation refused", st == 403 and not sent, str(s))
st, s = request("POST", "/api/cmd/navigate", {"room": "Nowhere"}, CC)
check("Go to unknown room refused", st == 404 and not sent, str(s))
st, s = request("POST", "/api/cmd/navigate", {"room": "Meeting A"}, CC)
for _ in range(100):                     # the trip runs in the background
    if sent and robot.trip:
        break
    time.sleep(0.02)
ok = st == 200 and sent and sent[0][0] == "42" and sent[0][1:3] == (1.5, -2.0) and abs(sent[0][3] - 1.5708) < 1e-3 and sent[0][4]
check("Go sends the room pose, confirmed (no robot position: straight to the robot planner)", ok, f"{st} {s} {sent}")
TID = str(sent[0][5]) if sent else ""
check("the console names the task itself (the X2 never answers a goal) and tracks the trip by it",
      TID and robot.trip and robot.trip["task_id"] == TID and robot.trip["room"] == "Meeting A", str(robot.trip))
st, s = request("POST", "/api/cmd/set-working", {"map_id": "42"}, CC)
check("map and relocalization commands are refused while a trip runs", st == 409 and "trip is running" in s.get("error", ""), str(s))
st, s = request("POST", "/api/cmd/navigate", {"room": "Meeting A"}, CC)
check("second Go refused while a trip runs", st == 409 and "already running" in s.get("error", ""), str(s))
st, s = request("GET", "/api/state")
check("state shows the job", s.get("job", {}).get("state") == "running" and s["ready"] is False, str(s.get("job")))
st, s = request("POST", "/api/cmd/nav-cancel", {}, CC)
check("STOP cancels the job and the robot task", st == 200 and actions and actions[-1][:2] == ("ActionCancel", TID)
      and request("GET", "/api/state")[1]["job"]["state"] == "cancelled", f"{s} {actions}")

st, s = request("POST", "/api/pose", {"x": 1, "y": 2, "yaw_deg": 90}, C)
check("operator pose is local only", st == 200 and robot.pose["source"] == "set by operator" and len(sent) == 1, str(s))
st, s = request("POST", "/api/routes", {"name": "Tour 1", "stops": [{"waypoint": "Meeting A", "dwell": 5}]}, C)
check("tour saved", st == 200 and request("GET", "/api/routes")[1]["routes"][0]["stops"][0]["dwell"] == 5.0, str(s))
st, s = request("POST", "/api/cmd/tour", {"route": "Tour 1"}, C)
check("tour without confirmation refused", st == 403 and len(sent) == 1, str(s))
st, s = request("POST", "/api/rooms/update", {"old_name": "Meeting A", "name": "Meeting A", "x": 1.5, "y": -2, "yaw_deg": 180}, C)
check("waypoint heading updated", st == 200 and abs(robot.rooms.list("42")[0]["yaw"] - math.pi) < 1e-3, str(s))
st, s = request("POST", "/api/rooms/update", {"old_name": "Meeting A", "name": "Meeting B", "x": 1.5, "y": -2, "yaw_deg": 180}, C)
check("renaming a waypoint renames it in its tours too", st == 200
      and request("GET", "/api/routes")[1]["routes"][0]["stops"][0]["waypoint"] == "Meeting B", str(s))

# STOP with read-only turned on mid-trip, and a STOP the robot didn't take (senior review, 2026-12-16)
make_ready()
robot.forget_pose("test")
n_sent = len(sent)
request("POST", "/api/cmd/navigate", {"room": "Meeting B"}, CC)
for _ in range(100):
    if len(sent) > n_sent and robot.trip and not robot.trip.get("ended"):
        break
    time.sleep(0.02)
TID2 = str(sent[-1][5]) if len(sent) > n_sent else ""
cfg["read_only"] = True
real_action = api.navigation_action


def refuse(action, task_id, confirmed=False):
    raise RpcError(f"{action}: robot unreachable at 127.0.0.1:9 (timed out)")


api.navigation_action = refuse
st, s = request("POST", "/api/cmd/nav-cancel", {}, CC)
check("a STOP the robot didn't take: an error, and the trip stays followed so STOP can be pressed again",
      st == 502 and TID2 and robot.trip and not robot.trip.get("ended") and robot.trip["task_id"] == TID2, f"{st} {robot.trip}")
api.navigation_action = real_action
st, s = request("POST", "/api/cmd/nav-cancel", {}, CC)
check("STOP works in read-only mode too, and names the same task again",
      st == 200 and actions[-1][:2] == ("ActionCancel", TID2) and robot.trip.get("ended"), f"{s} {actions[-1:]}")
cfg["read_only"] = False
cfg["robot"] = "d1"
st, s = request("POST", "/api/cmd/navigate", {"room": "Meeting B"}, CC)
check("with the D1 EDU selected, X2 commands are refused (its state isn't followed then)",
      st == 409 and "D1" in s.get("error", ""), str(s))
check("...and voice commands can't start an X2 trip", "D1" in APP.state.voice_agent.problem())
cfg["robot"] = "x2"

st, s = request("POST", "/api/cmd/relocalize", {"map_id": "99"}, CC)
check("relocalize only on the working map", st == 400, str(s))

cfg["read_only"] = True
st, s = request("POST", "/api/cmd/start-mapping", {}, CC)
check("read-only blocks commands", st == 403 and "Read-only" in s.get("error", ""), str(s))
cfg["read_only"] = False

st, s = request("DELETE", "/api/rooms?name=Meeting%20B&map_id=42", None, C)
check("a waypoint a tour stops at isn't deleted (the tour would break)", st == 409 and "Tour 1" in s.get("error", ""), str(s))
request("DELETE", "/api/routes?name=Tour%201&map_id=42", None, C)
st, s = request("DELETE", "/api/rooms?name=Meeting%20B&map_id=42", None, C)
check("room deleted", st == 200 and robot.rooms.list("42") == [], str(s))

st, s = request("POST", "/api/settings", {"api_host": "", "map_port": 50000}, C)
check("invalid settings refused", st == 400, str(s))
st, s = request("POST", "/api/walls", {"points": [[1, 1], [2, 1]]})
check("drawing a virtual wall needs the console header", st == 403, str(s))
st, s = request("POST", "/api/walls", {"points": [[1, 1], [2, 1], [2, 2]]}, C)
check("virtual wall saved on the working map with its own name", st == 200 and s["wall"]["name"] == "Virtual wall 1"
      and s["wall"]["points"] == [[1.0, 1.0], [2.0, 1.0], [2.0, 2.0]], str(s))
wid = s.get("wall", {}).get("id")
st, s = request("POST", "/api/walls", {"points": [[1, 1]]}, C)
check("a one-point wall is refused", st == 400, str(s))
st, s = request("POST", "/api/walls/update", {"id": wid, "name": "Lobby edge"}, C)
st2, wl = request("GET", "/api/walls")
check("virtual wall renamed and listed", st == 200 and [w["name"] for w in wl["walls"]] == ["Lobby edge"], str(wl))
st, s = request("DELETE", f"/api/walls?id={wid}", None, C)
st2, s2 = request("DELETE", f"/api/walls?id={wid}", None, C)
check("virtual wall deleted (twice: not found)", st == 200 and st2 == 404 and request("GET", "/api/walls")[1]["walls"] == [], str(s2))
st, s = request("POST", "/api/settings", {"plan_inflate_m": 0.15}, C)
check("wall clearance can go down to 0.15 m", st == 200 and cfg["plan_inflate_m"] == 0.15, str(s))
st, s = request("POST", "/api/settings", {"plan_inflate_m": 0.1}, C)
check("wall clearance below 0.15 m refused", st == 400 and cfg["plan_inflate_m"] == 0.15, str(s))
cfg["plan_inflate_m"] = 0.45

# --------------------------------------------------------- robot switch (X2 Ultra / D1 EDU)
st, s = request("GET", "/api/robot")
check("X2 selected by default", st == 200 and s.get("robot") == "x2", str(s))
st, s = request("POST", "/api/robot", {"robot": "d1"})
check("switch without console header refused", st == 403 and cfg["robot"] == "x2", str(s))
st, s = request("POST", "/api/robot", {"robot": "x3"}, C)
check("unknown robot refused", st == 400 and cfg["robot"] == "x2", str(s))
robot.nav_state = "RUNNING"
st, s = request("POST", "/api/robot", {"robot": "d1"}, C)
check("switch refused while the X2 navigates", st == 409 and "navigating" in s.get("error", "") and cfg["robot"] == "x2", str(s))
robot.nav_state = "IDLE"
st, s = request("POST", "/api/robot", {"robot": "d1"}, C)
check("switch to the D1 (saved)", st == 200 and request("GET", "/api/state")[1]["robot"] == "d1"
      and json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))["robot"] == "d1", str(s))
st, s = request("GET", "/api/d1/service")
check("D1 service status", st == 200 and s["running"] is False and set(s["defaults"]) == {"d1_mode", "d1_imgsz", "d1_source", "d1_ssh"}, str(s)[:160])
st, s = request("POST", "/api/d1/service/start", {"mode": "preview"}, C)
check("D1 server start needs confirmation", st == 403 and "confirmation" in s.get("error", ""), str(s))
st, s = request("POST", "/api/d1/x/api/motion", {"action": "start"}, C)
check("D1 arming is not relayed (stays in the D1 panel)", st == 403 and s.get("reason"), str(s))
st, s = request("GET", "/api/d1/x/api/teleop")
check("D1 teleop is not relayed", st == 403, str(s))
with socket.socket() as probe:
    d1_port_free = probe.connect_ex(("127.0.0.1", 8080)) != 0
if d1_port_free:
    st, s = request("GET", "/api/d1/x/health")
    check("D1 server down: 502 with the reason", st == 502 and "not answering" in s.get("error", "") and s.get("hint"), str(s))
st, s = request("POST", "/api/robot", {"robot": "x2"}, C)
check("switch back to the X2", st == 200 and request("GET", "/api/state")[1]["robot"] == "x2", str(s))

# what the X2 answered on 2026-12-02 (map modules off: robot license) - the state says so instead of "API offline"
robot.api_ok, robot.api_error = False, ("GetStoredMapNames: HTTP 404 from 10.0.1.41:50000 The resource "
                                        "'/rpc/aimdk.protocol.MappingService/GetStoredMapNames' was not found.")
st, s = request("GET", "/api/state")
check("map-service 404 explained as the robot license in the state and the checklist",
      s["api"].get("short") == "Map service off (robot license)" and "license" in s["api"].get("reason", "")
      and any(r["text"].startswith("Robot map service off (robot license)") for r in s["readiness"]), str(s["api"])[:160])
robot.api_ok, robot.api_error = True, ""

# LiDAR alignment and sending a pose (no bridge in this test: bridge_url is empty)
make_ready()
st, s = request("GET", "/api/reloc/scan")
check("LiDAR overlay data answers (nothing yet)", st == 200 and s["points"] == [] and s["slam"] is None, str(s)[:120])
# a sweep goes with the pose the robot had when it came: a robot that walked or turned since doesn't drag its dots into
# open space (robot test 2026-12-16)
_now = time.time()
robot.bridge.scan2d = ([(1.0, 0.0)] * 30, _now - 0.8, {"x": 1.0, "y": 2.0, "yaw": 0.0, "at": _now - 0.8})
robot.bridge.slam_pose = {"x": 1.4, "y": 2.0, "yaw": 0.5, "q": (0, 0, 0, 1), "at": _now}
st, s = request("GET", "/api/reloc/scan")
check("the LiDAR dots come with where the robot was for that sweep; the arrow with where it is now",
      st == 200 and s.get("scan_pose") == {"x": 1.0, "y": 2.0, "yaw": 0.0} and abs(s["slam"]["x"] - 1.4) < 1e-9, str(s)[:200])
robot.bridge.scan2d, robot.bridge.slam_pose = None, None
st, s = request("POST", "/api/reloc/match", {"mode": "global"}, C)
check("alignment needs a fresh LiDAR scan", st == 409 and "No LiDAR scan" in s.get("error", "") and s.get("hint"), str(s)[:160])
st, s = request("POST", "/api/cmd/relocalize-pose", {"x": 1, "y": 2, "yaw": 0.5}, C)
check("sending a pose needs confirmation", st == 403 and "confirmation" in s.get("error", ""), str(s)[:120])
st, s = request("POST", "/api/cmd/relocalize-pose", {"x": 1, "y": 2, "yaw": 0.5}, CC)
check("sending a pose needs the camera bridge", st == 409 and "No camera bridge" in s.get("error", "") and s.get("hint"), str(s)[:160])
cfg["read_only"] = True
st, s = request("POST", "/api/cmd/relocalize-pose", {"x": 1, "y": 2, "yaw": 0.5}, CC)
check("read-only blocks sending a pose", st == 403 and "Read-only" in s.get("error", ""), str(s)[:120])
cfg["read_only"] = False

# the robot reads /relocalization_pose as MAP PIXELS (robot logs 2026-12-09: metres 0.275/-0.175 became pixel (0, 0)
# = (-10, 10) m and its SLAM rejected the search). 400 px map, origin (200, 200), 20 px per metre, like the X2's.
import asyncio as _aio  # noqa: E402
import x2console.server as srv  # noqa: E402

published, real_publish, real_loc = [], srv.publish_reloc_pose, getattr(api, "localization_running", None)


async def fake_publish(url, map_id, u, v, yaw, **kw):
    published.append((url, map_id, u, v, round(yaw, 3)))
    return {"command": f"start_relocalization:{map_id}", "pixel": [u, v], "yaw": yaw}


srv.publish_reloc_pose = fake_publish
make_ready(ready=False)                                   # the robot's localized flag is off (map 7)
robot.map_cache["42"] = {"meta": {"w": 400, "h": 400, "res": 20.0, "ox": 200.0, "oy": 200.0, "name": "lobby", "id": "42"},
                         "png": b""}
cfg["bridge_url"] = "ws://bridge.test:8765"
api.localization_running = lambda: False                 # its SLAM is stopped (as after a failed search)
st, s = request("POST", "/api/cmd/relocalize-pose", {"x": 0.28, "y": -0.13, "yaw": 1.38}, CC)
check("the pose goes to the robot as a map pixel: (0.28, -0.13) m -> (206, 203)",
      st == 200 and published and published[-1][2:4] == (206, 203) and published[-1][1] == "42", f"{st} {published}")
check("the activity log names the pixel and the metres", any("map pixel (206, 203)" in line for line in log.lines()[-4:]),
      str(log.lines()[-3:])[:200])
st, s = request("POST", "/api/cmd/relocalize-pose", {"x": 50, "y": 0, "yaw": 0}, CC)
check("a pose off the map is refused", st == 400 and "outside" in s.get("error", ""), str(s)[:120])

# the robot's own SLAM state is its report: stopped for the search, running again = it found itself
r = robot.reloc
check("a sent pose waits for the robot (via pose; SLAM was stopped)", r and r["via"] == "pose" and r["saw_stopped"]
      and not r["result"], str(r))
api.localization_running = lambda: True
_aio.run(robot.read_loc_running())
robot._update_reloc()
check("SLAM running again after the search = success (how: slam)", robot.reloc["result"] == "success"
      and robot.reloc["how"] == "slam", str(robot.reloc))
st, s = request("GET", "/api/state")
loc_item = next((x for x in s["readiness"] if "localized" in x["text"] or "SLAM" in x["text"]), {})
check("the robot's SLAM found itself: the checklist counts it (its navigation needs only the SLAM)",
      loc_item.get("ok") and "its SLAM" in loc_item.get("text", "") and s["localized"]["how"] == "slam"
      and s["localized"]["id"] == "42", str(loc_item) + str(s["localized"])[:160])
robot.scan_match = {"on": 0.2, "score": 0.2, "points": 500, "at": time.time(), "map_id": "42"}
robot.bad_fits = 1
st, s = request("GET", "/api/state")
check("one LiDAR reading that misses the walls (a dock, a crowd) doesn't take the localization away",
      s["localized"]["id"] == "42", str(s["localized"])[:200])
robot.bad_fits = 2
st, s = request("GET", "/api/state")
check("SLAM running but its LiDAR misses the walls twice in a row: not localized", s["localized"]["id"] is None
      and "doesn't fit" in s["localized"]["text"], str(s["localized"])[:200])
robot.scan_match, robot.bad_fits = None, 0
robot.slam_confirmed = None
st, s = request("GET", "/api/state")
check("SLAM running, never seen relocalizing, no LiDAR check: not confirmed", s["localized"]["id"] is None
      and "isn't confirmed" in s["localized"]["text"], str(s["localized"])[:200])
robot.scan_match = {"on": 0.66, "score": 0.7, "points": 500, "at": time.time(), "map_id": "42"}
st, s = request("GET", "/api/state")
check("SLAM running and the LiDAR fits the map: localized", s["localized"]["id"] == "42" and "66 %" in s["localized"]["text"],
      str(s["localized"])[:200])
robot.scan_match = None
api.localization_running = lambda: False
_aio.run(robot.read_loc_running())
robot.maps = [{"id": "42", "name": "lobby"}, {"id": "7", "name": "hall"}]   # the flag names a map the robot has
st, s = request("GET", "/api/state")
robot.maps = [{"id": "42", "name": "lobby"}]
check("SLAM stopped: not localized, and the old fix is forgotten", s["localized"]["id"] != "42" and robot.slam_confirmed is None
      and "not localized" in s["localized"]["text"] and "lobby" in s["localized"]["text"], str(s["localized"])[:200])
api.localization_running = lambda: True
with live.lock:
    live.task = dict(live.task, loc_map_id=545595168880, loc_map_name="")    # a stale id the robot has no map for
st, s = request("GET", "/api/state")
check("a stale task-state map id is ignored (not shown as 'another map')", s["localized"]["id"] is None
      and "545595168880" not in s["localized"]["text"] and "not localized" in s["localized"]["text"], str(s["localized"])[:200])
make_ready(ready=False)

robot.start_reloc("42", how="pose", running_before=True)  # it was localizing: running alone proves nothing
robot._update_reloc()
check("running before and after, never seen stopped: not counted", robot.reloc["result"] is None, str(robot.reloc))
api.localization_running = lambda: False
_aio.run(robot.read_loc_running())
api.localization_running = lambda: True
_aio.run(robot.read_loc_running())
robot._update_reloc()
check("stopped, then running: counted", robot.reloc["result"] == "success" and robot.reloc["how"] == "slam", str(robot.reloc))

robot.loc_running, robot.loc_running_at = True, time.time() - 5   # read before the search began
robot.start_reloc("42", how="global")
robot._update_reloc()
check("global search: a reading from before it began does not count", robot.reloc["result"] is None, str(robot.reloc))
_aio.run(robot.read_loc_running())
robot._update_reloc()
check("global search: running again afterwards counts", robot.reloc["result"] == "success", str(robot.reloc))

make_ready()                                              # the robot's own flag: success how "robot"
robot.start_reloc("42", how="global")
robot._update_reloc()
check("the robot's localized flag still counts first (how: robot)", robot.reloc["how"] == "robot", str(robot.reloc))

srv.publish_reloc_pose = real_publish
if real_loc:
    api.localization_running = real_loc
cfg["bridge_url"] = ""
robot.reloc = None
robot.map_cache.pop("42", None)

# map views are cropped to the explored area: meta?fit=1 and image?fit=1 agree
import io as _io  # noqa: E402

from PIL import Image as _Image, ImageDraw as _Draw  # noqa: E402

_im = _Image.new("L", (400, 400), 255)
_Draw.Draw(_im).rectangle([150, 160, 250, 230], fill=229)
_b = _io.BytesIO()
_im.save(_b, format="PNG")
robot.map_cache["43"] = {"meta": {"w": 400, "h": 400, "res": 20.0, "ox": 200.0, "oy": 200.0, "name": "fit", "id": "43"},
                         "png": _b.getvalue()}
st, fm = request("GET", "/api/maps/43/meta?fit=1")
st2, full = request("GET", "/api/maps/43/meta")
check("meta?fit=1 crops to the explored area plus 1.5 m", st == 200 and fm["crop"] == [120, 130, 281, 261]
      and fm["w"] == 161 and fm["h"] == 131 and fm["ox"] == 80.0 and fm["oy"] == 70.0 and full["w"] == 400, str(fm))
with urllib.request.urlopen(BASE + "/api/maps/43/image?theme=light&fit=1", timeout=10) as _r:
    _crop = _Image.open(_io.BytesIO(_r.read()))
check("image?fit=1 has the cropped size", _crop.size == (161, 131), str(_crop.size))
robot.map_cache.pop("43", None)

# the poller keeps the map service's last result: navigation answering every round must not hide a map service
# that is down (2026-12-09: "the API keeps disconnecting and reconnecting")
import asyncio  # noqa: E402
from x2console.aimdk import RpcError  # noqa: E402


class FlakyMapApi:
    map_down = True

    def navigation_state(self, task_id="0"):
        return "0", "IDLE"

    def _map(self):
        if self.map_down:
            raise RpcError("GetCurrentWorkingMap: robot unreachable at 10.0.1.41:50000 ([WinError 10061] refused)")

    def working_map(self):
        self._map()
        return "42"

    def localization_running(self):
        return False

    def list_maps(self):
        self._map()
        return [{"id": "42", "name": "lobby"}]


fapi = FlakyMapApi()
r2 = Robot(cfg, fapi, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms2.json"))
seen = []
for t in range(12):
    asyncio.run(r2.poll_once(t))
    seen.append(r2.api_ok)
check("a down map service stays 'not ok' on every round (no flapping)", seen == [False] * 12 and "50000" in r2.api_error,
      str(seen))
fapi.map_down = False
asyncio.run(r2.poll_once(15))
check("and recovers on the next map check", r2.api_ok is True and r2.working == "42" and r2.maps, r2.api_error)

# cameras are subscribed only while the Sensors page is open: it calls /api/cameras/watch every few seconds
robot.bridge.camera_wanted_until = 0.0
st, s = request("GET", "/api/cameras/watch")
check("Sensors page keeps the cameras subscribed", st == 200 and robot.bridge.camera_wanted_until > time.time() + 5, str(s))

# maps saved on this PC: import a PNG + JSON pair; shown from the copy when the robot can't give the map
import base64  # noqa: E402
import io  # noqa: E402
from PIL import Image  # noqa: E402

buf = io.BytesIO()
Image.new("RGB", (120, 80), (224, 229, 241)).save(buf, "PNG")
png_b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
info = {"map_id": "900001", "map_name": "office copy", "width": 120, "height": 80, "resolution": 20,
        "origin_x": 10, "origin_y": 70, "rotate_angle": 0}
st, s = request("POST", "/api/maps/import", {"png_b64": png_b64, "info": info}, C)
check("map imported from PNG + JSON", st == 200 and s.get("map_id") == "900001", str(s)[:120])
st, s = request("GET", "/api/state")
check("imported map listed as saved on this PC", any(m["id"] == "900001" and m["source"] == "import" for m in s["saved_maps"]),
      str(s["saved_maps"])[:160])
st, s = request("GET", "/api/maps/900001/meta")                      # robot API unreachable in this test
check("the robot can't give it: shown from the PC copy", st == 200 and s.get("saved") is True and s["w"] == 120, str(s)[:120])
st, s = request("POST", "/api/maps/import", {"png_b64": png_b64, "info": info | {"width": 300}}, C)
check("a PNG that doesn't match its JSON is refused", st == 400 and "120x80" in s.get("reason", "") and s.get("hint"), str(s)[:160])
st, s = request("POST", "/api/maps/import", {"png_b64": png_b64, "info": {"map_id": "1"}}, C)
check("a JSON without the map fields is refused", st == 400 and "misses" in s.get("error", ""), str(s)[:120])
robot.store.save_index("900001", [{"id": "900001", "name": "office copy"}])
st, s = request("GET", "/api/state")
check("last working map remembered for when the map service is down", s["last_working"] == "900001" or s["working"]["id"],
      str(s["last_working"]))

# reception assistant: phrases per room of the working map, replies, and a dry run (nothing goes to the robot)
make_ready()
robot.rooms.add("42", "Neptune", 1.0, 2.0, 0.0)
st, ad = request("GET", "/api/assistant")
check("assistant lists the working map's rooms, switches off", st == 200
      and any(r["name"] == "Neptune" for r in ad["rooms"]) and not any(ad["switches"].values())
      and ad["map_id"] == "42" and ad["live"]["dialog"] == "idle"
      and ad["greet_hours"] == ["07:00", "20:00"], str(ad)[:200])
st, sv = request("POST", "/api/assistant", {"phrases": {"Neptune": "เนปจูน, ห้องเนปจูน"}, "replies": {"go": "ตามมาเลย {room}"}})
check("saving needs the console header", st == 403, str(sv)[:120])
st, sv = request("POST", "/api/assistant", {"map_id": "7", "phrases": {"Neptune": "x y"}}, C)
check("phrases from a page opened on another working map are refused (they'd blank this map's)", st == 409, str(sv)[:120])
st, sv = request("POST", "/api/assistant", {"map_id": "42", "phrases": {"Neptune": "เนปจูน, ห้องเนปจูน"}, "replies": {"go": "ตามมาเลย {room}"}}, C)
st2, ad = request("GET", "/api/assistant")
check("phrases and replies saved", st == 200 and next(r for r in ad["rooms"] if r["name"] == "Neptune")["phrases"] == ["เนปจูน", "ห้องเนปจูน"]
      and ad["replies"]["go"] == "ตามมาเลย {room}", str(ad)[:200])
n_sent = len(sent)
st, tr = request("POST", "/api/assistant/try", {"text": "พาไปห้องเนปจูนหน่อย"}, C)
check("dry run: the room, and the robot asks to confirm it first; nothing sent", st == 200 and tr["match"]["room"] == "Neptune"
      and tr["reply"] == "คุณจะไปห้อง Neptune ใช่ไหมครับ" and "confirm" in tr["action"] and len(sent) == n_sent, str(tr)[:200])
st, tr = request("POST", "/api/assistant/try", {"text": "เดี๋ยวผมแวะเนปจูนก่อนนะ"}, C)
check("dry run uses the live rules: a sentence that only mentions a room asks nothing", st == 200 and tr["reply"] == ""
      and "not a request" in tr["action"], str(tr)[:200])
st, tr = request("POST", "/api/assistant/try", {"text": "  "}, C)
check("dry run needs a sentence", st == 400, str(tr)[:120])
robot.rooms.remove("42", "Neptune")

# joints and the robot speaker (through the bridge; call_service replaced by a fake robot)
robot.bridge.joints = {"leg": {"state": 0, "joints": [{"name": "left_knee", "position": 0.5, "velocity": 0.0, "effort": 3.0,
                                                       "error_code": 0}], "at": time.time()}}
robot.bridge.motors = {"left_knee": {"motor_temp": 41, "board_temp": 38, "at": time.time()}}
st, jd = request("GET", "/api/joints")
check("joints: groups and motor temperatures, and asking keeps the subscription", st == 200
      and jd["groups"]["leg"]["joints"][0]["effort"] == 3.0 and jd["motors"]["left_knee"]["motor_temp"] == 41
      and robot.bridge.joints_wanted_until > time.time() + 5, str(jd)[:200])
svc_calls, real_call = [], srv.call_service


async def fake_call(state, name, req, timeout=6.0):
    svc_calls.append((name, req))
    if name.endswith("GetVolume"):
        return {"reponse": {"status": {"value": 1}}, "audio_volume": 60}
    return {"reponse": {"status": {"value": 1}}, "audio_volume": req["audio_volume"]}


srv.MODEL_BUNDLE = config.DATA_DIR / "no-bundle"          # leave the repository's own URDF out of these checks
st, jd0 = request("GET", "/api/joints")
check("no URDF on this PC: no figure", st == 200 and jd0["model"] is None, str(jd0.get("model")))
(config.DATA_DIR / "robot_model" / "pkg").mkdir(parents=True, exist_ok=True)
(config.DATA_DIR / "robot_model" / "pkg" / "x2_ultra.urdf").write_text("""<robot name="t">
  <link name="base"/><link name="a"/><link name="b"/><link name="imu_link"/>
  <joint name="left_knee" type="revolute"><parent link="base"/><child link="a"/><origin xyz="0 0 1" rpy="0 0 0"/>
    <axis xyz="0 0 1"/><limit lower="-1" upper="1" effort="1" velocity="1"/></joint>
  <joint name="j2" type="revolute"><parent link="a"/><child link="b"/><origin xyz="1 0 0" rpy="0 0 0"/><axis xyz="0 1 0"/></joint>
  <joint name="imu" type="fixed"><parent link="base"/><child link="imu_link"/><origin xyz="0 0 0.5"/></joint>
</robot>""", encoding="utf-8")
st, jd1 = request("GET", "/api/joints")
fig = jd1.get("model") or {}
check("with the URDF: joint positions for the robot's current angles", st == 200 and fig.get("file") == "x2_ultra.urdf"
      and fig["joints"]["left_knee"] == [0, 0, 1] and fig["matched"] == 1 and fig["moving"] == 2 and len(fig["bones"]) == 2, str(fig)[:200])
check("the model names its URDF address for the 3D view", fig.get("url") == "/api/robot-model/pkg/x2_ultra.urdf", str(fig.get("url")))
(config.DATA_DIR / "robot_model" / "pkg" / "meshes").mkdir(exist_ok=True)
(config.DATA_DIR / "robot_model" / "pkg" / "meshes" / "a link.STL").write_bytes(b"solid t\nendsolid t\n")
(config.DATA_DIR / "robot_model" / "pkg" / "notes.txt").write_text("not a model file", encoding="utf-8")


def raw(path):
    try:
        with NO_PROXY.open(urllib.request.Request(BASE + path), timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


st, urdf_txt = raw("/api/robot-model/pkg/x2_ultra.urdf")
check("the 3D view gets the URDF from this PC", st == 200 and b"left_knee" in urdf_txt, str(urdf_txt)[:80])
st, stl = raw("/api/robot-model/pkg/meshes/a%20link.STL")
check("and its meshes (names with spaces too)", st == 200 and stl.startswith(b"solid"), str(st))
# the repository's URDF package is used when this PC has no copy from the robot; a copy in data/ wins
_bundle = config.DATA_DIR / "bundle"
(_bundle / "pkgB").mkdir(parents=True, exist_ok=True)
(_bundle / "pkgB" / "x2_ultra.urdf").write_text('<robot name="bundled"><link name="base"/></robot>', encoding="utf-8")
srv.MODEL_BUNDLE = _bundle
check("a copy from the robot (data/robot_model) wins over the repository's", request("GET", "/api/joints")[1]["model"]["name"] == "t")
(config.DATA_DIR / "robot_model").rename(config.DATA_DIR / "robot_model_off")
_fig = request("GET", "/api/joints")[1].get("model") or {}
check("without one, the repository's URDF package is used", _fig.get("name") == "bundled"
      and _fig.get("url") == "/api/robot-model/pkgB/x2_ultra.urdf" and raw(_fig.get("url") or "/")[0] == 200, str(_fig)[:160])
(config.DATA_DIR / "robot_model_off").rename(config.DATA_DIR / "robot_model")
srv.MODEL_BUNDLE = config.DATA_DIR / "no-bundle"
for bad in ("/api/robot-model/pkg/notes.txt", "/api/robot-model/../config.json", "/api/robot-model/pkg/%2e%2e/%2e%2e/config.json",
            "/api/robot-model/pkg/..%5C..%5Cconfig.json", "/api/robot-model/pkg/nothing.urdf"):
    st, body = raw(bad)
    check(f"not served: {bad}", st == 404 and b'"robot"' not in body, f"{st} {body[:80]!r}")
srv.call_service = fake_call
robot.bridge.volume = None
st, vg = request("GET", "/api/volume")
check("volume read from the robot (GetVolume) when not heard on its topic", st == 200 and vg["volume"] == 60
      and svc_calls[-1][0].endswith("GetVolume"), str(vg))
st, vs = request("POST", "/api/volume", {"volume": 25}, C)
check("volume set (SetVolume) and logged", st == 200 and vs["volume"] == 25 and svc_calls[-1] == ("/aimdk_5Fmsgs/srv/SetVolume", {"audio_volume": 25})
      and any("SetVolume 25" in line for line in log.lines()[-3:]), str(vs))
st, vb = request("POST", "/api/volume", {"volume": 250}, C)
check("volume outside 0-100 refused", st == 400, str(vb)[:100])
srv.call_service = real_call
robot.bridge.joints, robot.bridge.motors, robot.bridge.volume = {}, {}, None

# one-click LAN / AP switch (header): the presets, applied at once, other settings kept
saved_cfg = {k: cfg[k] for k in srv.LINKS["lan"]} | {"read_only": cfg["read_only"], "planner": cfg["planner"]}
st, lk = request("POST", "/api/link", {"link": "wifi"}, C)
st2, s2 = request("GET", "/api/state")
check("switch to the robot Wi-Fi: its addresses in use at once, reported as the link", st == 200 and lk["link"] == "wifi"
      and all(cfg[k] == v for k, v in srv.LINKS["wifi"].items()) and s2["link"] == "wifi" and "links_up" in s2, str(lk))
check("other settings are kept", cfg["planner"] == saved_cfg["planner"] and cfg["read_only"] == saved_cfg["read_only"])
st, lk = request("POST", "/api/link", {"link": "lan"}, C)
check("and back to the LAN", st == 200 and srv.link_of(cfg) == "lan" and request("GET", "/api/state")[1]["link"] == "lan", str(lk))
st, lk = request("POST", "/api/link", {"link": "5g"}, C)
check("an unknown link is refused", st == 400, str(lk)[:100])
check("addresses edited by hand count as custom", srv.link_of(dict(cfg, api_host="10.9.9.9")) == "custom")
WLAN = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 7 BE200 320MHz
    State                  : connected
    SSID                   : Office_WiFi
    AP BSSID               : 00:11:22:33:44:55
"""
check("netsh: the Wi-Fi network this PC is on", srv.parse_wlan(WLAN) == "Office_WiFi", str(srv.parse_wlan(WLAN)))
check("netsh: not connected gives no network",
      srv.parse_wlan(WLAN.replace(": connected", ": disconnected").replace("    SSID                   : Office_WiFi\n", "")) is None)
TWO = WLAN.replace(": connected", ": disconnected") + WLAN.replace("Office_WiFi", "Robot_Hotspot").replace("Name                   : Wi-Fi", "Name                   : Wi-Fi 2")
check("netsh: two adapters - the connected one counts", srv.parse_wlan(TWO) == "Robot_Hotspot", str(srv.parse_wlan(TWO)))
check("netsh: no Wi-Fi service", srv.parse_wlan("The Wireless AutoConfig Service (wlansvc) is not running.") is None)
check("state reports this PC's Wi-Fi (none without the background probe)", request("GET", "/api/state")[1].get("pc_wifi", "missing") is None)
_tsx = (Path(__file__).resolve().parent.parent / "web" / "src" / "pages" / "Settings.tsx").read_text(encoding="utf-8")
check("the header presets match the Settings page presets", all(str(v) in _tsx for preset in srv.LINKS.values() for v in preset.values()))
for k, v in saved_cfg.items():
    cfg[k] = v

# robot Wi-Fi preset (Settings): soc0 on 192.168.88.88, soc1 on its own robot-Wi-Fi address (no tunnel)
WIFI = {"api_host": "192.168.88.138", "map_port": 50000, "pnc_port": 53176, "loc_state": "192.168.88.88:51057",
        "mqtt": "192.168.88.88:1883", "bridge_url": "ws://192.168.88.88:8765"}
st, s = request("POST", "/api/settings", WIFI, C)
got = request("GET", "/api/settings")[1]
check("robot Wi-Fi addresses saved and used at once", st == 200 and all(got[k] == v for k, v in WIFI.items())
      and api._target("PncService") == "192.168.88.138:53176" and api._target("MappingService") == "192.168.88.138:50000"
      and api._target("SLAMLocalizationService") == "192.168.88.88:51057", str(s))

# ------------------------------------------------ voice test (Assistant page): speak and listen, no walking
st, s = request("POST", "/api/voice/say", {"text": "สวัสดีครับ"}, C)
check("speaking needs the bridge", st == 502, str(s)[:120])
said = []


async def fake_tts(state, name, req, timeout=6.0):
    said.append((name, req))
    return {"response": {"header": {"code": 0}}, "raw": b"\x01"}
srv.call_service = fake_tts
st, s = request("POST", "/api/voice/say", {"text": "สวัสดีครับ ยินดีต้อนรับครับ"}, C)
r = said[-1][1]["tts_req"] if said else {}
check("the robot says the text: PlayTts, interaction priority, named caller, a trace id",
      st == 200 and said[-1][0] == "/aimdk_5Fmsgs/srv/PlayTts" and r.get("text") == "สวัสดีครับ ยินดีต้อนรับครับ"
      and r.get("priority_level") == {"value": 6} and r.get("domain") == "x2-console" and s.get("trace_id") == r.get("trace_id")
      and robot.bridge.tts_wanted_until > time.time(), str(s)[:160])
st, s = request("POST", "/api/voice/say", {"text": "  "}, C)
check("nothing to say is refused", st == 400)
cfg["read_only"] = True
st, s = request("POST", "/api/voice/say", {"text": "hello"}, C)
check("read-only mode blocks speaking", st == 403 and len(said) == 1, str(s)[:100])
cfg["read_only"] = False
srv.call_service = real_call

robot.rooms.add("42", "Lab", 1.0, 1.0, 0.0)
sent_before = len(sent)
st, s = request("POST", "/api/voice/listen", {"seconds": 2}, C)
check("listening needs the bridge (the microphones come through it)", st == 502, str(s)[:120])
robot.bridge.ws = object()
cfg["bridge_url"] = ""                                   # earlier link tests set the robot's address: never reach the robot here
srv.asr_module.installed = lambda: True
st, s = request("POST", "/api/voice/listen", {"seconds": 2}, C)
time.sleep(0.4)
import math as _m  # noqa: E402
import struct as _st  # noqa: E402
_tone = b"".join(_st.pack("<6h", 0, int(12000 * _m.sin(2 * _m.pi * 300 * i / 16000)), 0, 0, 0, 0) for i in range(16000 * 2))
robot.bridge.mic_info = {"channels": 6, "mics": 4, "rate": 16000, "format": "S16LE"}
_calls_before = len(FAKE_ASR.calls)
for _i, k in enumerate(range(0, len(_tone), 5760)):
    if _i != 10:                                         # one 30 ms piece never arrives (the bridge's 1-deep queue)
        robot.bridge.mic_chunks.append((time.time(), 50.0 + _i * 0.03, _tone[k:k + 5760]))
_rtone = b"".join(_st.pack("<h", int(8000 * _m.sin(2 * _m.pi * 400 * i / 16000))) for i in range(16000))
for _i in range(10):                                     # AgiBot's own cleaned sound, its sequence 1..11 without 5
    robot.bridge.robot_audio.append((time.time(), _i + 1 + (_i >= 4), 2, 7, _rtone[_i * 3200:(_i + 1) * 3200]))
v = {}
for _ in range(80):
    v = request("GET", "/api/voice")[1]
    if v["listen"].get("state") == "error" or (v["listen"].get("state") == "done" and not v["listen"].get("comparing")):
        break
    time.sleep(0.1)
L = v.get("listen", {})
check("listening test: robot mic -> text -> what the robot would do, by the live rules (nothing sent)",
      st == 200 and L.get("state") == "done" and L.get("heard") == "พาไปห้อง Lab หน่อยครับ" and L.get("wake") is False
      and (L.get("answer") or {}).get("match", {}).get("room") == "Lab"
      and (L.get("answer") or {}).get("reply") == "คุณจะไปห้อง Lab ใช่ไหมครับ" and L.get("mic") == 1 and len(sent) == sent_before
      and abs(L.get("recorded", 0) - 2.0) < 0.05, str(L)[:220])
check("...with the live voice commands' speech-to-text (the fast Thai pass, no hint)", FAKE_ASR.calls
      and FAKE_ASR.calls[-1][1] == "command", str(FAKE_ASR.calls[-1:]))
_vers = L.get("versions") or []
check("AgiBot's own cleaned sound first (the clearest), then ours and the sound as it arrived, to compare",
      [x.get("key") for x in _vers] == ["robot", "clean", "raw"] and all(not x.get("pending") and x.get("heard") for x in _vers)
      and len(FAKE_ASR.calls) - _calls_before == 3 and L.get("comparing") is False and L.get("robot_msgs") == 10
      and "1 pieces missing" in _vers[0].get("label", "") and all(x.get("language") == "th" for x in _vers), str(_vers)[:300])
check("sound lost on the way is counted (one piece of 67) and patched: the cleaned one keeps the full 2 s",
      (L.get("lost") or {}).get("chunks") == 1 and (L.get("lost") or {}).get("of") == 67 and _vers[1].get("secs") == 2.0,
      str(L.get("lost")) + " " + str([x.get("secs") for x in _vers]))
check("how muffled each version is (share of 1-4 kHz) is shown", all("highs" in x for x in _vers), str([x.get("highs") for x in _vers]))


def _wav(name):
    try:
        with NO_PROXY.open(urllib.request.Request(BASE + f"/api/voice/{name}.wav"), timeout=5) as _r:
            return _r.status, _r.read()
    except urllib.error.HTTPError as _e:
        return _e.code, b""


_ok = {n: _wav(n) for n in ("clean", "raw", "robot", "last")}
check("every version can be played back (last = the cleaned one; the raw one is short of the lost piece)", all(c == 200 and w[:4] == b"RIFF" for c, w in _ok.values())
      and len(_ok["clean"][1]) == 44 + 32000 * 2 and len(_ok["raw"][1]) == 44 + 31520 * 2 and _ok["last"][1] == _ok["clean"][1],
      str({n: (c, len(w)) for n, (c, w) in _ok.items()}))
check("no other files are served from there", _wav("..%2Fconfig")[0] == 404 and _wav("secret")[0] == 404)
st, s = request("POST", "/api/voice/listen", {"seconds": 2}, C)
time.sleep(0.2)
st2, s2 = request("POST", "/api/voice/listen", {"seconds": 2}, C)
check("one listening test at a time", st == 200 and st2 == 409, f"{st} {st2}")
for _ in range(60):
    if request("GET", "/api/voice")[1]["listen"].get("state") in ("done", "error"):
        break
    time.sleep(0.1)
# ---- this PC's microphone (recorded by the browser): transcribed like the robot's, into the transcript
import io as _io  # noqa: E402
import wave as _wave  # noqa: E402
_buf = _io.BytesIO()
with _wave.open(_buf, "wb") as _w:
    _w.setnchannels(1)
    _w.setsampwidth(2)
    _w.setframerate(16000)
    _w.writeframes(b"".join(_st.pack("<h", int(16384 * _m.sin(2 * _m.pi * 440 * i / 16000))) for i in range(16000)))


def _post_audio(data, headers):
    try:
        with NO_PROXY.open(urllib.request.Request(BASE + "/api/voice/transcribe", data=data, headers=headers, method="POST"), timeout=20) as _r:
            return _r.status, json.loads(_r.read())
    except urllib.error.HTTPError as _e:
        return _e.code, json.loads(_e.read() or b"{}")


_calls_before = len(FAKE_ASR.calls)
st, s = _post_audio(_buf.getvalue(), {"Content-Type": "audio/wav", "X-X2-Console": "1"})
check("this PC's microphone: the recording is turned into text and what the robot would do",
      st == 200 and s.get("source") == "pc" and s.get("wake") is False and s.get("room") == "Lab" and abs(s.get("secs", 0) - 1.0) < 0.05
      and -10.0 < (s.get("level") or 0) < -8.0 and len(FAKE_ASR.calls) == _calls_before + 1
      and FAKE_ASR.calls[-1][1] == "command" and "asked to confirm" in s.get("action", "") and len(sent) == sent_before, str(s)[:250])
_tr = request("GET", "/api/voice")[1].get("transcript", [])
check("the transcript has what the robot heard and what this PC heard, oldest first",
      [e.get("source") for e in _tr][-2:] == ["robot", "pc"] and _tr[-1].get("room") == "Lab", str([(e.get("source"), e.get("room")) for e in _tr]))
check("the PC recording can be played back", _wav("pc")[0] == 200 and _wav("pc")[1][:4] == b"RIFF")
check("a recording without the console's header is refused", _post_audio(_buf.getvalue(), {"Content-Type": "audio/wav"})[0] == 403)
check("an empty recording is refused", _post_audio(b"", {"Content-Type": "audio/webm", "X-X2-Console": "1"})[0] == 400)
check("garbage instead of sound is refused, not crashed on", _post_audio(b"not audio at all" * 10, {"Content-Type": "audio/webm", "X-X2-Console": "1"})[0] == 400)
st, s = request("DELETE", "/api/voice/transcript", None, C)
check("the transcript can be cleared", st == 200 and request("GET", "/api/voice")[1].get("transcript") == [], str(s)[:100])

# ---- voice commands, wired: AgiBot's sound -> text -> "คุณจะไปห้อง Lab ใช่ไหมครับ" -> yes -> go line and the trip
import asyncio  # noqa: E402
make_ready()
robot.forget_pose("test")                        # no position: the trip goes straight to the robot's planner
request("POST", "/api/assistant", {"voice": True, "replies": {"go": "เชิญตามผมมานะครับ"}}, C)   # an earlier test changed it
# (the switch on: the trip is checked against it at the last moment; no background loop runs in these tests)
said, sent_before = [], len(sent)
srv.call_service = fake_tts
agent = APP.state.voice_agent
run = lambda coro: asyncio.run_coroutine_threadsafe(coro, APP.state.loop).result(15)
import numpy as np  # noqa: E402
MICS = np.random.default_rng(5).standard_normal((32000, 4)).astype(np.float32) * 0.05   # 2 s of the robot's 4 mics
FAKE_ASR.script = ["พาไปห้อง Lab หน่อยครับ", "ใช่ครับ"]      # reception: no wake word ("lingxi lingxi" is AgiBot's)
run(agent.handle((MICS, time.time() - 1.0, time.time())))
lines = [r[1]["tts_req"] for r in said]
check("a room heard in the robot's conversation: it asks back, cutting in on its own assistant",
      [x["text"] for x in lines] == ["คุณจะไปห้อง Lab ใช่ไหมครับ"] and lines[0]["is_interrupted"] is True and not sent[sent_before:]
      and request("GET", "/api/assistant/live")[1].get("dialog") == "confirming", str(lines))
_, live_now = request("GET", "/api/assistant/live")
run(agent.handle((MICS, time.time(), agent.speaking_until + 1.0)))
for _ in range(100):
    if sent[sent_before:]:
        break
    time.sleep(0.02)
st, s = request("GET", "/api/state")
check("yes: 'เชิญตามผมมานะครับ', then the trip to Lab (as if Go was pressed)", said[-1][1]["tts_req"]["text"] == "เชิญตามผมมานะครับ"
      and sent[sent_before:] and sent[sent_before][1:3] == (1.0, 1.0) and s.get("job", {}).get("name") == "Lab", f"{[r[1]['tts_req']['text'] for r in said]} {sent[sent_before:]}")
_tr = request("GET", "/api/voice")[1].get("transcript") or []
check("both utterances are in the transcript as voice commands", [e.get("source") for e in _tr][-2:] == ["voice", "voice"]
      and "guiding to Lab" in _tr[-1].get("action", ""), str([(e.get("source"), e.get("action")) for e in _tr]))
FAKE_ASR.script = ["พาไปห้อง Lab หน่อย"]
n_said, n_calls = len(said), len(FAKE_ASR.calls)
run(agent.handle((MICS, time.time(), agent.speaking_until + 2.0)))
check("while the robot walks that trip it doesn't even transcribe (footsteps), says nothing, starts nothing",
      len(said) == n_said and len(FAKE_ASR.calls) == n_calls and len(sent[sent_before:]) == 1
      and request("GET", "/api/assistant/live")[1].get("skipped", {}).get("walking") == 1, str([r[1]["tts_req"]["text"] for r in said]))
FAKE_ASR.script = []
request("POST", "/api/cmd/nav-cancel", {}, CC)
check("the trip a voice command started is stopped like any other", APP.state.nav.job["state"] == "cancelled",
      str(APP.state.nav.job.get("state")))
APP.state.nav.job["ended"] -= 120                # long ago: no "just guided a visitor" quiet time for the greeting tests
request("POST", "/api/assistant", {"voice": False}, C)
# the robot's own report of when its line starts and ends sets the "still talking" window (robot test 2026-12-16)
note, _n = APP.state.note_agibot, time.time()
agent.speaking_until = _n + 5.0                  # what the text alone suggested
note(srv.TTS_STATUS, {"trace_id": "x2c-1", "tts_status": {"value": 1}, "text": "คุณจะไปห้อง Lab ใช่ไหมครับ"}, _n)
note(srv.TTS_STATUS, {"trace_id": "x2c-1", "tts_status": {"value": 3}, "text": ""}, _n + 1.0)
check("the robot saying its line has ended closes the talking window at once (+0.1 s; the mics mute 0.18 s more)",
      abs(agent.speaking_until - (_n + 1.1)) < 0.01, str(agent.speaking_until - _n))
note(srv.TTS_STATUS, {"trace_id": "_1765_42", "tts_status": {"value": 2}, "text": ""}, _n - 100.0)   # long ago: no
check("AgiBot's own speech still marks its conversation", abs((request("GET", "/api/assistant/live")[1].get("agibot_at") or 0)
      - (_n - 100.0)) < 0.01)                    # quiet time left over for the greeting tests below
agent.speaking_until = 0.0

# ---- face greeting: close, looking at the robot, stayed -> the greet line once (speech only)
from x2console.greeter import Face  # noqa: E402
st, s = request("POST", "/api/assistant", {"greet_hours": ["18:00", "08:00"]}, C)
check("greeting hours must be two times, the first earlier", st == 400, str(s)[:120])
request("POST", "/api/assistant", {"greet_hours": ["00:00", "23:59"]}, C)
agent.speaking_until = 0.0
said.clear()
greet_once, t0 = APP.state.greet_once, time.time()
face = Face((0.4, 0.3, 0.12, 0.18), distance_m=1.2)
d1 = run(greet_once([face], t0))
d2 = run(greet_once([face], t0 + 1.5))
d3 = run(greet_once([face], t0 + 3.0))
check("a visitor close and looking at the robot for 1.5 s is greeted once: the greet line, and not again",
      not d1["greet"] and d2["greet"] and not d3["greet"] and [r[1]["tts_req"]["text"] for r in said] == ["สวัสดีครับ ยินดีต้อนรับครับ"],
      f"{d1['reason']} | {d2['reason']} | {d3['reason']} | {[r[1]['tts_req']['text'] for r in said]}")
lv = request("GET", "/api/assistant/live")[1].get("greet", {})
check("the page sees it: one greeting this hour, the nearest face 1.2 m away", lv.get("greeted_hour") == 1
      and (lv.get("nearest") or {}).get("distance_m") == 1.2, str(lv)[:200])
# with their clothes' colour, and a bow (Stable Stand only, at most every 10 min)
request("POST", "/api/assistant", {"greet_gesture": "bow"}, C)
said.clear()
other = Face((0.10, 0.30, 0.12, 0.18), distance_m=1.0, colour="น้ำเงิน")
t1 = t0 + 60
agent.speaking_until = 0.0                       # simulated time runs ahead of the clock the "still speaking" check reads
run(greet_once([other], t1))
d4 = run(greet_once([other], t1 + 1.5))
names = [r[0] for r in said]
bow = next((r[1] for r in said if r[0].endswith("SetMcPresetMotion")), None)
check("a visitor in a blue top: 'วันนี้เสื้อสีน้ำเงินดูดีมากเลยครับ', then the bow (motion 3001, area 11, not interrupting)",
      d4["greet"] and said and "เสื้อสีน้ำเงิน" in said[0][1]["tts_req"]["text"] and bow and bow["motion"] == {"value": 3001}
      and bow["area"] == {"value": 11} and bow["interrupt"] is False, f"{names} {said[0][1] if said else ''}")
check("a greeting waits behind other speech (doesn't cut it off), and the log doesn't say what the visitor wore",
      said and said[0][1]["tts_req"]["is_interrupted"] is False and not any("น้ำเงิน" in line for line in log.lines()),
      str(log.lines()[-4:]))
said.clear()
third = Face((0.75, 0.30, 0.12, 0.18), distance_m=1.0)
agent.speaking_until = 0.0
run(greet_once([third], t1 + 60))
d5 = run(greet_once([third], t1 + 61.5))
check("the next visitor a minute later is greeted, but no second bow within 10 min",
      d5["greet"] and not any(r[0].endswith("SetMcPresetMotion") for r in said)
      and "at most every" in request("GET", "/api/assistant/live")[1]["greet"]["gesture_note"], str([r[0] for r in said]))
with live.lock:
    live.mode = "LOCOMOTION_DEFAULT"
said.clear()
fourth = Face((0.40, 0.70, 0.12, 0.18), distance_m=1.0)
agent.speaking_until = 0.0
run(greet_once([fourth], t1 + 800))
run(greet_once([fourth], t1 + 801.5))
check("no bow outside Stable Stand (AimDK needs STAND_DEFAULT for preset motions)",
      not any(r[0].endswith("SetMcPresetMotion") for r in said)
      and "not Stable Stand" in request("GET", "/api/assistant/live")[1]["greet"]["gesture_note"], str([r[0] for r in said]))
with live.lock:
    live.mode = "STAND_DEFAULT"
request("POST", "/api/assistant", {"greet_gesture": "none"}, C)
srv.call_service = real_call
robot.bridge.frames.clear()
robot.bridge.ws = None
robot.rooms.remove("42", "Lab")

server.should_exit = True
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
