"""Offline test of teleop (x2console/teleop.py) against a fake Foxglove bridge - no robot, nothing walks:
- speed shaping (gentle start, instant stop, reversing through zero), caps, header stamps, answer codes;
- the bridge allow-list: SetMcInputSource only for the console's own input source;
- enable: refused without a walking-ready mode / live bridge / with a trip / in read-only, allowed while mapping;
  ADD then ENABLE (when ADD says it exists), one client channel with the robot's own message definition;
- driving: ~50 messages a second while commands come, capped and ramped, source = sdk_x2_console;
- dead man: zeros right after the commands stop, then silence; the remote taking over is reported;
- off by itself when the motion mode leaves walking-ready (DISABLE sent, channel withdrawn), or the bridge goes away;
- the HTTP routes: confirmation needed to enable, the console header needed, no driving while off.
Run: .venv\\Scripts\\python.exe tests\\test_teleop.py"""
import asyncio
import json
import math
import socket
import struct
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
import websockets  # noqa: E402

from x2console import cdr, config, rooms  # noqa: E402
from x2console.aimdk import ActivityLog, AimDK  # noqa: E402
from x2console.bridge import TELEOP_SOURCE, BridgeState, call_service, run_bridge  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402
from x2console.teleop import (ACCEL_LINEAR, ADD, DISABLE, ENABLE, GET_SOURCE, MAX_BACKWARD, MAX_FORWARD, MAX_TURN,  # noqa: E402
                              SET_SOURCE, TOPIC, Teleop, clamp_command, header_value, ramp, response_code, source_request)

RESULTS = []
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


# ------------------------------------------------------------------ helpers
check("speeding up is smoothed (ACCEL_LINEAR x 20 ms per step)", abs(ramp(0.0, 0.5, ACCEL_LINEAR, 0.02) - ACCEL_LINEAR * 0.02) < 1e-9)
check("slowing down and stopping are at once", ramp(0.4, 0.1, ACCEL_LINEAR, 0.02) == 0.1 and ramp(0.4, 0.0, ACCEL_LINEAR, 0.02) == 0.0)
check("reversing starts again from zero", abs(ramp(0.4, -0.2, ACCEL_LINEAR, 0.02) + ACCEL_LINEAR * 0.02) < 1e-9)
check("caps: the remote's LOW mode (0.8 forward, 1.0 back, 1.0 sideways and turning); NaN is zero", clamp_command(5, -5, 9) == (MAX_FORWARD, -1.0, MAX_TURN) and MAX_FORWARD == 0.8
      and clamp_command(-5, 0, -9)[0] == -MAX_BACKWARD and clamp_command(float("nan"), 0, 0)[0] == 0.0)
VEL = """MessageHeader header
string source
float64 forward_velocity
float64 lateral_velocity
float64 angular_velocity
================================================================================
MSG: aimdk_msgs/MessageHeader
builtin_interfaces/Time stamp"""
hv = header_value("aimdk_msgs/msg/McLocomotionVelocity", VEL, 1797800000.5)
check("the header's time stamp is filled from the robot's own definition", hv == {"stamp": {"sec": 1797800000, "nanosec": 500000000}}, str(hv))
check("answer codes: response.header.code (0 = success), other shapes None",
      response_code({"response": {"header": {"code": 0}}}) == 0 and response_code({"response": {"code": 7}}) == 7 and response_code({}) is None)
rq = source_request(ADD, 5.0)
check("the input source request: our name, priority 30, 1000 ms", rq["input_source"] == {"name": TELEOP_SOURCE, "priority": 30, "timeout": 1000}
      and rq["action"]["value"] == 1001)

# ------------------------------------------------------------------ a fake bridge with the robot's services
REQ_DEFS = """================================================================================
MSG: aimdk_msgs/CommonRequest
RequestHeader header
================================================================================
MSG: aimdk_msgs/RequestHeader
builtin_interfaces/Time stamp"""
RESP_DEFS = """================================================================================
MSG: aimdk_msgs/CommonTaskResponse
ResponseHeader header
================================================================================
MSG: aimdk_msgs/ResponseHeader
builtin_interfaces/Time stamp
int64 code
string msg"""
SRC_DEF = """================================================================================
MSG: aimdk_msgs/McInputSource
string name
int32 priority
int32 timeout"""
SET_REQ = "CommonRequest request\nMcInputAction action\nMcInputSource input_source\n" + REQ_DEFS + """
================================================================================
MSG: aimdk_msgs/McInputAction
int32 value
""" + SRC_DEF
SET_RESP = "CommonTaskResponse response\n" + RESP_DEFS
GET_REQ = "CommonRequest request\n" + REQ_DEFS
GET_RESP = "CommonTaskResponse response\nMcInputSource input_source\n" + RESP_DEFS + "\n" + SRC_DEF
SERVICES = {1: (SET_SOURCE, "aimdk_msgs/srv/SetMcInputSource", SET_REQ, SET_RESP),
            2: (GET_SOURCE, "aimdk_msgs/srv/GetCurrentInputSource", GET_REQ, GET_RESP)}
codec = {sid: (cdr.compile(t + "_Request", rq_), cdr.compile_encoder(t + "_Response", rs)) for sid, (_, t, rq_, rs) in SERVICES.items()}
vel_decode = cdr.compile("aimdk_msgs/msg/McLocomotionVelocity", VEL)
fake = {"calls": [], "msgs": [], "adv": [], "unadv": 0, "add_code": 1, "controller": TELEOP_SOURCE, "conns": 0, "kill": None}


async def fake_bridge(ws):
    fake["conns"] += 1
    await ws.send(json.dumps({"op": "serverInfo", "name": "fake", "capabilities": ["clientPublish", "services"],
                              "supportedEncodings": ["cdr"]}))
    await ws.send(json.dumps({"op": "advertise", "channels": [
        {"id": 9, "topic": TOPIC, "encoding": "cdr", "schemaName": "aimdk_msgs/msg/McLocomotionVelocity", "schema": VEL,
         "schemaEncoding": "ros2msg"},
        {"id": 10, "topic": "/aima/hal/joint/leg/state", "encoding": "cdr", "schemaName": "x/y", "schema": ""}]}))
    await ws.send(json.dumps({"op": "advertiseServices", "services": [
        {"id": sid, "name": n, "type": t, "requestSchema": rq_, "responseSchema": rs} for sid, (n, t, rq_, rs) in SERVICES.items()]}))
    fake["kill"] = ws
    try:
        async for m in ws:
            if isinstance(m, str):
                d = json.loads(m)
                if d["op"] == "advertise":
                    fake["adv"] += d["channels"]
                elif d["op"] == "unadvertise":
                    fake["unadv"] += 1
                continue
            if m[0] == 1:                                          # client message on its channel
                cid = struct.unpack_from("<I", m, 1)[0]
                fake["msgs"].append((time.time(), cid, vel_decode(m, 5)))
            elif m[0] == 2:                                        # service call
                sid, call_id, n = struct.unpack_from("<III", m, 1)
                req = codec[sid][0](m, 13 + n)
                fake["calls"].append((SERVICES[sid][0], req))
                if sid == 1:
                    code = fake["add_code"] if req["action"]["value"] == ADD else 0
                    body = codec[1][1]({"response": {"header": {"code": code}}})
                else:
                    body = codec[2][1]({"response": {"header": {"code": 0}}, "input_source": {"name": fake["controller"], "priority": 30}})
                await ws.send(bytes([3]) + struct.pack("<III", sid, call_id, 3) + b"cdr" + body)
    except websockets.ConnectionClosed:
        pass


class FakeLive:
    mode = "STAND_DEFAULT"

    def snapshot(self):
        return {"mode": self.mode}


class FakeNav:
    on = False

    def busy(self):
        return self.on


class FakeRobot:
    def __init__(self, bridge):
        self.bridge, self.live, self.trip = bridge, FakeLive(), None


def actions():
    return [r["action"]["value"] for n, r in fake["calls"] if n == SET_SOURCE]


async def main():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    url = f"ws://127.0.0.1:{port}"
    async with websockets.serve(fake_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"], max_size=None):
        bs = BridgeState()
        session = asyncio.create_task(run_bridge(bs, lambda: url))
        end = time.time() + 5
        while (bs.status != "live" or SET_SOURCE not in bs.services) and time.time() < end:
            bs.status = "live" if bs.ws is not None else bs.status      # no subscribed topic sends: live once connected
            await asyncio.sleep(0.05)

        # the allow-list guard: never another input source
        try:
            await call_service(bs, SET_SOURCE, {"action": {"value": DISABLE}, "input_source": {"name": "rc"}})
            refused = None
        except RuntimeError as exc:
            refused = str(exc)
        check("the console refuses to touch another input source (rc) - nothing sent", refused and "only registers its own" in refused
              and not fake["calls"], refused)

        cfg = {"bridge_url": url, "read_only": False}
        robot, nav = FakeRobot(bs), FakeNav()
        tp = Teleop(robot, cfg, nav=nav)
        for setup, word in ((lambda: setattr(robot.live, "mode", "PASSIVE_DEFAULT"), "PASSIVE_DEFAULT"),
                            (lambda: setattr(nav, "on", True), "trip"),
                            (lambda: cfg.update(read_only=True), "read-only")):
            robot.live.mode, nav.on, cfg["read_only"] = "STAND_DEFAULT", False, False
            setup()
            try:
                await tp.enable()
                msg = None
            except RuntimeError as exc:
                msg = str(exc)
            check(f"enable refused: {word}", msg and word in msg and tp.state == "off" and not fake["calls"], msg)
        robot.live.mode, nav.on, cfg["read_only"] = "LOCOMOTION_DEFAULT", False, False
        robot.mapping = True                                            # the robot is building a map: still allowed
        check("allowed while the robot builds a map (walking-ready mode, no trip)", tp.refusal() is None, str(tp.refusal()))

        st = await tp.enable()
        check("enable: ADD, then ENABLE because ADD said it exists", actions() == [ADD, ENABLE] and st["state"] == "on", str(actions()))
        await asyncio.sleep(0.2)                                        # let the fake bridge read the advertisement
        adv = fake["adv"][-1] if fake["adv"] else {}
        check("one client channel on the velocity topic with the robot's message type", adv.get("topic") == TOPIC
              and adv.get("schemaName") == "aimdk_msgs/msg/McLocomotionVelocity" and fake["conns"] == 2, str(adv))

        n0, t0 = len(fake["msgs"]), time.time()
        check("nothing is sent while nobody drives", (await asyncio.sleep(0.4)) is None and len(fake["msgs"]) == n0)
        while time.time() - t0 < 1.4:                                   # the page: a command every 50 ms while held
            tp.command(0.4, 0.0, 0.0)
            await asyncio.sleep(0.05)
        drive = [m for t, c, m in fake["msgs"][n0:]]
        rate = len(drive) / 1.0
        fv = [m["forward_velocity"] for m in drive]
        check("about 50 commands a second while driving", 40 <= rate <= 55, f"{len(drive)} in 1.0 s of driving")
        check("every command carries the console's source name and a time stamp", drive and all(m["source"] == TELEOP_SOURCE
              and m["header"]["stamp"]["sec"] > 1.7e9 for m in drive), str(drive[0] if drive else None))
        check("it starts smoothed and reaches 0.4 m/s", fv and fv[0] <= ACCEL_LINEAR * 0.05 and abs(fv[-1] - 0.4) < 1e-9
              and all(b - a <= ACCEL_LINEAR * 0.05 + 1e-9 for a, b in zip(fv, fv[1:])), f"first {fv[0]:.3f}, last {fv[-1]:.3f}")
        n1 = len(fake["msgs"])
        await asyncio.sleep(0.7)                                        # the operator let go
        tail = [m["forward_velocity"] for t, c, m in fake["msgs"][n1:]]
        n2 = len(fake["msgs"])
        await asyncio.sleep(0.5)
        check("let go: zeros at once (after the last command's 0.25 s), then nothing", tail and tail[-1] == 0.0
              and max(tail) <= 0.4 and len(fake["msgs"]) == n2, f"{len(tail)} tail messages, then {len(fake['msgs']) - n2}")

        t3 = time.time()
        while time.time() - t3 < 0.6:
            tp.command(5.0, 0.0, -9.0)                                  # far beyond the caps
            await asyncio.sleep(0.05)
        tp.stop()
        await asyncio.sleep(0.6)
        cap = [m for t, c, m in fake["msgs"][n2:]]
        check("capped: never over the forward and turning caps", cap and max(m["forward_velocity"] for m in cap) <= MAX_FORWARD + 1e-9
              and min(m["angular_velocity"] for m in cap) >= -MAX_TURN - 1e-9, f"{max(m['forward_velocity'] for m in cap):.3f}")
        fake["controller"] = "rc"
        await asyncio.sleep(1.3)
        check("the remote taking over is reported", tp.status()["controller"] == "rc", str(tp.status()["controller"]))

        n4, calls4 = len(fake["msgs"]), len(fake["calls"])
        robot.live.mode = "DAMPING_DEFAULT"                             # someone changed the mode on the remote
        await asyncio.sleep(0.8)
        set_after = [r["action"]["value"] for n, r in fake["calls"][calls4:] if n == SET_SOURCE]
        check("mode left walking-ready: off by itself, input source disabled, channel withdrawn", tp.state == "off"
              and "DAMPING_DEFAULT" in tp.reason and set_after == [DISABLE] and fake["unadv"] == 1, f"{tp.state} {tp.reason!r} {set_after}")
        check("... and it stopped with zeros", all(m["forward_velocity"] == 0.0 for t, c, m in fake["msgs"][n4:]))
        try:
            tp.command(0.3, 0, 0)
            driven = True
        except RuntimeError:
            driven = False
        check("no driving while off", not driven)

        robot.live.mode = "STAND_DEFAULT"
        fake["add_code"] = 0
        await tp.enable()
        check("enable again: ADD succeeds - no ENABLE needed", actions()[-1] == ADD and tp.state == "on", str(actions()[-3:]))
        await fake["kill"].close()                                      # the bridge goes away
        await asyncio.sleep(0.8)
        check("the bridge went away: off by itself", tp.state == "off", f"{tp.state} {tp.reason!r}")
        session.cancel()
        try:
            await session
        except asyncio.CancelledError:
            pass


asyncio.run(main())

# ------------------------------------------------------------------ the HTTP routes on the real app
tmp = Path(tempfile.mkdtemp())
cfg = dict(config.DEFAULTS, api_host="127.0.0.1", map_port=9, pnc_port=9, loc_state="127.0.0.1:9",
           mqtt="127.0.0.1:9", bridge_url="", read_only=False)
config.DATA_DIR, config.CONFIG_PATH = tmp, tmp / "config.json"
log = ActivityLog(tmp / "activity.log")
api = AimDK(cfg, log)
robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"))


class NoAsr:
    def info(self):
        return {"installed": False, "model": "", "downloaded": False, "loaded": False, "state": "off", "error": "", "device": ""}


from x2console.server import create_app  # noqa: E402

app = create_app(cfg, api, robot, log, background=False, asr=NoAsr())
with socket.socket() as sk:
    sk.bind(("127.0.0.1", 0))
    port = sk.getsockname()[1]
srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=srv.run, daemon=True).start()
for _ in range(100):
    if srv.started:
        break
    time.sleep(0.05)


def call(method, path, headers=None, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {},
                                 data=json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None))
    req.add_header("Content-Type", "application/json")
    try:
        with NO_PROXY.open(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, st = call("GET", "/api/teleop")
check("GET /api/teleop: off, and says why it can't be enabled", code == 200 and st.get("state") == "off"
      and "bridge" in (st.get("can_enable") or ""), f"{code} {st.get('can_enable')}")
code, r = call("POST", "/api/teleop/enable", {"X-X2-Console": "1"})
check("enable without the operator's confirmation: refused", code == 403, f"{code} {r.get('error')}")
code, r = call("POST", "/api/teleop/enable", {"X-X2-Confirm": "yes"})
check("enable without the console's header (another site): refused", code == 403, f"{code} {r.get('error')}")
code, r = call("POST", "/api/teleop/enable", {"X-X2-Console": "1", "X-X2-Confirm": "yes"})
check("enable with no live bridge: refused with the reason", code == 409 and "bridge" in r.get("error", ""), f"{code} {r.get('error')}")
code, r = call("POST", "/api/teleop/cmd", {"X-X2-Console": "1"}, {"vx": 0.3})
check("drive commands while off: refused", code == 409, f"{code} {r.get('error')}")
srv.should_exit = True

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
