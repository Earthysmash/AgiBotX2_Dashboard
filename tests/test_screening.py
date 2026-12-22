"""Visitor screening: tiers, people and the things on them, red alerts from the D1, and the API. No camera, no robot and
no model: the model's boxes are given directly (Det) and the D1 server is a stand-in. If the trained model is present
(data/models/screening/screening.onnx) it is also loaded and run once on a blank picture.
Run: .venv\\Scripts\\python.exe tests\\test_screening.py"""
import io
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402
import uvicorn  # noqa: E402

from x2console import config, rooms  # noqa: E402
from x2console import screening as sc  # noqa: E402
from x2console.aimdk import ActivityLog, AimDK  # noqa: E402
from x2console.bridge import BridgeState  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402
from x2console.screening import (Det, RedWatch, Screening, TierEngine, check_rules, default_rules, jpegs_in,  # noqa: E402
                                 owner_of, tier_of)

RESULTS = []
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, extra=""):
    cond = bool(cond)
    RESULTS.append(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


# --------------------------------------------------------------------------------------------------------- the rules
R = default_rules()
check("nobody wears anything -> green", tier_of([], R) == "green")
check("sunglasses -> yellow", tier_of(["sunglasses"], R) == "yellow")
check("clear glasses -> green", tier_of(["glasses"], R) == "green")
check("a hat + sunglasses -> yellow (a hat hides no face)", tier_of(["hat", "sunglasses"], R) == "yellow")
check("a helmet + a face mask -> orange (two things hide the face)", tier_of(["helmet", "face_mask"], R) == "orange")
check("sunglasses + a face mask -> orange", tier_of(["sunglasses", "face_mask"], R) == "orange")
check("a balaclava alone -> orange", tier_of(["balaclava"], R) == "orange")
r2 = check_rules({"items": {"balaclava": {"tier": "red"}}, "combo": 0})
check("the operator can make a balaclava red", tier_of(["balaclava"], r2) == "red")
check("combo 0 turns the face-hiding rule off", tier_of(["helmet", "face_mask"], r2) == "yellow")
check("rules keep the defaults for items not sent", r2["items"]["hat"]["tier"] == "yellow")
for bad in ({"items": {"bomb": {"tier": "red"}}}, {"items": {"hat": {"tier": "purple"}}}, {"combo": 9},
            {"confirm": 6, "window": 5}, {"scores": {"hat": 2}}, {"scores": {"laser": 0.5}}, {"hold_s": -1}, []):
    try:
        check_rules(bad)
        refused = False
    except ValueError:
        refused = True
    check(f"bad rules refused: {bad}", refused)

# ----------------------------------------------------------------------------------- whose head is a thing on
P1 = sc.Person(1, (100, 100, 200, 400), 0.9, 0, 0)
P2 = sc.Person(2, (300, 120, 400, 420), 0.9, 0, 0)
check("sunglasses on a head go to that person", owner_of((130, 130, 170, 145), [P1, P2]) is P1)
check("a mask on the second person goes to them", owner_of((330, 160, 370, 190), [P1, P2]) is P2)
check("a thing at someone's feet belongs to nobody", owner_of((130, 380, 170, 398), [P1, P2]) is None)
check("a thing far from everyone belongs to nobody", owner_of((600, 130, 640, 150), [P1, P2]) is None)

# ----------------------------------------------------------------------------------------- tiers over frames
eng = TierEngine(default_rules())
person = Det("person", 0.9, (100, 100, 200, 400))
sung = Det("sunglasses", 0.8, (130, 130, 170, 145))
mask = Det("face_mask", 0.8, (135, 150, 165, 175))
t = 100.0
rises = []
for _ in range(2):
    t += 0.2
    people, loose, r = eng.step([person, sung], t)
    rises += r
check("seen twice: not yet (3 of the last 5 looks)", people[0].tier == "green" and not rises)
t += 0.2
people, loose, r = eng.step([person, sung], t)
check("third look: yellow, one rise", people[0].tier == "yellow" and len(r) == 1 and r[0][1] == "yellow")
pid = people[0].id
t += 0.2
people, loose, r = eng.step([Det("person", 0.9, (105, 102, 205, 402)), sung], t)
check("the same person a little further: same id, no new rise", people[0].id == pid and not r)
t += 0.2
people, _, _ = eng.step([person], t)
check("one look without the sunglasses keeps the tier (hold)", people[0].tier == "yellow")
rises = []
for _ in range(3):
    t += 0.2
    people, _, r = eng.step([person, sung, mask], t)
    rises += r
check("sunglasses + mask -> orange, one more rise", people[0].tier == "orange" and [x[1] for x in rises] == ["orange"])
for _ in range(30):                                   # 6 s without anything on: back to green, no event for going down
    t += 0.2
    people, _, r = eng.step([person], t)
    check_down = r
check("things gone longer than hold_s: back to green", people[0].tier == "green" and not check_down)
t += 0.2
people, loose, r = eng.step([person, Det("sunglasses", 0.2, (130, 130, 170, 145))], t)
check("a low-score thing is ignored", not loose and people[0].tier == "green")
people, loose, r = eng.step([person, Det("helmet", 0.9, (130, 330, 170, 370))], t + 0.2)
check("a helmet carried at someone's side (on the body, not the head) is loose, not worn",
      len(loose) == 1 and loose[0].cls == "helmet" and len(people) == 1)
close = TierEngine(default_rules())
face_mask_only = Det("face_mask", 0.8, (300, 200, 380, 260))       # a close-up: the face, no person box
for k in range(3):
    people, loose, r = close.step([face_mask_only], 50 + k * 0.2)
check("a close-up face with a mask and no person box still gets a person (yellow)",
      len(people) == 1 and people[0].tier == "yellow" and not loose and people[0].implied == "head")
people, _, _ = close.step([Det("face_mask", 0.8, (300, 200, 380, 260)), Det("sunglasses", 0.8, (305, 180, 375, 200))], 51)
check("two things on one face imply one person, not two", len(people) == 1)
people, _, _ = eng.step([person, Det("person", 0.9, (400, 100, 500, 400))], t + 0.4)
check("a second person gets a new id", len({p.id for p in people}) == 2)
people, _, _ = eng.step([Det("person", 0.9, (400, 100, 500, 400))], t + 3.0)
people, _, _ = eng.step([person], t + 3.2)
check("someone gone longer than lost_s comes back as a new person", people[0].id not in (pid,))

# --------------------------------------------------------------------- guns and knives (the console's weapon model)
arm = TierEngine(default_rules())
body = Det("person", 0.9, (100, 100, 200, 400))
knife_in_hand = Det("knife", 0.8, (180, 250, 230, 270))          # at the hand, outside the head region
rises = []
for k in range(3):
    people, loose, r = arm.step([body, knife_in_hand], 200 + k * 0.2)
    rises += r
check("a knife in someone's hand makes that person red (after 3 looks)",
      len(people) == 1 and people[0].tier == "red" and [x[1] for x in rises] == ["red"] and "knife" in arm.present(people[0], 200.4))
check("default red scores: gun 0.65 (the D1's), knife 0.45 (the console's weapon model)",
      default_rules()["scores"]["gun"] == 0.65 and default_rules()["scores"]["knife"] == 0.45)
weak = TierEngine(default_rules())
for k in range(4):
    people, loose, r = weak.step([body, Det("knife", 0.4, (180, 250, 230, 270))], 300 + k * 0.2)
check("a knife below its red score (0.45) is ignored", people[0].tier == "green")
mid = TierEngine(default_rules())
for k in range(4):
    people, loose, r = mid.step([body, Det("knife", 0.5, (180, 250, 230, 270)), Det("gun", 0.5, (100, 300, 140, 330))],
                                350 + k * 0.2)
check("a knife at 0.5 rings red, a gun at 0.5 does not (gun needs 0.65)",
      people[0].tier == "red" and "knife" in mid.present(people[0], 350.6)
      and "gun" not in mid.present(people[0], 350.6))
lone = TierEngine(default_rules())
for k in range(3):
    people, loose, r = lone.step([Det("gun", 0.9, (500, 300, 560, 340))], 400 + k * 0.2)
check("a gun with nobody around it still shows red in a box of its own",
      len(people) == 1 and people[0].tier == "red" and "gun" in lone.present(people[0], 400.4))
check("...that box is marked as made up for a weapon, and is drawn at the gun itself",
      people[0].implied == "weapon"
      and all(abs(a - b) < 0.5 for a, b in zip(sc.weapon_box_of(people[0].box), (500, 300, 560, 340))),
      f"{people[0].implied} {sc.weapon_box_of(people[0].box)}")
phone = TierEngine(default_rules())
for k in range(4):
    people, loose, r = phone.step([body, Det("phone", 0.95, (180, 250, 210, 290))], 500 + k * 0.2)
check("a phone is never a weapon (not on the list at all)", people[0].tier == "green" and not loose)

# ------------------------------------------------------------------------------------------ MJPEG parsing
import cv2  # noqa: E402

jpg1 = cv2.imencode(".jpg", np.full((40, 60, 3), 30, np.uint8))[1].tobytes()
jpg2 = cv2.imencode(".jpg", np.full((50, 70, 3), 200, np.uint8))[1].tobytes()
stream = b"".join(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + j + b"\r\n" for j in (jpg1, jpg2))
chunks = [stream[i:i + 37] for i in range(0, len(stream), 37)]
got = list(jpegs_in(iter(chunks)))
check("MJPEG stream cut into its pictures (any chunk size)", got == [jpg1, jpg2], f"{len(got)} pictures")


# ------------------------------------------------------------------------------------- red alerts from the D1
class FakeD1:
    def __init__(self):
        self.up, self.events, self.reviews = True, [], []

    def reachable(self):
        return self.up

    def base(self):
        return "http://127.0.0.1:9"

    def relay(self, method, path, body=None, timeout=3):
        if method == "GET" and path == "/api/events":
            return 200, {"events": [dict(e) for e in reversed(self.events)]}
        if method == "POST" and path.endswith("/review"):
            self.reviews.append((path, body))
            for e in self.events:
                if path == f"/api/events/{e['id']}/review":
                    e["review"] = body["verdict"]
            return 200, {}
        return 404, {}


def d1_event(tier, label, when, review="pending"):
    import uuid
    return {"id": uuid.uuid4().hex, "tier": tier, "label": label, "reason": "Weapon-like object", "time": iso(when),
            "confidence": 0.8, "review": review, "track_id": 1}


fake = FakeD1()
tmp = Path(tempfile.mkdtemp())
svc = Screening(dict(config.DEFAULTS), fake, tmp / "screening", model_path=tmp / "none.onnx")
svc.redwatch.since = time.time()
old = d1_event("red", "gun", time.time() - 600)
fake.events.append(old)
svc.poll_red()
check("a red event from before the console started is not an alert", not svc.brief()["alerts"])
fake.events.append(d1_event("orange", "covered_face", time.time()))
svc.poll_red()
check("a new orange event is not a red alert", not svc.brief()["alerts"])
knife = d1_event("red", "knife", time.time())
fake.events.append(knife)
svc.poll_red()
alerts = svc.brief()["alerts"]
check("a new red event becomes an alert", len(alerts) == 1 and alerts[0]["label"] == "knife" and alerts[0]["source"] == "d1")
svc.poll_red()
check("polling again does not repeat it", len(svc.brief()["alerts"]) == 1)
fake.up = False
check("D1 server gone: polling says so, alert stays", svc.poll_red() is False and len(svc.brief()["alerts"]) == 1)
fake.up = True
a = svc.ack(knife["id"], "false_alarm")
check("answering with a verdict sends it to the D1 as its review",
      a["acked"] and fake.reviews and fake.reviews[-1][1] == {"verdict": "false_alarm"})
check("an answered alert stops ringing", not svc.brief()["alerts"])
gun = d1_event("red", "gun", time.time())
fake.events.append(gun)
svc.poll_red()
gun["review"] = "confirmed"                           # reviewed in the D1's own panel
svc.poll_red()
check("a red event reviewed in the D1 panel stops ringing here", not svc.brief()["alerts"])
reviewed = d1_event("red", "gun", time.time(), review="false_alarm")
fake.events.append(reviewed)
svc.poll_red()
check("a red event already reviewed when first seen never rings", not svc.brief()["alerts"])
for bad in (("nope", None), (knife["id"], "maybe")):
    try:
        svc.ack(*bad)
        refused = False
    except (KeyError, ValueError):
        refused = True
    check(f"bad answer refused: {bad}", refused)

# --------------------------------------------------------------------- analysed frames: events, snapshots, red
frame = np.full((480, 640, 3), 90, np.uint8)
now = time.time()
new = []
for k in range(4):
    new += svc.analyse_frame(frame, [person, sung, mask], now + k * 0.2)
check("a person rising to orange makes one event", [e["tier"] for e in new] == ["orange"], str([e["tier"] for e in new]))
snap = svc.snapshot_path(new[0]["id"]) if new else None
check("the event has a snapshot picture", snap is not None and snap.stat().st_size > 1000)
check("orange events wait for a review", new and new[0]["review"] == "pending")
check("the event lists what was worn", new and new[0]["items"] == ["face_mask", "sunglasses"])
s = svc.snapshot()
check("snapshot shows the person now (tier, items, boxes)", s["people"] and s["people"][0]["tier"] == "orange"
      and set(s["people"][0]["item_boxes"]) == {"face_mask", "sunglasses"})
check("the annotated view is ready", svc.view_jpeg()[1][:2] == b"\xff\xd8")
# a gun close to the camera: its holder box reaches past the picture, yet the red tag must still be on it
big = sc.Person(id=99, box=(-150.0, -130.0, 790.0, 610.0), score=0.9, first=now, last=now, tier="red")
from PIL import Image  # noqa: E402
view = np.asarray(Image.open(io.BytesIO(svc.draw(frame, [big], [], {99: ["gun"]}))).convert("RGB"))
tag = view[8:30, 8:60].reshape(-1, 3).astype(int)                 # RGB, just inside the top-left corner
red_px = ((abs(tag[:, 0] - 252) < 25) & (abs(tag[:, 1] - 165) < 25) & (abs(tag[:, 2] - 165) < 25)).sum()
check("a box reaching past the picture keeps its red tag on the picture", red_px > 200, f"{red_px} pastel-red pixels")
# two boxes from the same corner: the red tag keeps the corner, the green one moves along instead of hiding under it
calm = sc.Person(id=98, box=(0.0, 0.0, 300.0, 470.0), score=0.9, first=now, last=now, tier="green")
view = np.asarray(Image.open(io.BytesIO(svc.draw(frame, [calm, big], [], {98: [], 99: ["gun"]}))).convert("RGB"))
row = view[12:34].reshape(-1, 3).astype(int)                       # the strip where the tags sit
green_px = ((abs(row[:, 0] - 134) < 25) & (abs(row[:, 1] - 239) < 25) & (abs(row[:, 2] - 172) < 25)).sum()
red_px = ((abs(row[:, 0] - 252) < 25) & (abs(row[:, 1] - 165) < 25) & (abs(row[:, 2] - 165) < 25)).sum()
check("two tags at one corner are both readable (side by side)", green_px > 300 and red_px > 300,
      f"green {green_px}, red {red_px}")
# the drawing is smooth: a box edge has in-between shades, not just box colour and background
edge = np.asarray(Image.open(io.BytesIO(svc.draw(frame, [calm], [], {98: []}))).convert("RGB"))[100:400, 290:312]
check("box edges are smoothed (many shades across the edge)", len({tuple(px) for px in edge.reshape(-1, 3)}) > 12)
lines = (tmp / "screening" / "events.jsonl").read_text(encoding="utf-8").splitlines()
check("events are kept on disk", len(lines) == 1)
e = svc.review(new[0]["id"], "confirmed")
check("an event can be reviewed", e["review"] == "confirmed")
svc2 = Screening(dict(config.DEFAULTS), fake, tmp / "screening", model_path=tmp / "none.onnx")
check("events (with their review) come back after a restart", svc2.events and svc2.events[-1]["review"] == "confirmed")
svc.set_rules({"items": {"balaclava": {"tier": "red"}}})
check("rules are saved", json.loads((tmp / "screening" / "rules.json").read_text())["items"]["balaclava"]["tier"] == "red")
bala = Det("balaclava", 0.9, (420, 110, 480, 190))
p3 = Det("person", 0.9, (400, 100, 500, 420))
for k in range(4):
    svc.analyse_frame(frame, [p3, bala], now + 5 + k * 0.2)
alerts = svc.brief()["alerts"]
check("a thing set to red makes a red alert from screening", alerts and alerts[-1]["source"] == "screening"
      and "balaclava" in alerts[-1]["label"])
# where red comes from: the D1's events, or the console's own weapon model
class FakeWeapons:
    name = "weapons.onnx (gun, knife, phone)"

    def detect(self, frame):
        return []


wsvc = Screening(dict(config.DEFAULTS), fake, tmp / "screening_w", model_path=tmp / "none.onnx",
                 weapons=FakeWeapons(), weapons_path=tmp / "weapons.onnx")
wsvc.stop_evt = threading.Event()                    # as if running (no camera threads in this test)
check("auto: with the console's weapon model running, red comes from it, not the D1",
      wsvc.red_from_console() and not wsvc.red_from_d1() and wsvc.snapshot()["red_now"] == "console")
wsvc.redwatch.since = time.time() - 5
wsvc.poll_red()
fake.events.append(d1_event("red", "gun", time.time()))
wsvc.poll_red()
check("auto: a D1 red event is then not rung twice", not wsvc.brief()["alerts"])
for k in range(3):
    wsvc.analyse_frame(frame, [body, knife_in_hand], time.time() + k * 0.2)
a = wsvc.brief()["alerts"]
check("auto: the console's own knife rings red (source screening, label knife)",
      len(a) == 1 and a[0]["source"] == "screening" and a[0]["label"] == "knife")
wsvc.cfg["screening_red_source"] = "d1"
check("d1: red comes only from the D1's events", wsvc.red_from_d1() and not wsvc.red_from_console())
before = len(wsvc.brief()["alerts"])
person2, knife2 = Det("person", 0.9, (400, 100, 500, 400)), Det("knife", 0.8, (480, 250, 530, 270))
for k in range(3):
    wsvc.analyse_frame(frame, [person2, knife2], time.time() + 5 + k * 0.2)
check("d1: a console weapon does not ring", len(wsvc.brief()["alerts"]) == before)
fake.events.append(d1_event("red", "knife", time.time()))
wsvc.poll_red()
check("d1: the D1's red events ring", len(wsvc.brief()["alerts"]) == before + 1)
wsvc.cfg["screening_red_source"] = "auto"
wsvc.stop_evt = None
check("auto with screening off: red falls back to the D1", wsvc.red_from_d1())

try:
    svc.start()
    started = True
except FileNotFoundError as exc:
    started = False
    check("start without the model says how to build it", "tools\\screening" in str(exc))
check("start refused without the model file", not started and svc.snapshot()["status"] == "error")

# ----------------------------------------------------------------------------------------------- the API
cfg = dict(config.DEFAULTS, api_host="127.0.0.1", map_port=9, pnc_port=9, loc_state="127.0.0.1:9", mqtt="127.0.0.1:9",
           bridge_url="", read_only=False)
config.DATA_DIR = tmp
config.CONFIG_PATH = tmp / "config.json"
log = ActivityLog(tmp / "activity.log")
api = AimDK(cfg, log)
robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"))
from x2console.server import create_app  # noqa: E402

app_svc = Screening(cfg, fake, tmp / "screening_api", model_path=tmp / "none.onnx")
APP = create_app(cfg, api, robot, log, background=False, screening=app_svc)
with socket.socket() as so:
    so.bind(("127.0.0.1", 0))
    port = so.getsockname()[1]
server = uvicorn.Server(uvicorn.Config(APP, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)
BASE = f"http://127.0.0.1:{port}"
C = {"X-X2-Console": "1"}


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


st, s = request("GET", "/api/screening")
check("GET /api/screening answers", st == 200 and s["status"] == "off" and "rules" in s and not s["model_found"])
st, s = request("GET", "/api/state")
check("/api/state carries the screening brief", st == 200 and set(s["screening"]) >= {"alerts", "now", "on"})
st, s = request("POST", "/api/screening/rules", {"items": {"hat": {"tier": "orange"}}})
check("POST without the console header refused", st == 403)
st, s = request("POST", "/api/screening/rules", {"items": {"hat": {"tier": "orange"}}}, C)
check("rules saved through the API", st == 200 and s["rules"]["items"]["hat"]["tier"] == "orange")
st, s = request("POST", "/api/screening/rules", {"items": {"hat": {"tier": "black"}}}, C)
check("bad rules: 400 with the reason", st == 400 and "tier" in s.get("error", ""))
st, s = request("POST", "/api/screening/start", {}, C)
check("start without a model: 409 that says how to build it", st == 409 and "tools" in s.get("error", ""), str(s)[:120])
st, s = request("POST", "/api/screening/start", {"source": "C:\\nowhere\\x.exe"}, C)
check("a source that is not a camera or video is refused", st == 400)
st, s = request("POST", "/api/screening/alerts/0123/ack", {}, C)
check("answering an unknown alert: 404", st == 404)
red = d1_event("red", "knife", time.time() + 1)
fake.events.append(red)
app_svc.redwatch.since = time.time() - 5
app_svc.poll_red()
st, s = request("GET", "/api/state")
ids = [a["id"] for a in s["screening"]["alerts"]]
check("a new red D1 event shows in /api/state", red["id"] in ids)
st, s = request("POST", f"/api/screening/alerts/{red['id']}/ack", {"verdict": "confirmed"}, C)
check("answering it through the API reviews it on the D1", st == 200 and fake.reviews[-1][1] == {"verdict": "confirmed"})
st, s = request("GET", "/api/state")
check("then it is gone from /api/state", red["id"] not in [a["id"] for a in s["screening"]["alerts"]])
st, s = request("GET", "/api/screening/events/zz.jpg")
check("a bad snapshot name is 404", st == 404)
st, s = request("POST", "/api/screening/stop", {}, C)
check("stop answers", st == 200 and not cfg["screening_on"])
st, s = request("POST", "/api/screening/red-source", {"red_source": "both"}, C)
check("red source saved", st == 200 and cfg["screening_red_source"] == "both")
st, s = request("POST", "/api/screening/red-source", {"red_source": "anything"}, C)
check("a bad red source is refused", st == 400)

# ----------------------------------------------------------------- the trained model, when it is on this PC
MODEL = ROOT / "data" / "models" / "screening" / "screening.onnx"
if MODEL.is_file():
    det = sc.OnnxDetector(MODEL, threads=2)
    check("the trained model loads (names from its metadata)", set(det.names.values()) >= {"person", "sunglasses", "face_mask"},
          str(det.names))
    out = det.detect(np.full((480, 640, 3), 127, np.uint8))
    check("a blank picture gives nothing sure", all(d.score < 0.5 for d in out), str(out[:3]))
else:
    print("SKIP: no trained model at", MODEL)
WEAPONS_MODEL = MODEL.with_name("weapons.onnx")
if WEAPONS_MODEL.is_file():
    wdet = sc.OnnxDetector(WEAPONS_MODEL, threads=2)
    check("the weapon model loads (gun, knife, phone)", set(wdet.names.values()) == {"gun", "knife", "phone"}, str(wdet.names))
    out = wdet.detect(np.full((480, 640, 3), 127, np.uint8))
    red_at = default_rules()["scores"]
    check("a blank picture: no gun or knife at its red score",
          all(d.score < red_at[d.cls] for d in out if d.cls in ("gun", "knife")), str(out[:3]))
    live = Screening(dict(config.DEFAULTS), None, tmp / "screening_live", model_path=MODEL)
    check("a console with the weapon model file offers it as the red source", live.red_from_console()
          and live.snapshot()["weapons_model"] == "weapons.onnx")
else:
    print("SKIP: no weapon model at", WEAPONS_MODEL)

server.should_exit = True
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
