"""Drive the X2 from this PC: the Teleop page, and the Mapping page while the robot builds a map.

AimDK's documented walking interface (x2-aimdk.agibot.com, Interface > Control > Locomotion / MC control, read
2026-12-20):
- /aima/mc/locomotion/velocity (aimdk_msgs/McLocomotionVelocity: header, source, forward_velocity m/s (+ ahead),
  lateral_velocity m/s (+ left), angular_velocity rad/s (+ counter-clockwise)); recommended 50 Hz, BEST_EFFORT.
  Open-loop velocity control: no obstacle avoidance - the operator watches the robot.
- Only a registered, enabled input source is obeyed: SetMcInputSource ADD (1001: name, priority, timeout ms), or ENABLE
  (2001) when it exists already; DISABLE (2002) when done. Priority 30, in the SDK's default 20-39: the remote
  controller (80), AgiBot's app (60), its interaction (50) and its own navigation (40) all take over from this console.
- The robot zeroes the command 200 ms after the last one, and goes back to stable stand after 2 s.
The message layout comes from the bridge's own advertisement of the topic (the robot's message definition), so only
the field names above are assumed.

Safety here:
- Enable needs the operator's confirmation, the bridge live and started with the robot's message types, a
  walking-ready motion mode (STAND_DEFAULT / LOCOMOTION_DEFAULT - this console never switches modes), no trip or tour
  running and read-only mode off. It is allowed while the robot builds a map: the operator drives the mapping walk.
- Dead man: the page sends the drive command ~20 times a second only while a key, button or stick is held. Without a
  fresh one for HOLD_S, zeros are sent for STOP_TAIL_S, then nothing (the robot also stops itself 0.2 s later).
- Speeds are capped at the remote's own LOW-mode limits (MAX_*), smoothed when speeding up (ACCEL_*), stop at once.
- Off again by itself when a trip starts, the bridge drops, the mode leaves walking-ready, read-only turns on, or after
  IDLE_OFF_S without driving.
"""
import asyncio
import json
import math
import struct
import time

from . import cdr
from .bridge import TELEOP_SOURCE, call_service

TOPIC = "/aima/mc/locomotion/velocity"
SET_SOURCE = "/aimdk_5Fmsgs/srv/SetMcInputSource"
GET_SOURCE = "/aimdk_5Fmsgs/srv/GetCurrentInputSource"
ADD, MODIFY, DELETE, ENABLE, DISABLE = 1001, 1002, 1003, 2001, 2002
PRIORITY, SOURCE_TIMEOUT_MS = 30, 1000
WALK_MODES = ("STAND_DEFAULT", "LOCOMOTION_DEFAULT")
RATE_HZ = 50
HOLD_S = 0.25                  # a drive command is good this long (the page sends one every 50 ms while held)
STOP_TAIL_S = 0.3              # zeros sent this long after the last drive command, then nothing
# the remote's own limits in the robot's default LOW speed mode (AimDK docs): forward 0.8, back 1.0, sideways and turning 1.0
MAX_FORWARD, MAX_BACKWARD, MAX_LATERAL, MAX_TURN = 0.8, 1.0, 1.0, 1.0   # m/s, m/s, m/s, rad/s
# speeding up: only smoothed (the robot's own controller shapes the walk, as with the remote); stopping is at once
ACCEL_LINEAR, ACCEL_TURN = 2.0, 4.0                                      # m/s², rad/s²
IDLE_OFF_S = 180.0             # switched off after this long without driving
WHO_EVERY_S = 1.0              # ask the robot which input source is in control this often while on


def ramp(cur, tgt, accel, dt):
    """Next sent value: slowing down or stopping at once; speeding up (or reversing, from 0) by accel * dt at most."""
    if tgt == 0.0 or cur * tgt < 0:
        return 0.0 if tgt == 0.0 else max(-accel * dt, min(accel * dt, tgt))
    if abs(tgt) <= abs(cur):
        return tgt
    return cur + math.copysign(min(abs(tgt) - abs(cur), accel * dt), tgt)


def clamp_command(vx, vy, wz):
    """Operator command -> within this console's caps (and finite)."""
    def c(v, lo, hi):
        v = float(v)
        return 0.0 if not math.isfinite(v) else max(lo, min(hi, v))
    return c(vx, -MAX_BACKWARD, MAX_FORWARD), c(vy, -MAX_LATERAL, MAX_LATERAL), c(wz, -MAX_TURN, MAX_TURN)


def _now_stamp(t):
    return {"sec": int(t), "nanosec": int((t % 1.0) * 1e9)}


def header_value(root, schema, t, field="header"):
    """A value for the message's header field with every time stamp in it set to t: builtin_interfaces/Time as
    {sec, nanosec}, (u)int64 fields named like a stamp/time as nanoseconds. The robot's MessageHeader layout comes from
    the bridge; whatever else it holds stays zero."""
    try:
        root_n, defs = cdr.parse_schema(root, schema)
    except ValueError:
        return {}

    def fill(name, depth):
        fields = defs.get(name) or cdr.BUILTIN.get(name) or []
        if name == "builtin_interfaces/Time":
            return _now_stamp(t)
        out = {}
        for fname, typ, arr, _ in fields:
            if arr or depth > 3:
                continue
            if cdr._is_prim(typ):
                if typ in ("int64", "uint64") and any(k in fname.lower() for k in ("stamp", "time")):
                    out[fname] = int(t * 1e9)
                continue
            try:
                sub = cdr._resolve(defs, typ, name.split("/")[0])
            except ValueError:
                continue
            out[fname] = fill(sub, depth + 1)
        return out

    for fname, typ, arr, _ in defs.get(root_n, []):
        if fname == field and not arr and not cdr._is_prim(typ):
            try:
                return fill(cdr._resolve(defs, typ, root_n.split("/")[0]), 0)
            except ValueError:
                return {}
    return {}


def source_request(action, t=None):
    t = time.time() if t is None else t
    return {"request": {"header": {"stamp": _now_stamp(t)}}, "action": {"value": action},
            "input_source": {"name": TELEOP_SOURCE, "priority": PRIORITY, "timeout": SOURCE_TIMEOUT_MS}}


def response_code(resp):
    """The robot's answer code (0 = success: response.header.code), or None when the answer has another shape."""
    r = (resp or {}).get("response") or {}
    h = r.get("header") if isinstance(r.get("header"), dict) else {}
    code = h.get("code", r.get("code"))
    return int(code) if isinstance(code, (int, float)) else None


class BridgePublisher:
    """A websocket of its own to the bridge: reads the topic's message definition from the bridge's advertisement,
    advertises one client channel for it, and sends CDR messages."""

    def __init__(self, url):
        self.url, self.ws, self.reader, self.encode, self.schema = url, None, None, None, None

    async def open(self):
        import websockets
        self.ws = await websockets.connect(self.url, subprotocols=["foxglove.websocket.v1"], max_size=None,
                                           open_timeout=5, ping_interval=10, ping_timeout=10)
        info, chan, end = None, None, time.time() + 5
        while (info is None or chan is None) and time.time() < end:
            try:
                m = await asyncio.wait_for(self.ws.recv(), timeout=max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            if isinstance(m, str):
                d = json.loads(m)
                if d.get("op") == "serverInfo":
                    info = d
                elif d.get("op") == "advertise":
                    chan = next((c for c in d.get("channels", []) if c.get("topic") == TOPIC and c.get("encoding") == "cdr"), chan)
        if info is None:
            raise RuntimeError("the bridge did not introduce itself")
        if "clientPublish" not in (info.get("capabilities") or []):
            raise RuntimeError("the bridge does not allow sending (clientPublish is off)")
        if chan is None:
            raise RuntimeError(f"the bridge does not offer {TOPIC} - start it with the robot's message types "
                               "(Sensors page shows the command)")
        self.schema = (chan["schemaName"], chan.get("schema", ""), chan.get("schemaEncoding", "ros2msg"))
        self.encode = cdr.compile_encoder(*self.schema)
        await self.ws.send(json.dumps({"op": "advertise", "channels": [
            {"id": 1, "topic": TOPIC, "encoding": "cdr", "schemaName": chan["schemaName"]}]}))
        self.reader = asyncio.create_task(self._drain())

    async def _drain(self):                                   # the bridge keeps talking: read and drop it
        try:
            async for _ in self.ws:
                pass
        except Exception:  # noqa: BLE001 - the connection ended
            pass

    @property
    def alive(self):
        return self.ws is not None and self.reader is not None and not self.reader.done()

    async def send(self, vx, vy, wz):
        t = time.time()
        msg = {"header": header_value(self.schema[0], self.schema[1], t), "source": TELEOP_SOURCE,
               "forward_velocity": float(vx), "lateral_velocity": float(vy), "angular_velocity": float(wz)}
        await self.ws.send(bytes([1]) + struct.pack("<I", 1) + self.encode(msg))

    async def close(self):
        if self.ws is None:
            return
        try:
            await self.ws.send(json.dumps({"op": "unadvertise", "channelIds": [1]}))
        except Exception:  # noqa: BLE001 - closing anyway
            pass
        try:
            await self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        if self.reader:
            self.reader.cancel()


class Teleop:
    """The console's drive-by-wire. publisher_factory(url) -> object with open/send/close/alive (BridgePublisher);
    register=False skips the robot's input-source services (the offline demo)."""

    def __init__(self, robot, cfg, nav=None, log=None, publisher_factory=None, register=True):
        self.robot, self.cfg, self.nav, self.log = robot, cfg, nav, log
        self.make_publisher = publisher_factory or BridgePublisher
        self.register = register
        self.state, self.reason = "off", ""           # off | enabling | on | disabling; why it is off
        self.pub, self.task, self.lock = None, None, None
        self.target, self.target_at = (0.0, 0.0, 0.0), 0.0
        self.out, self.stop_until = (0.0, 0.0, 0.0), 0.0
        self.sent, self.last_sent_at, self.enabled_at, self.last_drive_at = 0, None, None, 0.0
        self.controller, self.controller_at, self.errors = None, None, 0

    # --------------------------------------------------------------- checks
    def _mode(self):
        try:
            return self.robot.live.snapshot().get("mode") or ""
        except Exception:  # noqa: BLE001 - no live state yet
            return ""

    def _trip_running(self):
        trip = getattr(self.robot, "trip", None)
        return bool(trip and not trip.get("ended")) or bool(self.nav and self.nav.busy())

    def refusal(self):
        """Why the robot may not be driven from here now, or None."""
        b = self.robot.bridge
        if self.cfg.get("read_only"):
            return "read-only mode is on (Settings)"
        if b.status != "live":
            return "the robot's bridge is not live - start it (Sensors page)"
        if self.register and SET_SOURCE not in b.services:
            return "the bridge doesn't offer the robot's input-source service - start it with the robot's message types"
        mode = self._mode()
        if mode not in WALK_MODES:
            return f"the robot is in {mode or 'an unknown'} mode - put it in Stable Stand with the remote first"
        if self._trip_running():
            return "a trip or tour is running - stop it first"
        return None

    # --------------------------------------------------------------- on / off
    async def enable(self):
        self.lock = self.lock or asyncio.Lock()
        async with self.lock:
            if self.state == "on":
                return self.status()
            why = self.refusal()
            if why:
                raise RuntimeError(why)
            self.state, self.reason = "enabling", ""
            registered = False
            try:
                if self.register:
                    r = await call_service(self.robot.bridge, SET_SOURCE, source_request(ADD))
                    if response_code(r) != 0:                     # already known to the robot: enable it again
                        r2 = await call_service(self.robot.bridge, SET_SOURCE, source_request(ENABLE))
                        if response_code(r2) != 0:
                            raise RuntimeError(f"the robot refused the input source (ADD code {response_code(r)}, "
                                               f"ENABLE code {response_code(r2)}: {str(r2)[:160]})")
                    registered = True
                self.pub = self.make_publisher(self.cfg.get("bridge_url") or "")
                await self.pub.open()
            except Exception as exc:
                if self.pub:
                    await self.pub.close()
                self.pub = None
                if registered:
                    await self._unregister()
                self.state, self.reason = "off", str(exc)
                self._log("FAILED", f"Teleop enable: {exc}")
                raise RuntimeError(str(exc)) from exc
            now = time.time()
            self.state, self.enabled_at, self.last_drive_at = "on", now, now
            self.target, self.target_at, self.out, self.stop_until = (0.0, 0.0, 0.0), 0.0, (0.0, 0.0, 0.0), 0.0
            self.sent, self.errors, self.controller = 0, 0, None
            self.task = asyncio.create_task(self._loop())
            self._log("OK", f"Teleop enabled: input source {TELEOP_SOURCE}, priority {PRIORITY}")
            return self.status()

    async def disable(self, reason="switched off"):
        self.lock = self.lock or asyncio.Lock()
        async with self.lock:
            if self.state == "off":
                return self.status()
            self.state = "disabling"
            if self.task and self.task is not asyncio.current_task():
                self.task.cancel()
                try:
                    await self.task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            self.task = None
            if self.pub:
                for _ in range(3):                                # a clean stop, then let go
                    try:
                        await self.pub.send(0.0, 0.0, 0.0)
                    except Exception:  # noqa: BLE001 - the connection may be gone already
                        break
                    await asyncio.sleep(1.0 / RATE_HZ)
                await self.pub.close()
                self.pub = None
            if self.register:
                await self._unregister()
            self.state, self.reason, self.out, self.target = "off", reason, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
            self._log("OK", f"Teleop off ({reason}); {self.sent} commands sent")
            return self.status()

    async def _unregister(self):
        try:
            await call_service(self.robot.bridge, SET_SOURCE, source_request(DISABLE), timeout=3.0)
        except Exception as exc:  # noqa: BLE001 - the robot drops an idle source by itself (timeout)
            self._log("FAILED", f"Teleop: disabling the input source: {exc}")

    # --------------------------------------------------------------- driving
    def command(self, vx, vy, wz):
        """The operator's drive command (sent again every ~50 ms while held)."""
        if self.state != "on":
            raise RuntimeError("teleop is off - enable it first")
        self.target, self.target_at = clamp_command(vx, vy, wz), time.time()
        if any(self.target):
            self.last_drive_at = self.target_at
        return self.target

    def stop(self):
        """Zero at once (the STOP button); stays enabled."""
        self.target, self.target_at = (0.0, 0.0, 0.0), time.time()

    async def _loop(self):
        period, last, who_at, check_at = 1.0 / RATE_HZ, time.time(), 0.0, 0.0
        due = time.time()
        try:
            while self.state == "on":
                t0 = time.time()
                dt, last = t0 - last, t0
                if t0 - check_at >= 0.25:                          # still allowed? (4 times a second)
                    check_at = t0
                    why = self.refusal() or (None if self.pub is None or self.pub.alive else "the connection to the bridge closed")
                    if why is None and t0 - self.last_drive_at > IDLE_OFF_S:
                        why = f"not driven for {IDLE_OFF_S / 60:.0f} min"
                    if why:
                        asyncio.create_task(self.disable(why))
                        return
                fresh = t0 - self.target_at < HOLD_S
                tgt = self.target if fresh else (0.0, 0.0, 0.0)
                if any(tgt):
                    self.out = (ramp(self.out[0], tgt[0], ACCEL_LINEAR, dt), ramp(self.out[1], tgt[1], ACCEL_LINEAR, dt),
                                ramp(self.out[2], tgt[2], ACCEL_TURN, dt))
                    self.stop_until = t0 + STOP_TAIL_S
                    await self._send(*self.out)
                elif t0 < self.stop_until:                         # just released: a short tail of zeros
                    self.out = (0.0, 0.0, 0.0)
                    await self._send(0.0, 0.0, 0.0)
                else:
                    self.out = (0.0, 0.0, 0.0)
                if self.register and t0 - who_at >= WHO_EVERY_S:
                    who_at = t0
                    asyncio.create_task(self._who())
                # to fixed deadlines: Windows wakes a sleep up to ~16 ms late, a plain 20 ms sleep gave ~32 a second
                due += period
                if due < time.time() - 0.1:                        # far behind (a busy moment): don't send a burst
                    due = time.time()
                await asyncio.sleep(max(0.0, due - time.time()))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            asyncio.create_task(self.disable(f"error: {exc}"))

    async def _send(self, vx, vy, wz):
        try:
            await self.pub.send(vx, vy, wz)
            self.sent += 1
            self.last_sent_at = time.time()
        except Exception:  # noqa: BLE001 - counted; the loop switches off when the connection is gone
            self.errors += 1

    async def _who(self):
        """Which input source the robot obeys now (the remote takes over from this console)."""
        try:
            r = await call_service(self.robot.bridge, GET_SOURCE, {"request": {"header": {"stamp": _now_stamp(time.time())}}},
                                   timeout=2.0)
            self.controller = ((r or {}).get("input_source") or {}).get("name") or None
            self.controller_at = time.time()
        except Exception:  # noqa: BLE001 - just not shown
            pass

    # --------------------------------------------------------------- status
    def status(self):
        now = time.time()
        controller = self.controller if self.controller_at and now - self.controller_at < 3 else None
        if not self.register and self.state == "on":
            controller = TELEOP_SOURCE                        # the demo: nobody else drives the simulation
        return {
            "state": self.state, "reason": self.reason, "source": TELEOP_SOURCE, "priority": PRIORITY,
            "can_enable": self.refusal() if self.state == "off" else None,
            "sending": self.state == "on" and self.last_sent_at is not None and now - self.last_sent_at < 0.2,
            "out": [round(v, 3) for v in self.out], "sent": self.sent, "errors": self.errors,
            "controller": controller,
            "limits": {"forward": MAX_FORWARD, "backward": MAX_BACKWARD, "lateral": MAX_LATERAL, "turn": MAX_TURN},
            "idle_off_s": IDLE_OFF_S, "hold_s": HOLD_S, "simulated": not self.register,
        }

    def _log(self, kind, text):
        if self.log:
            self.log.add(kind, text)


def add_routes(app, robot, cfg, log, nav, ApiError, ok, teleop=None):
    """GET /api/teleop, POST /api/teleop/enable (operator-confirmed), /api/teleop/cmd, /api/teleop/stop,
    /api/teleop/disable."""
    from fastapi import Request
    tp = teleop or Teleop(robot, cfg, nav=nav, log=log)
    app.state.teleop = tp

    @app.get("/api/teleop")
    def teleop_state():
        return tp.status()

    @app.post("/api/teleop/enable")
    async def teleop_enable(request: Request):
        if request.headers.get("x-x2-confirm") != "yes":
            raise ApiError(403, "Teleop needs operator confirmation")
        log.add("COMMAND", "Teleop enable")
        try:
            st = await tp.enable()
        except RuntimeError as exc:
            raise ApiError(409, f"Can't drive from this PC: {exc}") from exc
        return ok("Teleop on: hold a drive key to walk", teleop=st)

    @app.post("/api/teleop/cmd")
    async def teleop_cmd(request: Request):
        try:
            d = await request.json()
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        try:
            v = tp.command(d.get("vx", 0.0), d.get("vy", 0.0), d.get("wz", 0.0))
        except (RuntimeError, TypeError, ValueError) as exc:
            raise ApiError(409, str(exc)) from exc
        return {"ok": True, "cmd": v, "out": [round(x, 3) for x in tp.out], "controller": tp.status()["controller"]}

    @app.post("/api/teleop/stop")
    def teleop_stop():
        tp.stop()
        return ok("Stopped")

    @app.post("/api/teleop/disable")
    async def teleop_disable():
        st = await tp.disable("switched off by the operator")
        return ok("Teleop off", teleop=st)

    return tp
