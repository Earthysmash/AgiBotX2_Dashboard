"""JSON API + the React web UI (web/dist) for the AgiBot Console (X2 Ultra + D1 EDU).

Safety (enforced here on the server, not only in the browser):
- run.py binds to 127.0.0.1 only, and every /api request must carry a localhost Host header (no DNS rebinding);
- every POST/DELETE needs the X-X2-Console header - browsers cannot add it cross-site because CORS is off;
- /api/cmd/* (mapping, relocalization, trips, tours, STOP) needs "X-X2-Confirm: yes", which the UI sends only after
  the operator confirms a dialog (STOP is the one the UI sends at once); map and relocalization commands are refused
  while a trip runs;
- AimDK commands pass aimdk.py's allow-list, the read-only switch (STOP still works in read-only) and the activity
  log; speech, volume and the greeting bow/wave go through the bridge's allow-listed services (bridge.call_service);
- Go - and a voice trip, which starts only after the robot asked and heard "yes" - is refused unless every readiness
  check passes; the voice, greeting and trip-speech loops act only while the X2 is the selected robot.
"""
import asyncio
import base64
import binascii
import math
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

import xml.etree.ElementTree as ET
from urllib.parse import quote

from . import __version__, config, errors, mapview, planner, robotmodel, rooms
from . import asr as asr_module
from .aimdk import RpcError
from .assistant import GESTURES, SWITCHES as ASSISTANT_SWITCHES, Assistant, heard_wake
from .voicecmd import (CONFIRM_S, EAR_END, EAR_END_ANSWER, EAR_MAX_ANSWER_S, EAR_MAX_S, PARTIAL_EVERY_S, MicEar,
                       TripSpeech, VoiceAgent, preview, speech_s)
from .bridge import (CAMERA_HOLD, CAMERAS, JOINT_HOLD, MIC_SOURCE, MIC_TOPIC, ROBOT_AUDIO, TTS_STATUS, call_service, mic_audio,
                     mic_piece,
                     publish_reloc_pose, record_audio, robot_sound, run_bridge, stream_topics)
from .greeter import GREET_CAMERA, Greeter, YuNetDetector
from .d1 import D1Error, D1Service
from .screening import Screening
from .navigator import MIN_CLEARANCE_M, NO_ROUTE_GAP, Navigator
from .robot import RELOC_TIMEOUT_S

WEB_DIST = config.APP_DIR / "web" / "dist"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MAX_PATH, MAX_POINTS = 4000, 3000
# How this PC reaches the X2: the robot's LAN, or its own Wi-Fi hotspot (soc0 = 192.168.88.88; soc1 has its own
# address on that Wi-Fi, 192.168.88.138 on 2026-12-14). Same values as LINKS in web/src/pages/Settings.tsx.
LINKS = {
    "lan": {"api_host": "10.0.1.41", "map_port": 50000, "pnc_port": 53176, "loc_state": "10.0.1.40:51057",
            "mqtt": "10.0.1.40:1883", "bridge_url": "ws://10.0.1.40:8765"},
    "wifi": {"api_host": "192.168.88.138", "map_port": 50000, "pnc_port": 53176, "loc_state": "192.168.88.88:51057",
             "mqtt": "192.168.88.88:1883", "bridge_url": "ws://192.168.88.88:8765"},
}
LINK_NAMES = {"lan": "LAN cable", "wifi": "robot Wi-Fi (hotspot)"}
LINK_PING = {"lan": "10.0.1.40", "wifi": "192.168.88.88"}     # soc0 on each link: ping only (no robot service logs it)
ROBOT_AP_PREFIX = "192.168.88."                                 # this PC gets an address here on the robot's hotspot


def link_of(cfg):
    """Which preset the robot addresses match: "lan", "wifi" or "custom" (edited by hand in Settings)."""
    for k, v in LINKS.items():
        if all(str(cfg.get(f)) == str(x) for f, x in v.items()):
            return k
    return "custom"


async def _pings(host):
    """One ICMP ping (the system's ping, no window): True if the host answers within a second."""
    import subprocess
    import sys
    args = ["ping", "-n", "1", "-w", "1000", host] if sys.platform == "win32" else ["ping", "-c", "1", "-W", "1", host]
    try:
        p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return await asyncio.wait_for(p.wait(), 4) == 0
    except (OSError, asyncio.TimeoutError):
        return False


def parse_wlan(text):
    """`netsh wlan show interfaces` -> the Wi-Fi network (SSID) this PC is connected to, or None."""
    blocks, cur = [], {}
    for line in (text or "").splitlines():
        k, sep, v = line.partition(":")
        k = k.strip().lower()
        if not sep or not k:
            continue
        if k == "name" and cur:
            blocks.append(cur)
            cur = {}
        cur[k] = v.strip()
    blocks.append(cur)
    return next((b["ssid"] for b in blocks if b.get("state", "").lower() == "connected" and b.get("ssid")), None)


def _local_ipv4():
    import socket
    try:
        return {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return set()


async def pc_wifi():
    """{"ssid": the Wi-Fi network this PC is on (None: not connected or unknown), "on_robot_ap": it has an address on
    the robot's hotspot}. Windows tends to go back to a network with internet when the hotspot drops."""
    import subprocess
    import sys
    ssid = None
    if sys.platform == "win32":
        try:
            p = await asyncio.create_subprocess_exec("netsh", "wlan", "show", "interfaces", stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.DEVNULL,
                                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out, _ = await asyncio.wait_for(p.communicate(), 5)
            ssid = parse_wlan(out.decode("oem", errors="replace"))
        except (OSError, asyncio.TimeoutError, LookupError):
            pass
    on_ap = any(a.startswith(ROBOT_AP_PREFIX) for a in await asyncio.to_thread(_local_ipv4))
    return {"ssid": ssid, "on_robot_ap": on_ap}


async def probe_links(out, every=10.0, wifi=None):
    """Keep out = {"lan": bool, "wifi": bool}: can this PC reach the robot on each link right now.
    wifi (dict): kept as pc_wifi() - which Wi-Fi network this PC is on."""
    while True:
        res = await asyncio.gather(*(_pings(h) for h in LINK_PING.values()))
        out.update(dict(zip(LINK_PING, res)))
        if wifi is not None:
            wifi.update(await pc_wifi())
        await asyncio.sleep(every)
FIT_MARGIN_M = 1.5            # metres kept around the explored area when a map is shown cropped (?fit=1)
# The X2's URDF package (x2_description v1.3.0 from the robot, MIT per its package.xml) ships in the repository, so
# the Joints page has the robot model without copying it from the robot. A copy in data/robot_model wins.
MODEL_BUNDLE = config.APP_DIR / "robot_model"


def model_roots():
    """Where the robot's URDF package is looked for, in order: this PC's copy from the robot, then the repository's."""
    return [config.DATA_DIR / "robot_model", MODEL_BUNDLE]


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _hostname(value):
    value = (value or "").split("://", 1)[-1].split("/", 1)[0]
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.rsplit(":", 1)[0] if ":" in value else value


def _thin(seq, limit):
    seq = list(seq)
    if len(seq) <= limit:
        return seq
    step = len(seq) / limit
    return [seq[int(i * step)] for i in range(limit)]


def create_app(cfg, api, robot, log, start_live=None, background=True, navigator=None, routes=None, d1=None,
               assistant=None, walls=None, asr=None, screening=None):
    """start_live() starts the MQTT subscriber; background=False (tests) runs no poller, bridge or MQTT."""
    tasks, png_cache, fit_cache, link_up, pc_net = [], {}, {}, {}, {}
    running = set()                     # one-off background tasks (a listening test), kept referenced until they end
    NO_STT = ("Speech-to-text isn't installed on this PC - run Start-AgiBot-Console.bat again (it installs "
              "requirements.txt), or: .venv\\Scripts\\python.exe -m pip install -r requirements.txt")
    walls = walls or rooms.Walls(config.DATA_DIR / "walls.json")
    asr = asr or asr_module.Asr(config.DATA_DIR / "asr")
    voice = {"state": "idle"}           # the listening test: idle | recording | transcribing | done | error
    transcript = []                     # what was heard, newest last (robot mic and this PC's mic); in memory only
    asr_lock = asyncio.Lock()           # one transcription at a time
    nav = navigator or Navigator(cfg, api, robot, walls=walls)
    if getattr(nav, "walls", None) is None:
        nav.walls = walls
    routes = routes or rooms.Routes(config.DATA_DIR / "routes.json")
    helper = assistant or Assistant(config.DATA_DIR / "assistant.json")
    d1 = d1 or D1Service(cfg, config.APP_DIR / "d1", config.DATA_DIR / "d1-server.log")
    screening = screening or Screening(cfg, d1, config.DATA_DIR / "screening", log=log)

    async def red_watch_loop():
        """The D1's red (weapon) events -> alerts on every page, whichever robot is selected. Each second while the
        D1 server answers; every 3 s while it doesn't (a closed port takes ~1 s to fail on Windows)."""
        while True:
            up = await asyncio.to_thread(screening.poll_red)
            await asyncio.sleep(1.0 if up else 3.0)

    @asynccontextmanager
    async def lifespan(_app):
        # Windows: a browser tab closing mid-request makes asyncio print a ConnectionResetError traceback. Harmless; hide it.
        loop = _app.state.loop = asyncio.get_running_loop()      # tests run coroutines on it
        default = loop.get_exception_handler()

        def quiet(lp, ctx):
            if isinstance(ctx.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
                return
            if default:
                default(lp, ctx)
            else:
                lp.default_exception_handler(ctx)
        loop.set_exception_handler(quiet)
        if background:
            if start_live:
                start_live()
            if robot.onprem_mode() and robot.onprem_svc is not None:    # maps and trips need it: start it at once
                try:
                    await asyncio.to_thread(robot.onprem_svc.start)
                except Exception as exc:  # noqa: BLE001 - the On-Prem page says why
                    log.add("FAILED", f"X2 On-Prem didn't start: {exc}")
            tasks.append(asyncio.create_task(robot.poll_forever()))
            tasks.append(asyncio.create_task(run_bridge(robot.bridge, lambda: cfg["bridge_url"])))
            tasks.append(asyncio.create_task(probe_links(link_up, wifi=pc_net)))
            tasks.append(asyncio.create_task(voice_loop()))
            tasks.append(asyncio.create_task(trip_speech_loop()))
            tasks.append(asyncio.create_task(greet_loop()))
            tasks.append(asyncio.create_task(red_watch_loop()))
            if cfg.get("screening_on"):
                try:
                    screening.start()
                except Exception as exc:                  # no model yet: the Screening page says why
                    log.add("FAILED", f"Screening didn't start: {exc}")
        yield
        for t in tasks:
            t.cancel()
        screening.stop()
        if d1.running():                                  # don't leave the D1 server behind when the console closes
            try:
                await asyncio.to_thread(d1.stop)
            except D1Error:
                pass

    app = FastAPI(title="AgiBot Console", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.nav = nav                 # tests reach the navigator (as they do the voice agent and the greeter)

    # ------------------------------------------------------------------ guard
    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            refusal = None
            if _hostname(request.headers.get("host")) not in LOCAL_HOSTS:
                refusal = "Only local access is allowed"
            elif request.method not in ("GET", "HEAD"):
                origin = request.headers.get("origin")
                if request.headers.get("x-x2-console") != "1":
                    refusal = "Missing X-X2-Console header"
                elif origin and _hostname(origin) not in LOCAL_HOSTS:
                    refusal = "Cross-site request refused"
            if refusal:
                await request.body()     # read it first: answering early resets the connection on Windows
                return JSONResponse({"ok": False, "error": refusal}, status_code=403)
        return await call_next(request)

    ROUTE_TITLES = {
        ("POST", "/api/rooms"): "Couldn't save the waypoint", ("DELETE", "/api/rooms"): "Couldn't delete the waypoint",
        ("POST", "/api/rooms/update"): "Couldn't update the waypoint", ("POST", "/api/routes"): "Couldn't save the tour",
        ("DELETE", "/api/routes"): "Couldn't delete the tour", ("POST", "/api/pose"): "Couldn't set the robot position",
        ("POST", "/api/settings"): "Couldn't save the settings", ("GET", "/api/plan"): "No route to that waypoint",
        ("GET", "/api/route-check"): "Couldn't check the way to that waypoint",
        ("POST", "/api/walls"): "Couldn't save the virtual wall", ("DELETE", "/api/walls"): "Couldn't delete the virtual wall",
        ("POST", "/api/walls/update"): "Couldn't rename the virtual wall",
        ("POST", "/api/robot"): "Couldn't switch robots", ("POST", "/api/d1/service/start"): "Couldn't start the D1 server",
        ("POST", "/api/d1/service/stop"): "Couldn't stop the D1 server",
        ("POST", "/api/reloc/match"): "Couldn't align the LiDAR with the map",
        ("POST", "/api/maps/import"): "Couldn't import the map",
        ("POST", "/api/assistant"): "Couldn't save the assistant settings",
        ("POST", "/api/link"): "Couldn't switch the robot link",
        ("GET", "/api/volume"): "Couldn't read the robot's volume",
        ("POST", "/api/volume"): "Couldn't set the robot's volume",
        ("POST", "/api/assistant/try"): "Couldn't try that sentence",
        ("POST", "/api/voice/say"): "The robot couldn't say that", ("POST", "/api/voice/listen"): "Couldn't start the listening test",
        ("POST", "/api/voice/transcribe"): "Couldn't transcribe the recording",
        ("DELETE", "/api/voice/transcript"): "Couldn't clear the transcript",
        ("POST", "/api/screening/start"): "Couldn't start screening", ("POST", "/api/screening/stop"): "Couldn't stop screening",
        ("POST", "/api/screening/rules"): "Couldn't save the screening rules",
        ("POST", "/api/screening/red-source"): "Couldn't change where red alerts come from",
    }

    def title_for(request: Request):
        action = request.path_params.get("action") if request.url.path.startswith("/api/cmd/") else None
        if action:
            return errors.TITLES.get(action, f"Couldn't run {action}")
        if request.url.path.startswith("/api/maps/"):
            return "Couldn't load the map"
        if request.url.path.startswith("/api/d1/x/"):
            return "D1 request failed" if request.method == "GET" else "The D1 didn't accept that"
        if request.url.path.startswith("/api/screening/alerts/"):
            return "Couldn't answer the alert"
        if request.url.path.startswith("/api/screening/events/"):
            return "Couldn't save the review" if request.method == "POST" else "No snapshot"
        return ROUTE_TITLES.get((request.method, request.url.path), "Something went wrong")

    def failure(request, status, msg, robot_code=None):
        command = request.url.path.startswith("/api/cmd/")
        info = errors.describe(msg, title_for(request), robot_code, command=command)
        return JSONResponse({"ok": False, "error": msg, "robot_code": robot_code, **info}, status_code=status)

    @app.exception_handler(RpcError)
    async def rpc_error(request, exc: RpcError):
        msg = str(exc)
        status = 403 if ("Read-only" in msg or "not allowed" in msg or "confirmation" in msg) else 502
        return failure(request, status, msg, exc.robot_code)

    @app.exception_handler(ApiError)
    async def api_error(request, exc: ApiError):
        return failure(request, exc.status, exc.message)

    @app.exception_handler(D1Error)
    async def d1_error(request, exc: D1Error):
        return failure(request, exc.status, str(exc))

    def ok(message, **extra):
        return {"ok": True, "message": message, **extra}

    async def body_of(request):
        try:
            data = await request.json()
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ state
    @app.get("/api/state")
    def state():
        now = time.time()
        snap = robot.live.snapshot()
        trip = dict(robot.trip) if robot.trip else None
        if trip:
            trip["elapsed"] = (trip["ended"] or now) - trip["started"]
        reloc = dict(robot.reloc) if robot.reloc else None
        if reloc:
            reloc["elapsed"] = (reloc["ended"] or now) - reloc["started"]
        rt = robot.live_map()
        realtime = None
        if rt:
            pos = mapview.px_to_m(rt["robot"][0], rt["robot"][1], rt) if rt.get("robot") else None
            realtime = {k: rt[k] for k in ("w", "h", "res", "ox", "oy")} | {
                "robot": rt.get("robot"), "robot_m": pos, "path_len": len(rt["path"]), "at": snap["realtime_at"]}
        b = robot.bridge
        battery = snap["battery"]
        return {
            "version": __version__, "now": now, "read_only": bool(cfg["read_only"]),
            "link": link_of(cfg), "links_up": dict(link_up), "pc_wifi": dict(pc_net) or None,
            "robot": cfg.get("robot", "x2"), "d1_url": d1.base(), "screening": screening.brief(),
            "api": {"ok": robot.api_ok, "error": robot.api_error,
                    **(errors.explain(robot.api_error) if robot.api_ok is False else {})},
            "live": {"status": snap["status"], "error": snap["error"], "channels": len(snap["channels"]),
                     **(errors.explain(snap["error"]) if snap["status"] == "offline" and snap["error"] else {})},
            "mode": snap["mode"], "control": snap["control"], "robot_state": snap["robot_state"],
            "battery": None if battery is None else float(battery),
            "main_state": robot.main_state(), "slam_state": robot.slam_state(), "loc_running": robot.loc_running,
            "build_progress": snap["build_progress"],
            "localized": robot.localization(),
            "working": {"id": robot.working, "name": robot.map_name(robot.working) if robot.working else ""},
            "maps": [{"id": m["id"], "name": m["name"]} for m in robot.maps],
            "nav": {"state": robot.nav_state, "task": robot.nav_task},
            "trip": trip, "reloc": reloc, "reloc_timeout": RELOC_TIMEOUT_S, "scan_match": robot.scan_match,
            "pnc_replies": [{"at": t, "text": s} for t, s in robot.bridge.pnc_replies[-5:]],
            "saved_maps": robot.store.list(),
            "last_working": robot.working or robot.store.index().get("working"),
            "readiness": [{"ok": bool(o), "text": t} for o, t in robot.readiness()],
            "ready": robot.ready_to_guide() and not nav.busy(),
            "pose": robot.pose_estimate(), "pose_note": robot.pose_note,
            "job": nav.public(), "planner": cfg.get("planner", "console"),
            "realtime": realtime,
            "bridge": {
                "status": b.status, "detail": b.detail, "robot_topics": b.robot_topics,
                "cameras": [{"id": i, "name": n, "age": (now - b.frames[n][1]) if n in b.frames else None}
                            for i, n in enumerate(CAMERAS)],
                "lidar": {"points": len(b.lidar[0]), "frame": b.lidar[2], "age": now - b.lidar[1]} if b.lidar else None,
            },
            "history": robot.history[-360:],
        }

    @app.get("/api/log")
    def activity():
        return {"lines": log.lines()}

    # ---------------------------------------------------------- which robot
    @app.get("/api/robot")
    def robot_get():
        return {"robot": cfg.get("robot", "x2")}

    @app.post("/api/robot")
    async def robot_set(request: Request):
        d = await body_of(request)
        new = str(d.get("robot", ""))
        if new not in ("x2", "d1"):
            raise ApiError(400, "Robot must be x2 or d1")
        current = cfg.get("robot", "x2")
        if new != current:
            if current == "x2" and (nav.busy() or active_trip() or robot.nav_state in ("RUNNING", "PAUSED")):
                raise ApiError(409, "The X2 is navigating - stop it before switching robots")
            if current == "d1" and await asyncio.to_thread(d1.reachable):
                try:
                    st, m = await asyncio.to_thread(d1.relay, "GET", "/api/motion")
                except D1Error:
                    st, m = 0, {}
                if st == 200 and m.get("requested"):
                    raise ApiError(409, "The D1 has motion enabled (follow/teleop armed) - press STOP before switching robots")
            cfg["robot"] = new
            config.save(cfg)
        name = "AgiBot X2 Ultra" if new == "x2" else "AgiBot D1 EDU"
        return ok(f"Now working with the {name}", robot=new)

    # ------------------------------------------------------------- D1 EDU
    @app.get("/api/d1/service")
    async def d1_status():
        return await asyncio.to_thread(d1.status) | {"defaults": {k: cfg[k] for k in ("d1_mode", "d1_imgsz", "d1_source", "d1_ssh")}}

    @app.post("/api/d1/service/start")
    async def d1_start(request: Request):
        d = await body_of(request)
        if request.headers.get("x-x2-confirm") != "yes":
            raise ApiError(403, "Command needs operator confirmation")
        mode = str(d.get("mode") or cfg["d1_mode"])
        try:
            imgsz = int(d.get("imgsz") or cfg["d1_imgsz"])
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "Image size must be a number (320 or 640)") from exc
        source = str(d.get("source") or cfg["d1_source"]).strip()
        log.add("COMMAND", f"D1 server start ({mode}, {imgsz} px)")
        try:
            result = await asyncio.to_thread(d1.start, mode, imgsz, source)
        except D1Error as exc:
            log.add("FAILED", f"D1 server start: {exc}")
            raise
        cfg.update(d1_mode=mode, d1_imgsz=imgsz, d1_source=source)
        config.save(cfg)
        return ok(f"D1 server starting ({mode})", **result)

    @app.post("/api/d1/service/stop")
    async def d1_stop():
        log.add("COMMAND", "D1 server stop")
        return ok("D1 server stopped", **(await asyncio.to_thread(d1.stop)))

    @app.api_route("/api/d1/x/{path:path}", methods=["GET", "POST"])
    async def d1_relay(path: str, request: Request):
        body = await body_of(request) if request.method == "POST" else None
        if request.method == "POST":                       # STOP, event reviews, survey captures: in the activity log
            log.add("COMMAND", f"D1 /{path[:80]} {str(body)[:120]}")
        status, data = await asyncio.to_thread(d1.relay, request.method, "/" + path, body)
        if request.method == "POST":
            log.add("OK" if status < 400 else "FAILED", f"D1 /{path[:80]}: HTTP {status}")
        return JSONResponse(data, status_code=status)

    # ------------------------------------------------------- visitor screening
    @app.get("/api/screening")
    def screening_state():
        return screening.snapshot()

    def screening_source(value):
        """Where screening reads pictures: the D1 server's camera, a webcam number, a camera URL or a video file."""
        v = str(value or "").strip()
        if v in ("", "d1"):
            return "d1"
        if v.isdecimal() and int(v) < 10:
            return v
        if v.lower().startswith(("rtsp://", "http://", "https://")):
            return v
        p = Path(v)
        if p.suffix.lower() in (".mp4", ".avi", ".mkv", ".mov", ".m4v", ".webm") and p.is_file():
            return str(p)
        raise ApiError(400, "Source must be d1, a webcam number (0-9), an rtsp/http URL or a video file that exists")

    @app.post("/api/screening/start")
    async def screening_start(request: Request):
        d = await body_of(request)
        source = screening_source(d.get("source", cfg.get("screening_source", "d1")))
        if screening.running() and source != cfg.get("screening_source"):
            await asyncio.to_thread(screening.stop)
        cfg["screening_source"] = source
        try:
            await asyncio.to_thread(screening.start)
        except FileNotFoundError as exc:
            raise ApiError(409, str(exc)) from exc
        except Exception as exc:                          # a model onnxruntime can't load, ...
            raise ApiError(500, f"Screening couldn't start: {exc}") from exc
        cfg["screening_on"] = True
        config.save(cfg)
        log.add("COMMAND", f"Screening on ({source})")
        return ok("Screening is on", source=source)

    @app.post("/api/screening/stop")
    async def screening_stop():
        await asyncio.to_thread(screening.stop)
        cfg["screening_on"] = False
        config.save(cfg)
        log.add("COMMAND", "Screening off")
        return ok("Screening is off")

    @app.post("/api/screening/red-source")
    async def screening_red_source(request: Request):
        value = str((await body_of(request)).get("red_source", ""))
        if value not in ("auto", "d1", "console", "both"):
            raise ApiError(400, "red_source must be auto, d1, console or both")
        cfg["screening_red_source"] = value
        config.save(cfg)
        log.add("COMMAND", f"Red alerts from: {value}")
        return ok("Red alert source saved", red_source=value)

    @app.post("/api/screening/rules")
    async def screening_rules(request: Request):
        try:
            rules = await asyncio.to_thread(screening.set_rules, await body_of(request))
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        log.add("COMMAND", "Screening rules changed: " + ", ".join(f"{k}={v['tier']}" for k, v in rules["items"].items()))
        return ok("Screening rules saved", rules=rules)

    @app.post("/api/screening/alerts/{alert_id}/ack")
    async def screening_ack(alert_id: str, request: Request):
        verdict = (await body_of(request)).get("verdict")
        try:
            a = await asyncio.to_thread(screening.ack, alert_id, verdict)
        except KeyError as exc:
            raise ApiError(404, "No such alert") from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except RuntimeError as exc:
            raise ApiError(502, str(exc)) from exc
        log.add("COMMAND", f"Red alert answered: {a['label']} -> {verdict or 'seen'}")
        return ok("Alert answered", alert=a)

    @app.post("/api/screening/events/{event_id}/review")
    async def screening_review(event_id: str, request: Request):
        try:
            e = await asyncio.to_thread(screening.review, event_id, (await body_of(request)).get("verdict"))
        except KeyError as exc:
            raise ApiError(404, "No such event") from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return ok("Review saved", event=e)

    @app.get("/api/screening/events/{event_id}.jpg")
    def screening_snapshot(event_id: str):
        p = screening.snapshot_path(event_id)
        if p is None:
            raise ApiError(404, "No snapshot")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/screening/frame.jpg")
    def screening_frame():
        """The newest analysed picture with the tier boxes drawn on it. The page fetches it again and again (no
        never-ending MJPEG response: one would hold up the console's Ctrl+C shutdown while the page is open)."""
        seq, jpg = screening.view_jpeg()
        if not jpg:
            raise ApiError(404, "No analysed picture yet")
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Frame-Seq": str(seq)})

    # ------------------------------------------------------------------- maps
    @app.post("/api/maps/import")
    async def map_import(request: Request):
        """A map from files on this PC: the PNG (base64) and its JSON, like the robot's Get2DWholeMap answer."""
        d = await body_of(request)
        try:
            png = base64.b64decode(str(d.get("png_b64", "")).split(",", 1)[-1], validate=True)
            info = d.get("info") if isinstance(d.get("info"), dict) else {}
            mid = await asyncio.to_thread(robot.store.import_pair, png, info)
        except (ValueError, binascii.Error) as exc:
            raise ApiError(400, f"Can't import: {exc}") from exc
        robot.map_cache.pop(mid, None)
        for key in [k for k in png_cache if k[0] == mid]:
            png_cache.pop(key)
        fit_cache.pop(mid, None)
        return ok(f"Imported {info.get('map_name')}", map_id=mid)

    async def map_box(map_id, mv):
        """The explored part of a map (cached): what the console's map views show."""
        if map_id not in fit_cache:
            margin = int(round(FIT_MARGIN_M * mv["meta"]["res"]))
            fit_cache[map_id] = await asyncio.to_thread(mapview.content_box, mv["png"], margin)
        return fit_cache[map_id]

    @app.get("/api/maps/{map_id}/meta")
    async def map_meta(map_id: str, fit: int = 0):
        """fit=1: the metadata of the cropped view (explored area + margin) that /image?fit=1 returns."""
        mv = await robot.map_view(map_id)
        return mapview.fit_meta(mv["meta"], await map_box(map_id, mv)) if fit else mv["meta"]

    @app.get("/api/maps/{map_id}/image")
    async def map_image(map_id: str, theme: str = "light", fit: int = 0):
        key = (map_id, theme, bool(fit))
        if key not in png_cache:
            mv = await robot.map_view(map_id)
            box = await map_box(map_id, mv) if fit else None
            png_cache[key] = await asyncio.to_thread(
                lambda: mapview.png_bytes(mapview.recolor(mv["png"], theme).crop(box) if box else mapview.recolor(mv["png"], theme)))
        return Response(png_cache[key], media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/live/image")
    def live_image(theme: str = "light"):
        rt = robot.live_map()
        if not rt:
            raise ApiError(404, "No live map (the robot sends one only while mapping)")
        return Response(mapview.png_bytes(mapview.recolor(rt["png"], theme)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/live/overlay")
    def live_overlay():
        rt = robot.live_map()
        if not rt:
            return {"live": False}
        return {"live": True, "meta": {k: rt[k] for k in ("w", "h", "res", "ox", "oy")}, "robot": rt.get("robot"),
                "path": _thin(rt["path"], MAX_PATH), "points": _thin(rt["points"], MAX_POINTS)}

    # ------------------------------------------------------------------ rooms
    # ------------------------------------------------------------------ reception assistant (voice phrases, replies)
    def room_names(mid):
        return [r["name"] for r in robot.rooms.list(mid)] if mid else []

    @app.get("/api/assistant")
    def assistant_get():
        """Switches, the robot's replies, and what visitors may say for each room of the working map."""
        mid, c = robot.working, helper.config()
        return {"switches": {k: c[k] for k in ASSISTANT_SWITCHES}, "replies": c["replies"],
                "map_id": mid, "map_name": robot.map_name(mid) if mid else "",
                "rooms": [{"name": n, "phrases": p} for n, p in helper.phrases_for(mid, room_names(mid)).items()],
                "live": assistant_live(),
                "greet_hours": c["greet_hours"], "greet_colour": c["greet_colour"], "greet_gesture": c["greet_gesture"]}

    @app.get("/api/assistant/live")
    def assistant_live_get():
        """What the voice commands are doing now, for the Assistant page."""
        return assistant_live()

    @app.post("/api/assistant")
    async def assistant_save(request: Request):
        d = await body_of(request)
        if "phrases" in d and str(d.get("map_id") or "") != str(robot.working or ""):
            raise ApiError(409, "The working map changed since this page was opened - reload it, then save the phrases "
                                "for the rooms of the map in use")
        try:
            helper.save(d, robot.working, room_names(robot.working))
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return ok("Assistant settings saved")

    def live_answer(text):
        """What live listening would do with this sentence (voicecmd.preview: the same rules as the voice commands)."""
        mid = robot.working
        rooms = helper.phrases_for(mid, room_names(mid)) if mid else {}
        return preview(text, rooms, helper.reply)

    @app.post("/api/assistant/try")
    async def assistant_try(request: Request):
        """What the robot would do if someone near it said this sentence - the live listening rules. Sends nothing."""
        d = await body_of(request)
        text = str(d.get("text") or "").strip()
        if not text:
            raise ApiError(400, "Type what a visitor might say")
        if not robot.working:
            raise ApiError(400, "No working map - its rooms are what visitors can ask for")
        return await asyncio.to_thread(live_answer, text)

    @app.get("/api/rooms")
    def rooms_list(map_id: str = ""):
        mid = map_id or robot.working
        return {"map_id": mid, "rooms": robot.rooms.list(mid) if mid else []}

    @app.post("/api/rooms")
    async def rooms_add(request: Request):
        d = await body_of(request)
        mid = str(d.get("map_id") or robot.working or "")
        if not mid:
            raise ApiError(400, "Set a working map first")
        try:
            x, y, yaw = float(d["x"]), float(d["y"]), math.radians(float(d.get("yaw_deg") or 0))
            robot.rooms.add(mid, str(d.get("name", "")), x, y, yaw)
        except (KeyError, TypeError, ValueError) as exc:
            raise ApiError(400, str(exc) if isinstance(exc, ValueError) else "Room needs name, x and y") from exc
        return ok(f"Room {str(d.get('name', '')).strip()} saved")

    @app.delete("/api/rooms")
    def rooms_delete(name: str, map_id: str = ""):
        mid = map_id or robot.working
        if not mid:
            raise ApiError(400, "No working map")
        used = routes.using(mid, name)
        if used:
            raise ApiError(409, f"Waypoint {name} is a stop of the tour{'s' if len(used) > 1 else ''} {', '.join(used)} - "
                                "take it out of the tour first")
        robot.rooms.remove(mid, name)
        helper.forget_room(mid, name)                       # its visitor phrases go with it
        return ok(f"Room {name} deleted")

    # ------------------------------------------------------------ virtual walls (on this PC, per map)
    @app.get("/api/walls")
    def walls_list(map_id: str = ""):
        mid = map_id or robot.working
        return {"map_id": mid, "walls": walls.list(mid) if mid else []}

    @app.post("/api/walls")
    async def walls_add(request: Request):
        d = await body_of(request)
        mid = str(d.get("map_id") or robot.working or "")
        if not mid:
            raise ApiError(400, "Set a working map first")
        try:
            wall = walls.add(mid, d.get("points") or [], str(d.get("name") or ""))
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        log.add("OK", f"virtual wall saved on map {mid}: {wall['name']} ({len(wall['points'])} points)")
        return ok(f"{wall['name']} saved", wall=wall)

    @app.post("/api/walls/update")
    async def walls_rename(request: Request):
        d = await body_of(request)
        mid = str(d.get("map_id") or robot.working or "")
        try:
            name = walls.rename(mid, int(d.get("id", 0)), str(d.get("name") or ""))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, str(exc)) from exc
        return ok(f"Renamed to {name}")

    @app.delete("/api/walls")
    def walls_delete(id: int, map_id: str = ""):  # noqa: A002 - the query parameter is called id
        mid = map_id or robot.working
        try:
            walls.remove(mid, id)
        except ValueError as exc:
            raise ApiError(404, str(exc)) from exc
        log.add("OK", f"virtual wall {id} deleted on map {mid}")
        return ok("Virtual wall deleted")

    @app.post("/api/rooms/update")
    async def rooms_update(request: Request):
        d = await body_of(request)
        mid = str(d.get("map_id") or robot.working or "")
        try:
            old, new = str(d["old_name"]), str(d.get("name", d["old_name"])).strip()
            robot.rooms.update(mid, old, new, float(d["x"]), float(d["y"]), math.radians(float(d.get("yaw_deg") or 0)))
        except (KeyError, TypeError) as exc:
            raise ApiError(400, "Waypoint needs old_name, x and y") from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        if new != old:                                      # tours and visitor phrases follow the new name
            routes.rename_waypoint(mid, old, new)
            helper.rename_room(mid, old, new)
        return ok(f"Waypoint {new} updated")

    # ------------------------------------------------------- tours (routes)
    @app.get("/api/routes")
    def routes_list(map_id: str = ""):
        mid = map_id or robot.working
        return {"map_id": mid, "routes": routes.list(mid) if mid else []}

    @app.post("/api/routes")
    async def routes_save(request: Request):
        d = await body_of(request)
        mid = str(d.get("map_id") or robot.working or "")
        if not mid:
            raise ApiError(400, "Set a working map first")
        try:
            routes.save(mid, str(d.get("name", "")), list(d.get("stops") or []), d.get("old_name"))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ApiError(400, str(exc)) from exc
        return ok(f"Tour {str(d.get('name', '')).strip()} saved")

    @app.delete("/api/routes")
    def routes_delete(name: str, map_id: str = ""):
        mid = map_id or robot.working
        if not mid:
            raise ApiError(400, "No working map")
        routes.remove(mid, name)
        return ok(f"Tour {name} deleted")

    # ------------------------------------------------- robot pose + planning
    @app.post("/api/pose")
    async def pose_set(request: Request):
        """Tell the console where the robot stands (planning start). Local only - nothing is sent to the robot."""
        d = await body_of(request)
        if not robot.working:
            raise ApiError(400, "Set a working map first")
        try:
            robot.set_pose(float(d["x"]), float(d["y"]), math.radians(float(d.get("yaw_deg") or 0)), "set by operator")
        except (KeyError, TypeError, ValueError) as exc:
            raise ApiError(400, "Pose needs x, y and yaw_deg") from exc
        return ok("Robot position set for route planning")

    @app.delete("/api/pose")
    def pose_forget():
        robot.forget_pose("cleared by operator")
        return ok("Robot position cleared")

    def find_room(name):
        room = next((r for r in robot.rooms.list(robot.working) if r["name"] == name), None)
        if not room:
            raise ApiError(404, f"Waypoint {name} is not on the working map")
        return room

    @app.get("/api/plan")
    async def plan_preview(to: str):
        """Route preview from the robot's estimated position to a waypoint. Sends nothing to the robot."""
        if not robot.working:
            raise ApiError(400, "No working map")
        room = find_room(to)
        try:
            res = await nav.plan_to(room)
        except planner.PlanError as exc:
            msg = str(exc)
            if msg.startswith("No route"):          # say whether a gap narrower than the clearance is the cause
                way = await nav.check_way(room)
                if way and way.get("walled"):
                    msg = way["warning"]
                elif way and way["narrow"]:
                    g = way["narrow"]
                    msg = NO_ROUTE_GAP.format(c=float(cfg.get("plan_inflate_m", 0.45)), w=g["width"], x=g["x"], y=g["y"])
            raise ApiError(409, msg) from exc
        except RpcError as exc:
            raise ApiError(502, f"Map not available: {exc}") from exc
        return {"ok": True, "to": room} | res

    @app.get("/api/route-check")
    async def route_check(to: str):
        """When the robot plans the route itself: does the map have a way from the robot to the waypoint that the
        robot fits through? Names the narrowest gap if not. Sends nothing to the robot."""
        if not robot.working:
            raise ApiError(400, "No working map")
        room = find_room(to)
        way = await nav.check_way(room)
        return ({"ok": True, "to": room, "known": way is not None, "walls": len(walls.list(robot.working))}
                | (way or {"narrow": None, "closed": False, "warning": None}))

    # --------------------------------------------------------------- commands
    def active_trip():
        if robot.onprem_mode():                             # a trip On-Prem is walking (Reception / voice Go)
            return robot.onprem_job()
        t = robot.trip
        return t if t and not t.get("ended") else None

    AGIBOT_ONLY = {"start-mapping", "discard-mapping", "save-mapping", "set-working", "relocalize", "relocalize-pose",
                   "relocalize-at", "stop-reloc", "navigate", "tour", "nav-pause", "nav-resume"}

    MAP_COMMANDS = {"start-mapping", "discard-mapping", "save-mapping", "set-working", "relocalize", "relocalize-pose",
                    "relocalize-at"}

    @app.post("/api/cmd/{action}")
    async def command(action: str, request: Request):
        d = await body_of(request)
        if request.headers.get("x-x2-confirm") != "yes":
            raise ApiError(403, "Command needs operator confirmation")
        if cfg.get("robot", "x2") != "x2" and action != "nav-cancel":     # its state isn't followed then (robot.py)
            raise ApiError(409, "The D1 EDU is selected - switch to the X2 Ultra first")
        if robot.onprem_mode():
            if action == "nav-cancel":                      # STOP: the trip On-Prem walks, and the walking itself
                tp = getattr(app.state, "teleop", None)
                if tp is not None and tp.state == "on":
                    tp.stop()
                try:
                    await asyncio.to_thread(robot.onprem_svc.call, "POST", "/api/nav/stop", {})
                except RuntimeError as exc:
                    raise ApiError(409, str(exc)) from exc
                return ok("Stopped")
            if action in AGIBOT_ONLY:
                raise ApiError(410, "This console uses X2 On-Prem for maps, localization and trips - use the On-Prem page "
                                    "(Mapping, Localization) and Go on Reception")
        if action in MAP_COMMANDS and (nav.busy() or active_trip()):
            raise ApiError(409, "A trip is running - stop it before changing maps or relocalizing")

        if action == "start-mapping":
            await asyncio.to_thread(api.start_mapping, confirmed=True)
            return ok("Mapping started")

        if action == "discard-mapping":
            await asyncio.to_thread(api.call, "MappingService", "StopMapping",
                                    {"command": "MappingCommand_STOP_MAPPING"}, confirmed=True)
            return ok("Mapping discarded")

        if action == "save-mapping":
            name = str(d.get("name", "")).strip()
            if not 1 <= len(name) <= 40:
                raise ApiError(400, "Map name: 1-40 characters")
            mid = await asyncio.to_thread(api.save_mapping, name, confirmed=True)
            try:
                robot.maps = await asyncio.to_thread(api.list_maps)
            except RpcError:
                pass
            mid = mid or next((m["id"] for m in robot.maps if m["name"] == name), None)
            return ok(f"Saved as {name}", map_id=mid)

        if action == "set-working":
            mid = str(d.get("map_id") or "")
            if not mid:
                raise ApiError(400, "map_id is required")
            verified = await asyncio.to_thread(api.set_working_map, mid, confirmed=True)
            robot.working = mid if verified else await asyncio.to_thread(api.working_map)
            if verified:
                return ok(f"Working map is now {robot.map_name(mid)}", verified=True)
            return ok(f"Robot accepted but reports working map {robot.working}", verified=False)

        if action == "relocalize":
            mid = str(d.get("map_id") or robot.working or "")
            if not mid:
                raise ApiError(400, "No working map - set one first")
            if mid != robot.working:
                raise ApiError(400, "Set it as the working map first")
            await asyncio.to_thread(api.start_relocalization, mid, confirmed=True)
            robot.start_reloc(mid, how="global")             # the robot stops its localization before answering
            return ok("Relocalization started")

        if action == "stop-reloc":
            mid = (robot.reloc or {}).get("map_id") or robot.working
            if not mid:
                raise ApiError(400, "No working map")
            await asyncio.to_thread(api.stop_relocalization, mid, confirmed=True)
            if robot.reloc and not robot.reloc.get("ended"):
                robot.reloc["ended"], robot.reloc["result"] = time.time(), "stopped"
            return ok("Relocalization stopped")

        if action in ("navigate", "tour"):
            if cfg.get("read_only"):
                raise ApiError(403, "Read-only mode is on (Settings) - command not sent")
            if nav.busy() or active_trip():
                raise ApiError(409, "A trip is already running - stop it first")
            if not robot.ready_to_guide():
                missing = [t for o, t in robot.readiness() if not o]
                raise ApiError(409, "Not ready: " + "; ".join(missing))
            if action == "navigate":
                room = find_room(str(d.get("room", "")))
                stops, label = [dict(room, dwell=0)], room["name"]
            else:
                route = next((r for r in routes.list(robot.working) if r["name"] == str(d.get("route", ""))), None)
                if not route:
                    raise ApiError(404, f"Tour {d.get('route')} is not on the working map")
                stops = [dict(find_room(s["waypoint"]), dwell=s.get("dwell", 0)) for s in route["stops"]]
                label = route["name"]
            nav.start("trip" if action == "navigate" else "tour", label, stops)
            return ok(f"Guiding to {label}" if action == "navigate" else f"Tour {label} started")

        if action in ("nav-pause", "nav-resume"):
            t = active_trip()
            if not t:
                raise ApiError(409, "No guided trip is running")
            method = "ActionPause" if action == "nav-pause" else "ActionResume"
            await asyncio.to_thread(api.navigation_action, method, t["task_id"], confirmed=True)
            nav.set_paused(action == "nav-pause")
            return ok("Paused" if action == "nav-pause" else "Resumed")

        if action == "nav-cancel":                          # STOP: works in read-only mode too (aimdk.py)
            t = active_trip()
            job_tid = nav.job.get("task_id") if nav.busy() else None
            tid = job_tid or (t["task_id"] if t else robot.nav_task)   # read the running task BEFORE cancelling
            nav.cancel(end_trip=False)                      # no more goals; the robot's task stays followed...
            if str(tid or "0") == "0" and robot.nav_state not in ("RUNNING", "PAUSED"):
                return ok("Trip stopped - no robot task was running")
            await asyncio.to_thread(api.navigation_action, "ActionCancel", tid, confirmed=True)
            if t and not t.get("ended"):                    # ...until the robot took the cancel: a STOP that failed
                t["ended"], t["state"] = time.time(), "CANCELLED"   # keeps STOP on screen to press again
            return ok("Stop sent")

        if action == "relocalize-pose":
            # AgiBot's documented relocalization from a pose (X2 docs, SLAM page): "start_relocalization:<map_id>" on
            # /integrated_command, then the pose on /relocalization_pose - sent through the camera bridge on the robot.
            if cfg.get("read_only"):
                raise ApiError(403, "Read-only mode is on (Settings) - command not sent")
            if not robot.working:
                raise ApiError(400, "No working map - set one first")
            url = cfg.get("bridge_url") or ""
            if not url:
                raise ApiError(409, "No camera bridge set - the position goes to the robot through foxglove_bridge")
            try:
                x, y, yaw = float(d["x"]), float(d["y"]), float(d["yaw"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError(400, "Pose needs x, y (metres) and yaw (radians)") from exc
            if not all(math.isfinite(v) for v in (x, y, yaw)):
                raise ApiError(400, "Pose values must be numbers")
            mid = robot.working
            try:
                mv = await robot.map_view(mid)
            except RpcError as exc:
                raise ApiError(502, f"Can't read the working map to place the position: {exc}") from exc
            px = mapview.reloc_pixel(x, y, mv["meta"])
            if px is None:
                raise ApiError(400, "That position is outside the working map")
            u, v = px                                        # the robot reads map pixels, not metres
            before = await robot.read_loc_running()
            log.add("COMMAND", f"bridge {url}: start_relocalization:{mid} + /relocalization_pose map pixel ({u}, {v}) "
                               f"= x {x:.2f} m, y {y:.2f} m, facing {math.degrees(yaw):.0f} deg")
            try:
                await publish_reloc_pose(url, mid, u, v, yaw)
            except Exception as exc:
                log.add("FAILED", f"relocalize-pose: {exc.__class__.__name__}: {exc}")
                raise ApiError(502, f"Camera bridge {url}: {exc.__class__.__name__}: {exc}") from exc
            log.add("OK", "relocalize-pose sent")
            robot.start_reloc(mid, how="pose", running_before=before)
            await robot.read_loc_running()                   # stopped now = the robot took the command
            robot.set_pose(x, y, yaw, "set by operator")
            return ok("Position sent; the robot relocalizes from it")

        if action == "relocalize-at":
            # The robot's own global relocalization, with the operator's pose kept as the console's route start
            # (relocalize-pose above sends the pose itself to the robot).
            if not robot.working:
                raise ApiError(400, "No working map - set one first")
            try:
                x, y, yaw = float(d["x"]), float(d["y"]), math.radians(float(d.get("yaw_deg") or 0))
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError(400, "Pose needs x, y and yaw_deg") from exc
            await asyncio.to_thread(api.start_relocalization, robot.working, confirmed=True)
            robot.start_reloc(robot.working, how="global")
            robot.set_pose(x, y, yaw, "set by operator")
            return ok("Relocalization started; your position is used as the route start")

        raise ApiError(404, f"Unknown command {action}")

    # ------------------------------------------------- the robot's SLAM in 3D (Dashboard): /api/slam3d...
    from . import slam3d
    slam3d.add_routes(app, robot)

    # ------------------------------------------------- drive the robot from this PC (Teleop, Mapping): /api/teleop...
    from . import teleop as teleop_module
    teleop_module.add_routes(app, robot, cfg, log, nav, ApiError, ok, teleop=getattr(robot, "teleop", None))  # demo: simulated

    # ------------------------------------------------- X2 On-Prem inside the console (its page): /api/onprem...
    from . import onprem as onprem_module
    robot.onprem_svc = onprem_module.add_routes(app, cfg, log, ApiError, ok)
    robot.rooms = onprem_module.OnPremRooms(robot.rooms, robot)       # On-Prem's waypoints on its maps

    # ------------------------------------------------- LiDAR vs the map
    @app.get("/api/reloc/scan")
    def reloc_scan():
        """The latest LiDAR scan (level body frame, metres) and the robot's own pose estimate, for the overlay."""
        b, now = robot.bridge, time.time()
        scan = robot.fresh_scan(max_age=60.0) or []          # the robot stands still: a scan up to 1 min old still fits
        scan_at = robot.scan_pose()
        step = max(1, len(scan) // 700)
        sp = robot.fresh_slam(max_age=5.0) or robot.live_pose()   # the bridge's SLAM pose, else the robot's MQTT pose
        good_at = b.lidar[1] if b.lidar else 0.0
        return {
            "bridge": b.status,
            "points": [[round(x, 2), round(y, 2)] for x, y in scan[::step]],
            "scan_age": (now - b.scan2d[1]) if b.scan2d else None,
            # live bridge, but no LiDAR frame with points for 10 s (the robot sends empty frames, or none at all)
            "lidar_empty": b.status == "live" and now - b.connected_at > 10 and now - good_at > 10,
            "slam": {"x": sp["x"], "y": sp["y"], "yaw": sp["yaw"], "age": now - sp["at"]} if sp else None,
            # where the robot was when that sweep arrived: its points are drawn from there (the arrow at "slam")
            "scan_pose": {k: scan_at[k] for k in ("x", "y", "yaw")} if scan and scan_at else None,
            "match": robot.scan_match,
        }

    @app.post("/api/reloc/match")
    async def reloc_match(request: Request):
        """Fit the scan to the working map on this PC: "local" near the given pose, or "global" over the whole map."""
        d = await body_of(request)
        if not robot.working:
            raise ApiError(400, "No working map - set one first")
        scan = robot.fresh_scan(max_age=60.0)
        if not scan or len(scan) < 20:
            raise ApiError(409, "No LiDAR scan from the robot in the last 60 s")
        field = await robot.map_field(robot.working)
        if d.get("mode") == "global":
            r = await asyncio.to_thread(field.search, scan)
            if not r:
                raise ApiError(409, "The map has no free space to search")
        else:
            try:
                x, y, yaw = float(d["x"]), float(d["y"]), float(d["yaw"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError(400, "Pose needs x, y (metres) and yaw (radians)") from exc
            if d.get("mode") == "score":                       # just measure this pose (manual alignment)
                sc, _ = field.score(scan, x, y, yaw)
                r = (x, y, yaw, sc)
            else:
                r = await asyncio.to_thread(field.refine, scan, x, y, yaw)
        _, on = field.score(scan, r[0], r[1], r[2])
        return {"x": r[0], "y": r[1], "yaw": r[2], "score": round(r[3], 3), "on": round(on, 3), "points": len(scan)}

    # --------------------------------------------------------------- settings
    FIELDS = ("read_only", "api_host", "map_port", "pnc_port", "loc_state", "mqtt", "bridge_url",
              "planner", "plan_inflate_m", "plan_via_max_m")

    @app.get("/api/settings")
    def settings_get():
        return {k: cfg[k] for k in FIELDS} | {"version": __version__, "data_dir": str(config.DATA_DIR)}

    @app.post("/api/link")
    async def link_set(request: Request):
        """One click: use the LAN or the robot Wi-Fi addresses (the rest of the settings stay). Applies at once."""
        d = await body_of(request)
        k = str(d.get("link") or "")
        if k not in LINKS:
            raise ApiError(400, "Link must be 'lan' or 'wifi'")
        cfg.update(LINKS[k])
        config.save(cfg)
        return ok(f"Connected through the {LINK_NAMES[k]}", link=k, reachable=link_up.get(k), pc_wifi=dict(pc_net) or None)

    @app.post("/api/settings")
    async def settings_set(request: Request):
        d = await body_of(request)
        try:
            new = {
                "read_only": bool(d.get("read_only", cfg["read_only"])),
                "api_host": str(d.get("api_host", cfg["api_host"])).strip(),
                "map_port": int(d.get("map_port", cfg["map_port"])),
                "pnc_port": int(d.get("pnc_port", cfg["pnc_port"])),
                "loc_state": str(d.get("loc_state", cfg["loc_state"])).strip(),
                "mqtt": str(d.get("mqtt", cfg["mqtt"])).strip(),
                "bridge_url": str(d.get("bridge_url", cfg["bridge_url"])).strip(),
                "planner": str(d.get("planner", cfg["planner"])),
                "plan_inflate_m": float(d.get("plan_inflate_m", cfg["plan_inflate_m"])),
                "plan_via_max_m": float(d.get("plan_via_max_m", cfg["plan_via_max_m"])),
            }
        except (TypeError, ValueError) as exc:
            raise ApiError(400, f"Invalid setting: {exc}") from exc
        if not new["api_host"] or not 0 < new["map_port"] < 65536 or not 0 < new["pnc_port"] < 65536:
            raise ApiError(400, "Robot API host and ports are required")
        if new["planner"] not in ("console", "robot"):
            raise ApiError(400, "Planner must be 'console' or 'robot'")
        if not MIN_CLEARANCE_M <= new["plan_inflate_m"] <= 1.5 or not 2.0 <= new["plan_via_max_m"] <= 30.0:
            raise ApiError(400, f"Wall clearance {MIN_CLEARANCE_M}-1.5 m, longest leg 2-30 m")
        if new["read_only"] != bool(cfg["read_only"]):    # the operator changed it: no longer run.py's --read-only only
            cfg.pop("_read_only_session", None)
        cfg.update(new)
        config.save(cfg)
        return ok("Settings saved")

    # ---------------------------------------------------------------- joints and speaker (robot ROS 2 via the bridge)
    GET_VOLUME, SET_VOLUME = "/aimdk_5Fmsgs/srv/GetVolume", "/aimdk_5Fmsgs/srv/SetVolume"

    MODEL_TYPES = {".urdf": "application/xml", ".stl": "model/stl", ".dae": "model/vnd.collada+xml", ".obj": "text/plain"}

    @app.get("/api/robot-model/{path:path}")
    def robot_model_file(path: str):
        """The robot's URDF and its meshes for the Joints page 3D view: this PC's copy (data/robot_model) first, then
        the repository's. Only files inside those folders, only model types; nothing from the robot."""
        for root in model_roots():
            root = root.resolve()
            f = (root / path).resolve()
            if root in f.parents and f.is_file() and f.suffix.lower() in MODEL_TYPES:
                return FileResponse(f, media_type=MODEL_TYPES[f.suffix.lower()], headers={"Cache-Control": "max-age=3600"})
        raise ApiError(404, "No such robot model file on this PC")

    @app.get("/api/joints")
    def joints():
        """Joint positions, speeds and torques per body part, plus motor temperatures. Asking keeps the joint
        subscriptions open (JOINT_HOLD); the Joints page asks every second."""
        b, now = robot.bridge, time.time()
        b.joints_wanted_until = now + JOINT_HOLD
        return {"bridge": b.status, "typed": GET_VOLUME in b.services,     # bridge started with the robot's msgs
                "groups": {g: v | {"age": round(now - v["at"], 1)} for g, v in b.joints.items()},
                "motors": {n: v | {"age": round(now - v["at"], 1)} for n, v in b.motors.items()},
                "model": model_figure(b.joints)}

    def model_figure(groups):
        """Where each joint is now, from the robot's URDF (model_roots) and its joint angles; None without a URDF."""
        found = root = None
        for root in model_roots():
            try:
                found = robotmodel.load(root)
            except (OSError, ValueError, ET.ParseError):
                found = None
            if found:
                break
        if not found:
            return None
        path, model = found
        q = {j["name"]: j["position"] for g in groups.values() for j in g["joints"] if j.get("position") is not None}
        p = model.pose(q)
        r3 = lambda v: [round(x, 3) for x in v]                    # noqa: E731
        try:                                                        # the 3D view loads the URDF and its meshes from here
            rel = path.resolve().relative_to(root.resolve()).as_posix()
            url = "/api/robot-model/" + "/".join(quote(part) for part in rel.split("/"))
        except ValueError:
            url = None
        return {"file": path.name, "name": model.name, "url": url,
                "joints": {n: r3(v["xyz"]) for n, v in p["joints"].items() if v["moving"]},
                "bones": [[r3(f), r3(t)] for f, t, _ in p["bones"]],
                "matched": len(set(q) & set(model.moving)), "moving": len(model.moving)}

    async def bridge_call(name, request):
        try:
            return await call_service(robot.bridge, name, request)
        except RuntimeError as exc:
            raise ApiError(502, f"Camera bridge: {exc}") from exc

    @app.get("/api/volume")
    async def volume_get():
        """The built-in speaker's volume (0-100): from the robot's volume topic, else asked with GetVolume."""
        v = robot.bridge.volume
        if not v or time.time() - v["at"] > 120:
            r = await bridge_call(GET_VOLUME, {})
            robot.bridge.volume = v = {"value": int(r.get("audio_volume", 0)), "at": time.time()}
        return {"volume": v["value"], "age": round(time.time() - v["at"], 1)}

    @app.post("/api/volume")
    async def volume_set(request: Request):
        d = await body_of(request)
        try:
            want = int(d.get("volume"))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "Volume must be a number 0-100") from exc
        if not 0 <= want <= 100:
            raise ApiError(400, "Volume must be 0-100")
        if cfg.get("read_only"):
            raise ApiError(403, "Read-only mode is on (Settings) - command not sent")
        log.add("COMMAND", f"SetVolume {want} (bridge)")
        try:
            r = await bridge_call(SET_VOLUME, {"audio_volume": want})
        except ApiError as exc:
            log.add("FAILED", f"SetVolume: {exc.message}")
            raise
        got = int(r.get("audio_volume", want))
        robot.bridge.volume = {"value": got, "at": time.time()}
        log.add("OK", f"SetVolume: speaker at {got}")
        return ok(f"Speaker volume {got}", volume=got)

    # ----------------------------------------------------------- voice test (Assistant page; no walking)
    PLAY_TTS = "/aimdk_5Fmsgs/srv/PlayTts"
    TTS_STATES = {1: "begin", 2: "playing", 3: "end", 4: "stopped", 5: "error", 6: "queued", 7: "not queued"}

    @app.get("/api/voice")
    def voice_get():
        """Speaking and listening test state: the bridge, the robot's speech service, the PC's speech-to-text."""
        b = robot.bridge
        recent = [s | {"state": TTS_STATES.get(s["status"], str(s["status"]))} for s in b.tts_status if s["at"] > time.time() - 300]
        listen = dict(voice)
        if "versions" in listen:
            listen["versions"] = [dict(v) for v in listen["versions"]]
        return {"bridge": b.status, "connected": b.ws is not None, "tts": PLAY_TTS in b.services, "spoken": recent[-12:],
                "asr": asr.info(), "listen": listen, "transcript": [dict(t) for t in transcript[-30:]]}

    @app.post("/api/voice/say")
    async def voice_say(request: Request):
        """The robot says this sentence (its own text-to-speech, PlayTts). No movement."""
        d = await body_of(request)
        text = str(d.get("text") or "").strip()
        if not text:
            raise ApiError(400, "Type what the robot should say")
        if len(text) > 300:
            raise ApiError(400, "At most 300 characters at a time")
        if cfg.get("read_only"):
            raise ApiError(403, "Read-only mode is on (Settings) - command not sent")
        trace, r = await robot_say(text, interrupt=bool(d.get("interrupt")))
        return ok("Sent to the robot's speech", trace_id=trace, reply=json_safe(r))

    async def robot_say(text, interrupt=False, log_as=None):
        """The robot says this (its own text-to-speech, PlayTts through the bridge) -> (trace id, reply). interrupt:
        cut in on speech of the same priority (AimDK: true interrupts, false queues behind it). log_as: what the
        activity log says instead of the text (a greeting names no one's clothes there)."""
        trace = f"x2c-{int(time.time() * 1000)}"
        robot.bridge.tts_wanted_until = time.time() + 120        # follow /interaction/tts_status for the answer
        log.add("COMMAND", f"PlayTts {log_as or repr(text[:80])} (bridge)")
        try:
            r = await bridge_call(PLAY_TTS, {"tts_req": {"text": text, "priority_level": {"value": 6}, "domain": "x2-console",
                                                         "trace_id": trace, "is_interrupted": bool(interrupt)}})
        except ApiError as exc:
            log.add("FAILED", f"PlayTts: {exc.message}")
            raise
        return trace, r

    def json_safe(v):
        if isinstance(v, dict):
            return {k: json_safe(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [json_safe(x) for x in v]
        return v.hex() if isinstance(v, (bytes, bytearray)) else v

    def write_wav(path, mono, rate):
        import wave

        import numpy as np
        path.parent.mkdir(parents=True, exist_ok=True)
        pcm = (np.clip(mono, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)

    VOICE_FILES = {"clean": "clean.wav", "raw": "raw.wav", "robot": "robot.wav", "pc": "pc.wav"}
    TRANSCRIPT_MAX = 50

    def log_transcript(source, text, took, secs, answer, level=None):
        """Keep what was heard for the Assistant page's transcript (the activity log keeps it too)."""
        m = (answer or {}).get("match") or {}
        entry = {"at": time.time(), "source": source, "heard": text, "wake": heard_wake(text), "room": m.get("room"),
                 "ambiguous": m.get("ambiguous"),
                 "action": answer["action"] if answer else ("nothing heard" if not text else "no working map"),
                 "took": took, "secs": round(secs, 1), "level": level}
        transcript.append(entry)
        del transcript[:-TRANSCRIPT_MAX]
        return dict(entry)

    # ------------------------------------------- voice commands and trip speech (the Assistant page's switches)
    vc_status = {"state": "off", "detail": "", "heard_at": None, "agibot_at": None, "failed": "", "audio_at": None,
                 "mic_source": None}     # mic_source: "built-in" | "external" (the robot's GetMicSourceRequest / topic)
    GET_MIC_SOURCE = "/aimdk_5Fmsgs/srv/GetMicSourceRequest"

    def mic_source_of(msg):
        """GetMicSourceRequest's answer or a MicSourceChange message -> "built-in" (0) / "external" (non-zero) / None.
        AimDK docs: mic_source 0 = built-in mic, non-zero = external mic."""
        if isinstance(msg, dict):
            for k, v in msg.items():
                if "source" in str(k).lower() and isinstance(v, (int, float)) and not isinstance(v, bool):
                    return "built-in" if int(v) == 0 else "external"
            for v in msg.values():
                found = mic_source_of(v)
                if found:
                    return found
        return None

    async def read_mic_source():
        """Which mic the robot uses now (a read-only service call), shown on the Assistant page."""
        try:
            got = mic_source_of(await bridge_call(GET_MIC_SOURCE, {}))
            if got:
                vc_status["mic_source"] = got
        except ApiError:
            pass                                            # older robot software or no message types: unknown
    vc_bursts = []                      # [[start, end]]: AgiBot's own assistant hearing someone, or speaking
    app.state.voice_ear = MicEar()      # a new one for each connection to the robot's microphones (voice_loop)

    def x2_selected():
        return cfg.get("robot", "x2") == "x2"

    def agibot_heard(t0, t1):
        """Did AgiBot's own assistant hear (or answer) around this stretch? Then it's that conversation, not reception."""
        return any(a - 1.0 <= t1 and t0 <= b + 1.0 for a, b in vc_bursts)

    own_playing = set()                 # trace ids of the console's own lines the robot is saying now
    OWN_TAIL_S = 0.1                    # after the robot reports its speech ended (the mics mute 180 ms more anyway)

    def note_agibot(topic, msg, now):
        """The robot's speech status and AgiBot's own audio, fed by the voice loop and the greeting loop (whichever
        runs). The console's own lines: when the robot really starts and stops saying them - the "still talking"
        window the voice commands wait out (estimated from the text, it was ~1 s too long and dropped quick answers,
        robot test 2026-12-16). AgiBot's audio, or its speech starting or playing: its assistant is in a conversation."""
        if topic == TTS_STATUS:
            trace, st = str(msg.get("trace_id", "")), int((msg.get("tts_status") or {}).get("value", 0))
            if trace.startswith("x2c-"):
                if st in (1, 2) and trace not in own_playing:
                    own_playing.add(trace)
                    agent.speaking_until = max(agent.speaking_until, now + speech_s(msg.get("text", "")))
                elif st in (3, 4, 5, 7):                 # end, stopped, error, not queued
                    own_playing.discard(trace)
                    if not own_playing:
                        agent.speaking_until = min(agent.speaking_until, now + OWN_TAIL_S)
                return
            if st not in (1, 2):
                return                                   # speech ending
        if vc_bursts and now - vc_bursts[-1][1] < 1.5:       # AgiBot hearing someone, or answering
            vc_bursts[-1][1] = max(vc_bursts[-1][1], now)
        else:
            vc_bursts.append([now, now])
            del vc_bursts[:-50]
        vc_status["agibot_at"] = now

    def guide_problem():
        """Why the robot can't guide a visitor now ("" when it can): the same checks as the Go button."""
        if not x2_selected():
            return "the D1 EDU is selected"
        if cfg.get("read_only"):
            return "read-only mode is on"
        if nav.busy() or active_trip():
            return "a trip is running"
        if not robot.ready_to_guide():
            return "not ready: " + "; ".join(t for o, t in robot.readiness() if not o)
        return ""

    async def voice_guide(name):
        why = guide_problem() or ("" if helper.config()["voice"] else "voice commands were switched off")
        if why:                                              # checked again at the last moment: the yes took seconds
            raise RuntimeError(why)
        room = find_room(name)
        if robot.onprem_mode():                              # our own way-finding (Teleop switched on for it)
            await app.state.onprem_go(room["name"])
            log.add("COMMAND", f"Voice command: walking to {room['name']} with On-Prem (the visitor said yes)")
            return
        job = nav.start("trip", room["name"], [dict(room, dwell=0)])
        job["by_voice"] = True                               # its go line was said already (trip speech)
        log.add("COMMAND", f"Voice command: guiding to {room['name']} (the visitor said yes)")

    async def voice_stt(audio):
        # one fast pass of the Thai model, no hint (asr.transcribe_command) - the listening tests use the same
        async with asr_lock:
            return await asyncio.to_thread(asr.transcribe_command, audio)

    async def voice_say_line(line):
        if cfg.get("read_only"):
            raise RuntimeError("read-only mode is on")
        await robot_say(line, interrupt=True)                # cut in on the robot assistant's own answer

    def voice_log(text, took, secs, r):
        """Only utterances the robot answered come here (voicecmd.VoiceAgent): the rest is counted, not kept."""
        log_transcript("voice", text, took, secs, {"action": r["action"], "match": r.get("match")})
        log.add("INFO", f'Voice command: "{text[:80]}" - {r["action"]}')

    agent = app.state.voice_agent = VoiceAgent(
        voice_stt, voice_say_line, guide_problem, voice_guide,
        lambda: helper.phrases_for(robot.working, room_names(robot.working)) if robot.working else {}, helper.reply, voice_log,
        walking=lambda: nav.busy() or active_trip() is not None, speech=getattr(asr, "speech_seconds", None),
        agibot=agibot_heard)
    app.state.note_agibot = note_agibot  # tests feed it speech-status messages

    def assistant_live():
        d = agent.dialog
        return dict(vc_status) | {"dialog": d.state, "room": d.room, "dropped": agent.dropped, "skipped": dict(agent.skipped),
                                  "source": "robot mics, no wake word",
                                  "greet": dict(greet_status, greeted_hour=sum(1 for t in greet_status["greeted"] if time.time() - t < 3600),
                                                last_greet=(greet_status["greeted"] or [None])[-1], rules=greeter.config()),
                                  "walking": nav.busy(),
                                  "recent": list(agent.recent)[-15:],      # what became of each utterance (no words)
                                  # which mic, its layout and levels: built-in 4 + 2, or external 1 + 1 (AimDK docs)
                                  "mic": app.state.voice_ear.stats() | {
                                      "source": vc_status["mic_source"],
                                      "audio_age": round(time.time() - vc_status["audio_at"], 1) if vc_status["audio_at"] else None},
                                  "waiting_s": round(max(0.0, CONFIRM_S - (time.time() - d.since)), 1) if d.state == "confirming" else None}

    async def voice_loop():
        """While the Voice commands switch is on, the X2 is selected and the bridge is live: the robot's microphones on
        a connection of their own -> MicEar -> utterances -> the agent, one at a time and in order (voicecmd.py).
        AgiBot's own audio and speech on the same connection only say when its assistant is in a conversation."""
        queue = asyncio.Queue()             # ("whole", utterance) or ("partial", utterance so far, its MicEar)
        partial = {"pending": False, "at": 0.0}

        def stop_listening():
            """Switched off (or the bridge gone): nothing queued is acted on, and no question is still waiting."""
            while not queue.empty():
                queue.get_nowait()
            if agent.dialog.state != "idle":
                agent.dialog.reset()

        async def worker():
            while True:
                kind, u, *ear = await queue.get()
                if not wanted():                             # said before the switch went off: not acted on
                    stop_listening()
                    continue
                if kind == "partial":                        # a look at an answer still being spoken
                    partial["pending"] = False
                    try:
                        if agent.dialog.state == "confirming" and await agent.check_partial(u) is not None:
                            ear[0].drop()                    # answered: the rest of that utterance isn't needed
                    except Exception as exc:  # noqa: BLE001 - the whole utterance still comes
                        vc_status["failed"] = f"{exc.__class__.__name__}: {exc}"
                    continue
                while queue.qsize() > 3 and agent.dialog.state == "idle":      # fallen behind (CPU): the newest count
                    agent.skipped["noise"] += 1
                    kind, u, *ear = queue.get_nowait()
                    if kind == "partial":
                        partial["pending"] = False
                if kind == "partial":
                    continue
                try:
                    await agent.handle(u)
                    vc_status["failed"] = ""
                except Exception as exc:  # noqa: BLE001 - keep listening; the Assistant page shows why
                    vc_status["failed"] = f"{exc.__class__.__name__}: {exc}"
                    log.add("FAILED", f"Voice command: {exc.__class__.__name__}: {exc}")

        def on_message(topic, msg, now):
            if topic == MIC_SOURCE:                          # the robot switched mics (built-in <-> external)
                got = mic_source_of(msg)
                if got and got != vc_status["mic_source"]:
                    log.add("INFO", f"The robot now listens with its {got} microphone")
                vc_status["mic_source"] = got or vc_status["mic_source"]
                return
            if topic == MIC_TOPIC:
                (_, _, raw), fmt = mic_piece(msg, now)
                vc_status["audio_at"] = now
                ear = app.state.voice_ear
                answer = agent.dialog.state == "confirming"
                ear.end_frames, ear.max_s = (EAR_END_ANSWER, EAR_MAX_ANSWER_S) if answer else (EAR_END, EAR_MAX_S)
                for u in ear.feed(now, raw, fmt["channels"], fmt["mics"], fmt["rate"]):
                    vc_status["heard_at"] = now
                    queue.put_nowait(("whole", u))
                # waiting for yes / no: look at the answer before it ends - at once when it is "ใช่", however much
                # others talk around it (on the GPU only: a CPU pass takes ~3 s)
                if (answer and not partial["pending"] and now - partial["at"] >= PARTIAL_EVERY_S
                        and getattr(asr, "device", "CPU") == "GPU"):
                    u = ear.partial()
                    if u is not None:
                        partial.update(pending=True, at=now)
                        queue.put_nowait(("partial", u, ear))
                return
            note_agibot(topic, msg, now)

        def on_idle(now):
            agent.tick(now)

        def wanted():
            return (helper.config()["voice"] and x2_selected() and robot.bridge.status == "live"
                    and not cfg.get("read_only"))

        w, warmed = asyncio.create_task(worker()), False
        try:
            while True:
                if not wanted():
                    stop_listening()
                    on = helper.config()["voice"]
                    vc_status.update(state="off" if not on else "waiting", detail="" if not on else (
                        "the D1 EDU is selected" if not x2_selected() else
                        "read-only mode is on (Settings)" if cfg.get("read_only") else "waiting for the robot's bridge"))
                    on_idle(time.time())
                    await asyncio.sleep(1.0)
                    continue
                if not asr_module.installed():
                    vc_status.update(state="error", detail="speech-to-text isn't installed on this PC - run "
                                     "Start-AgiBot-Console.bat again (it installs requirements.txt)")
                    await asyncio.sleep(5.0)
                    continue
                if not warmed:                                   # load the speech model now, not on the first visitor
                    warmed = True
                    vc_status.update(state="waiting", detail="loading the speech-to-text model")
                    load = getattr(asr, "_load_thai", None) if getattr(asr, "thai_ready", lambda: False)() else getattr(asr, "_load", None)
                    try:
                        if load:
                            await asyncio.to_thread(load)
                    except Exception as exc:  # noqa: BLE001 - it loads again on first use
                        log.add("FAILED", f"Voice commands: loading speech-to-text: {exc.__class__.__name__}: {exc}")
                vc_status.update(state="listening", detail="")
                app.state.voice_ear = MicEar()                   # half an utterance from before a reconnect is dropped
                t = asyncio.create_task(read_mic_source())
                running.add(t)
                t.add_done_callback(running.discard)
                try:
                    await stream_topics(cfg["bridge_url"], (MIC_TOPIC, ROBOT_AUDIO, TTS_STATUS, MIC_SOURCE), on_message,
                                        wanted, on_idle=on_idle, required=MIC_TOPIC)
                except Exception as exc:  # noqa: BLE001 - try again shortly
                    vc_status.update(state="error", detail=(
                        "the bridge doesn't offer the robot's microphones - start it with the robot's message types"
                        if "doesn't offer" in str(exc) else f"{exc.__class__.__name__}: {exc}"))
                    await asyncio.sleep(10.0)
        finally:
            w.cancel()

    # ------------------------------------------------------- face greeting (the Assistant page's switch; speech only)
    FACE_MODEL = config.DATA_DIR / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"
    greeter = Greeter()
    greet_status = {"state": "off", "detail": "", "people": 0, "nearest": None, "reason": "", "greeted": [], "frames": 0,
                    "last_line": "", "gestured": [], "gesture_note": ""}
    PRESET_MOTION = "/aimdk_5Fmsgs/srv/SetMcPresetMotion"
    GESTURE_EVERY_S = 600.0             # a bow or wave at most this often: the robot's joints and battery
    face_det = {"det": None}

    GUIDED_QUIET_S = 60.0               # after a trip ends: the visitor just guided is standing there - no "welcome"

    def greet_busy(speaking_ok=False):
        """Why not greet now ("" when free): guiding, just guided someone, talking with a visitor, speaking, AgiBot in
        a conversation, the D1 selected. speaking_ok: the robot's own greeting line may still be playing."""
        now = time.time()
        if not x2_selected():
            return "the D1 EDU is selected"
        if nav.busy() or active_trip() or robot.nav_state in ("RUNNING", "PAUSED"):
            return "guiding a visitor"
        ended = (nav.job or {}).get("ended")
        if ended and now - ended < GUIDED_QUIET_S:
            return "just guided a visitor"
        if agent.dialog.state == "confirming":
            return "talking with a visitor"
        if not speaking_ok and now < agent.speaking_until:
            return "speaking"
        if vc_bursts and now - vc_bursts[-1][1] < 15:
            return "AgiBot's assistant is in a conversation"
        return ""

    async def greet_once(faces, now=None):
        """One look: the faces in the newest front-camera frame -> greet (the robot says the greet line) or not."""
        now = time.time() if now is None else now
        greeter.rules.hours = tuple(helper.config()["greet_hours"])
        why = greet_busy()
        d = greeter.update(faces, now, busy=bool(why))
        if why and d["reason"] == "the robot is busy":
            d["reason"] = f"not now: {why}"
        greet_status.update(people=d["people"], nearest=d.get("nearest"), reason=d["reason"], at=now)
        if d["greet"]:
            c = helper.config()
            colour = d.get("colour") if c["greet_colour"] else None
            line = helper.reply("greet_colour").replace("{colour}", colour) if colour else helper.reply("greet")
            greet_status["greeted"] = (greet_status["greeted"] + [now])[-200:]
            greet_status["last_line"] = line
            agent.spoke(line)                                # the mics take its echo for the robot
            try:                                             # queued behind other speech, not cutting it off; the log
                await robot_say(line, interrupt=False,       # says a visitor was greeted, not what they wore
                                log_as="greeting a visitor" + (" (shirt colour)" if colour else ""))
            except ApiError as exc:
                greet_status["gesture_note"] = f"the greeting wasn't said: {exc.message}"
                return d
            await greet_gesture(c["greet_gesture"], now)
        return d

    def gesture_problem(kind):
        """Why not bow / wave now ("" when it may): checked right before the command, after the greeting line."""
        snap = robot.live.snapshot()
        mode = snap.get("mode")
        if cfg.get("read_only"):
            return "read-only mode is on"
        if snap.get("status") != "online" or time.time() - (snap.get("last_at") or 0) > 10:
            return "the robot's live state (MQTT) isn't coming in, so its motion mode is unknown"
        if mode != "STAND_DEFAULT":
            return f"the robot is in {mode or 'an unknown mode'}, not Stable Stand"
        why = greet_busy(speaking_ok=True)
        return f"not now: {why}" if why else ""

    async def greet_gesture(kind, now):
        """The bow (or gentle wave) with a greeting: AimDK preset motion 3001 / 3007, area 11 - only in Stable Stand
        (STAND_DEFAULT, as AimDK requires), not interrupting another motion, at most every GESTURE_EVERY_S."""
        pm = GESTURES.get(kind)
        if not pm or cfg.get("read_only"):
            return None
        last = (greet_status["gestured"] or [-1e9])[-1]
        why = gesture_problem(kind)
        if why:
            greet_status["gesture_note"] = f"no {kind}: {why}"
            return None
        if now - last < GESTURE_EVERY_S:
            greet_status["gesture_note"] = f"no {kind}: the last one was {now - last:.0f} s ago (at most every {GESTURE_EVERY_S / 60:.0f} min)"
            return None
        greet_status["gestured"] = (greet_status["gestured"] + [now])[-50:]
        log.add("COMMAND", f"Greeting gesture: {kind} (preset motion {pm[0]}, area {pm[1]})")
        try:
            r = await bridge_call(PRESET_MOTION, {"motion": {"value": pm[0]}, "area": {"value": pm[1]}, "interrupt": False})
            code = (((r or {}).get("response") or {}).get("header") or {}).get("code")
            greet_status["gesture_note"] = f"{kind} sent (robot answer code {code})"
            log.add("OK" if code == 0 else "FAILED", f"Greeting gesture {kind}: robot answered code {code}")
            return code
        except ApiError as exc:
            greet_status["gesture_note"] = f"{kind} failed: {exc.message}"
            log.add("FAILED", f"Greeting gesture {kind}: {exc.message}")
            return None

    app.state.greet_once = greet_once
    FACE_MODEL_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"
                      "face_detection_yunet_2023mar.onnx")

    def fetch_face_model():
        """OpenCV's YuNet face model (Apache 2.0, OpenCV's model zoo) into data/models/yunet, once - checked to be the ONNX
        model and not an error page before it is kept."""
        import urllib.request
        with urllib.request.urlopen(FACE_MODEL_URL, timeout=30) as r:
            data = r.read(2_000_000)
        if len(data) < 100_000 or b"pytorch" not in data[:64]:
            raise ValueError("the download isn't the face model")
        FACE_MODEL.parent.mkdir(parents=True, exist_ok=True)
        tmp = FACE_MODEL.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(FACE_MODEL)
        log.add("INFO", f"Downloaded the face model ({len(data) // 1024} KB) to {FACE_MODEL}")

    async def greet_loop():
        """Greet faces switch: the head-centre camera (eye height; the "front RGB-D" one looks at the floor) on a
        connection of its own - it sends ~29 frames a second; the newest is looked at about 5 times a second, off the
        event loop."""
        topic = CAMERAS[GREET_CAMERA]
        latest = {"jpeg": None, "at": 0.0}

        def on_message(t, msg, now):
            if t != topic:                                   # AgiBot's audio / speech: its assistant's conversation
                note_agibot(t, msg, now)
                return
            latest["jpeg"], latest["at"] = msg.get("data"), now
            greet_status["frames"] += 1

        def wanted():
            return (helper.config()["greet"] and x2_selected() and robot.bridge.status == "live"
                    and not cfg.get("read_only"))

        while True:
            if not wanted():
                on = helper.config()["greet"]
                greet_status.update(state="off" if not on else "waiting", detail="" if not on else (
                    "the D1 EDU is selected" if not x2_selected() else
                    "read-only mode is on (Settings)" if cfg.get("read_only") else "waiting for the robot's bridge"))
                await asyncio.sleep(1.0)
                continue
            if face_det["det"] is None:
                if not FACE_MODEL.exists():
                    greet_status.update(state="waiting", detail="downloading the face model (OpenCV YuNet, ~230 KB)")
                    try:
                        await asyncio.to_thread(fetch_face_model)
                    except Exception as exc:  # noqa: BLE001 - offline: say how to get it
                        greet_status.update(state="error", detail=f"the face model isn't on this PC and couldn't be downloaded "
                                            f"({exc.__class__.__name__}) - see the README")
                        await asyncio.sleep(30.0)
                        continue
                try:
                    face_det["det"] = await asyncio.to_thread(YuNetDetector, FACE_MODEL)
                except Exception as exc:  # noqa: BLE001 - e.g. OpenCV not installed
                    greet_status.update(state="error", detail=f"face detector: {exc.__class__.__name__}: {exc}")
                    await asyncio.sleep(10.0)
                    continue
            greet_status.update(state="watching", detail="")
            stream = asyncio.create_task(stream_topics(cfg["bridge_url"], (topic, TTS_STATUS, ROBOT_AUDIO), on_message,
                                                       wanted, required=topic))
            try:
                seen = 0.0
                while not stream.done():
                    await asyncio.wait({stream}, timeout=0.2)
                    if latest["at"] > seen and time.time() - latest["at"] < 1.0:
                        seen = latest["at"]
                        faces = await asyncio.to_thread(face_det["det"].detect, latest["jpeg"])
                        await greet_once(faces, seen)
                if not stream.cancelled() and stream.exception():
                    raise stream.exception()
            except Exception as exc:  # noqa: BLE001 - try again shortly
                greet_status.update(state="error", detail=f"{exc.__class__.__name__}: {exc}")
                await asyncio.sleep(10.0)
            finally:
                stream.cancel()

    async def trip_speech_loop():
        """Speak during trips switch: the go / during / arrive / busy lines as a trip goes (voicecmd.TripSpeech). A trip
        a voice command started says "busy" when it fails even with the switch off: the visitor was told to follow."""
        speech = TripSpeech()
        while True:
            await asyncio.sleep(0.5)
            try:
                job = nav.job
                due = speech.update(job, time.time())            # followed even when off: no old lines when turned on
                if not due or cfg.get("read_only") or robot.bridge.status != "live" or not x2_selected():
                    continue
                speak = helper.config()["speak"]
                for key, room in due:
                    if speak or (key == "busy" and (job or {}).get("by_voice")):
                        await agent.say_key(key, room)
            except Exception as exc:  # noqa: BLE001 - never stop following trips
                log.add("FAILED", f"Trip speech: {exc.__class__.__name__}: {exc}")

    def decode_sound(data):
        return asr_module.decode(data)

    def prepare_sound(chunks, info, robot_msgs):
        """The versions a listening test compares (numpy work, run in a thread), each also written as a WAV file:
        robot - AgiBot's own cleaned sound, when its assistant was listening at the time: it comes first, as the clearest
        (its echo cancelling takes the robot's own voice out; the English request came through word for word, 12-16);
        clean - every chunk at its robot stamp, gaps patched, the robot's own voice cut (its speaker reference channels),
        the 4 mics together, noise cut, highs lifted (voicefx); raw - the loudest mic joined as it came."""
        from . import voicefx
        s = mic_audio(chunks, info)
        rate = s["rate"]
        mics, muted = voicefx.mute_robot_voice(s["mics"], s["refs"], rate)
        vers = [("clean", "Cleaned on this PC: gaps patched, " + (f"the robot's own voice cut ({muted:.1f} s), " if muted else "")
                 + "4 mics together, noise cut, highs lifted", voicefx.clean(voicefx.resample(mics, rate))),
                ("raw", "Before: the loudest mic as it arrived", voicefx.resample(s["raw"], rate))]
        if robot_msgs:
            x, missing = robot_sound(robot_msgs)
            if len(x) >= 1600:
                vers.insert(0, ("robot", "The robot's own cleaned sound (AgiBot, its assistant was listening)"
                                + (f" - {missing} pieces missing on the way" if missing else ""), voicefx.normalize(x)))
        out = []
        for key, label, x in vers:
            write_wav(config.DATA_DIR / "voice" / VOICE_FILES[key], x, 16000)
            out.append(({"key": key, "label": label, "secs": round(len(x) / 16000, 1), "highs": voicefx.highs(x),
                         "pending": True}, x))
        return s, out

    async def run_listen(secs):
        b = robot.bridge
        vers = []
        try:
            chunks, info, robot_msgs = [], {}, []
            if cfg.get("bridge_url") and b.status == "live":       # a connection of its own: nothing lost on the way
                try:
                    chunks, info, robot_msgs = await record_audio(cfg["bridge_url"], secs + 1.0)
                    info = info or {}
                except Exception as exc:  # noqa: BLE001 - fall back to the main connection
                    log.add("INFO", f"listening test: own connection failed ({exc.__class__.__name__}), using the main one")
            if not chunks:                                        # the main bridge connection
                b.mic_chunks, b.mic_info, b.robot_audio = [], None, []
                b.mic_wanted_until = time.time() + secs + 1.0      # + 1 s: the subscription takes a moment to start
                end = time.time() + secs + 1.0
                while time.time() < end:
                    await asyncio.sleep(0.1)
                b.mic_wanted_until = 0.0
                chunks, info, robot_msgs = list(b.mic_chunks), dict(b.mic_info or {}), list(b.robot_audio)
            if not chunks:
                raise RuntimeError("No sound came from the robot's microphones. Start the bridge with the robot's message "
                                   "types (Joints page shows the command) and try again.")
            s, vers = await asyncio.to_thread(prepare_sound, chunks, info, robot_msgs)
            got = s["received"] + s["lost"]
            mic_secs = next(v["secs"] for v, _ in vers if v["key"] == "clean")      # how long the robot's mics recorded
            voice.update(state="transcribing", level=s["level"], mic=s["mic"], recorded=mic_secs, audio=True,
                         lost={"chunks": s["lost"], "of": got, "pct": round(100 * s["lost"] / got, 1) if got else 0.0},
                         robot_msgs=len(robot_msgs), versions=[dict(v) for v, _ in vers])
            first, x = vers[0]
            async with asr_lock:                                   # the same fast Thai pass as the live voice commands
                text, took = (await asyncio.to_thread(asr.transcribe_command, x))[:2]
            first.update(heard=text, took=took, wake=heard_wake(text), pending=False, language=getattr(asr, "last_language", "th"))
            answer = await asyncio.to_thread(live_answer, text) if text and robot.working else None
            log_transcript("robot", text, took, first["secs"], answer, s["level"])
            voice.update(state="done", heard=text, took=took, wake=heard_wake(text), answer=answer, ended=time.time(),
                         comparing=len(vers) > 1, versions=[dict(v) for v, _ in vers])
            log.add("OK", "listening test: speech heard (shown on the Assistant page)" if text else "listening test: nothing heard")
        except Exception as exc:  # noqa: BLE001 - shown on the page
            voice.update(state="error", error=str(exc) or exc.__class__.__name__, ended=time.time(), comparing=False)
            return
        finally:
            b.mic_wanted_until, b.mic_chunks, b.robot_audio = 0.0, [], []
        for v, x in vers[1:]:                                       # the same words through the other versions
            try:
                async with asr_lock:
                    text, took = (await asyncio.to_thread(asr.transcribe_command, x))[:2]
                v.update(heard=text, took=took, wake=heard_wake(text), pending=False, language=getattr(asr, "last_language", "th"))
            except Exception as exc:  # noqa: BLE001 - shown next to that version
                v.update(error=str(exc) or exc.__class__.__name__, pending=False)
            voice["versions"] = [dict(w) for w, _ in vers]
        voice.update(comparing=False)

    @app.post("/api/voice/listen")
    async def voice_listen(request: Request):
        """Record the robot's microphones for a few seconds, turn the speech into text on this PC the way the live
        voice commands do, and show what the robot would do. A test only: nothing is sent to the robot, no trip starts."""
        d = await body_of(request)
        try:
            secs = max(2.0, min(15.0, float(d.get("seconds") or 6)))
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "seconds must be a number") from exc
        if voice.get("state") in ("recording", "transcribing") or voice.get("comparing"):
            raise ApiError(409, "A listening test is still running")
        if robot.bridge.ws is None:
            raise ApiError(502, "Camera bridge: not connected - the microphones come through it (start it from the Joints page)")
        if not asr_module.installed():
            raise ApiError(400, NO_STT)
        voice.clear()
        voice.update(state="recording", started=time.time(), seconds=secs)
        t = asyncio.create_task(run_listen(secs))
        running.add(t)                                      # kept referenced until it ends
        t.add_done_callback(running.discard)
        return ok(f"Listening for {secs:.0f} s - speak to the robot", seconds=secs)

    @app.post("/api/voice/transcribe")
    async def voice_transcribe_pc(request: Request):
        """Speech from this PC's microphone (recorded by the browser, sent as the raw audio file) -> text and what the
        robot would do, the way the live voice commands hear it. Nothing is sent to the robot."""
        import numpy as np
        if not asr_module.installed():
            raise ApiError(400, NO_STT)
        data = await request.body()
        if not data:
            raise ApiError(400, "No sound came from the microphone")
        if len(data) > 8_000_000:
            raise ApiError(400, "That recording is too long - keep it under a minute")
        try:
            audio = await asyncio.to_thread(decode_sound, data)
        except Exception as exc:  # noqa: BLE001 - shown on the page
            raise ApiError(400, f"Couldn't read that recording ({exc.__class__.__name__})") from exc
        secs = len(audio) / 16000
        if secs < 0.3:
            raise ApiError(400, "The recording was empty - check the microphone")
        level = round(20 * math.log10(max(float(np.sqrt(np.mean(audio * audio))), 1e-6)), 1)
        write_wav(config.DATA_DIR / "voice" / VOICE_FILES["pc"], audio, 16000)
        async with asr_lock:                                # the same fast Thai pass as the live voice commands
            text, took = (await asyncio.to_thread(asr.transcribe_command, audio))[:2]
        answer = await asyncio.to_thread(live_answer, text) if text and robot.working else None
        log.add("OK", "PC mic test: speech heard (shown on the Assistant page)" if text else "PC mic test: nothing heard")
        return ok("Transcribed", **log_transcript("pc", text, took, secs, answer, level))

    @app.delete("/api/voice/transcript")
    def voice_transcript_clear():
        transcript.clear()
        return ok("Transcript cleared")

    @app.get("/api/voice/{name}.wav")
    def voice_wav(name: str):
        """A listening test's recording: clean, raw or robot (last = clean, as before)."""
        name = "clean" if name == "last" else name
        f = config.DATA_DIR / "voice" / VOICE_FILES[name] if name in VOICE_FILES else None
        if f is None or not f.is_file():
            raise ApiError(404, "No recording yet")
        return FileResponse(f, media_type="audio/wav", headers={"Cache-Control": "no-cache"})

    # ---------------------------------------------------------------- sensors
    @app.get("/api/cameras/watch")
    def cameras_watch():
        """The Sensors page is open: keep the camera subscriptions (it calls this every few seconds)."""
        robot.bridge.camera_wanted_until = time.time() + CAMERA_HOLD
        return {"until": robot.bridge.camera_wanted_until}

    @app.get("/api/camera/{index}")
    def camera(index: int):
        robot.bridge.camera_wanted_until = time.time() + CAMERA_HOLD    # cameras stay subscribed while viewed
        names = list(CAMERAS)
        if not 0 <= index < len(names) or names[index] not in robot.bridge.frames:
            raise ApiError(404, "No frame")
        return Response(robot.bridge.frames[names[index]][0], media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/lidar.png")
    def lidar():
        if not robot.bridge.lidar:
            raise ApiError(404, "No LiDAR data")
        img = mapview.lidar_image(robot.bridge.lidar[0])
        return Response(mapview.png_bytes(img), media_type="image/png", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------- web UI
    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        if path.startswith("api/"):
            raise ApiError(404, "Not found")
        index = WEB_DIST / "index.html"
        if not index.exists():
            return HTMLResponse("<h2>AgiBot Console</h2><p>The web UI is not built. Run <code>npm run build</code> "
                                "in <code>web/</code> (needs Node.js).</p>",
                                status_code=503)
        target = (WEB_DIST / path).resolve()
        if path and target.is_file() and WEB_DIST.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
