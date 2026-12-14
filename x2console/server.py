"""JSON API + the React web UI (web/dist) for the X2 Reception Console.

Safety (enforced here on the server, not only in the browser):
- run.py binds to 127.0.0.1 only, and every /api request must carry a localhost Host header (no DNS rebinding);
- every POST/DELETE needs the X-X2-Console header - browsers cannot add it cross-site because CORS is off;
- every robot command also needs "X-X2-Confirm: yes", which the UI sends only after the operator confirms a dialog
  (STOP is the one exception the UI sends at once);
- commands still pass AimDK's allow-list, the read-only switch and the activity log (aimdk.py);
- Go is refused here unless every readiness check passes.
"""
import asyncio
import base64
import binascii
import math
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

import xml.etree.ElementTree as ET
from urllib.parse import quote

from . import __version__, config, errors, mapview, planner, robotmodel, rooms
from .aimdk import RpcError
from .assistant import SWITCHES as ASSISTANT_SWITCHES, Assistant
from .bridge import CAMERA_HOLD, CAMERAS, JOINT_HOLD, call_service, publish_reloc_pose, run_bridge
from .d1 import D1Error, D1Service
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
               assistant=None, walls=None):
    """start_live() starts the MQTT subscriber; background=False (tests) runs no poller, bridge or MQTT."""
    tasks, png_cache, fit_cache, link_up, pc_net = [], {}, {}, {}, {}
    walls = walls or rooms.Walls(config.DATA_DIR / "walls.json")
    nav = navigator or Navigator(cfg, api, robot, walls=walls)
    if getattr(nav, "walls", None) is None:
        nav.walls = walls
    routes = routes or rooms.Routes(config.DATA_DIR / "routes.json")
    helper = assistant or Assistant(config.DATA_DIR / "assistant.json")
    d1 = d1 or D1Service(cfg, config.APP_DIR / "d1", config.DATA_DIR / "d1-server.log")

    @asynccontextmanager
    async def lifespan(_app):
        # Windows: a browser tab closing mid-request makes asyncio print a ConnectionResetError traceback. Harmless; hide it.
        loop = asyncio.get_running_loop()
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
            tasks.append(asyncio.create_task(robot.poll_forever()))
            tasks.append(asyncio.create_task(run_bridge(robot.bridge, lambda: cfg["bridge_url"])))
            tasks.append(asyncio.create_task(probe_links(link_up, wifi=pc_net)))
        yield
        for t in tasks:
            t.cancel()
        if d1.running():                                  # don't leave the D1 server behind when the console closes
            try:
                await asyncio.to_thread(d1.stop)
            except D1Error:
                pass

    app = FastAPI(title="AgiBot Console", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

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
    }

    def title_for(request: Request):
        action = request.path_params.get("action") if request.url.path.startswith("/api/cmd/") else None
        if action:
            return errors.TITLES.get(action, f"Couldn't run {action}")
        if request.url.path.startswith("/api/maps/"):
            return "Couldn't load the map"
        if request.url.path.startswith("/api/d1/x/"):
            return "D1 request failed" if request.method == "GET" else "The D1 didn't accept that"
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
            "robot": cfg.get("robot", "x2"), "d1_url": d1.base(),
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
            if current == "x2" and (nav.busy() or robot.nav_state in ("RUNNING", "PAUSED")):
                raise ApiError(409, "The X2 is navigating - stop it before switching robots")
            if current == "d1" and d1.reachable():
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
        result = await asyncio.to_thread(d1.start, mode, imgsz, source)
        cfg.update(d1_mode=mode, d1_imgsz=imgsz, d1_source=source)
        config.save(cfg)
        return ok(f"D1 server starting ({mode})", **result)

    @app.post("/api/d1/service/stop")
    async def d1_stop():
        return ok("D1 server stopped", **(await asyncio.to_thread(d1.stop)))

    @app.api_route("/api/d1/x/{path:path}", methods=["GET", "POST"])
    async def d1_relay(path: str, request: Request):
        body = await body_of(request) if request.method == "POST" else None
        status, data = await asyncio.to_thread(d1.relay, request.method, "/" + path, body)
        return JSONResponse(data, status_code=status)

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
                # hearing, speaking and the bow go through the robot's own bridge (ROS 2): not connected yet
                "robot_link": False}

    @app.post("/api/assistant")
    async def assistant_save(request: Request):
        d = await body_of(request)
        try:
            helper.save(d, robot.working, room_names(robot.working))
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return ok("Assistant settings saved")

    @app.post("/api/assistant/try")
    async def assistant_try(request: Request):
        """What the robot would do if a visitor said this sentence. Sends nothing to the robot."""
        d = await body_of(request)
        text = str(d.get("text") or "").strip()
        if not text:
            raise ApiError(400, "Type what a visitor might say")
        if not robot.working:
            raise ApiError(400, "No working map - its rooms are what visitors can ask for")
        return helper.answer(text, robot.working, room_names(robot.working))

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
        robot.rooms.remove(mid, name)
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
            robot.rooms.update(mid, str(d["old_name"]), str(d.get("name", d["old_name"])), float(d["x"]), float(d["y"]),
                               math.radians(float(d.get("yaw_deg") or 0)))
        except (KeyError, TypeError) as exc:
            raise ApiError(400, "Waypoint needs old_name, x and y") from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return ok(f"Waypoint {str(d.get('name', d['old_name'])).strip()} updated")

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
        t = robot.trip
        return t if t and not t.get("ended") else None

    @app.post("/api/cmd/{action}")
    async def command(action: str, request: Request):
        d = await body_of(request)
        if request.headers.get("x-x2-confirm") != "yes":
            raise ApiError(403, "Command needs operator confirmation")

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
            if nav.busy():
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

        if action == "nav-cancel":
            t = active_trip()
            job_tid = nav.job.get("task_id") if nav.busy() else None
            tid = job_tid or (t["task_id"] if t else robot.nav_task)   # read the running task BEFORE cancelling
            nav.cancel()                                     # stop sending via-points
            await asyncio.to_thread(api.navigation_action, "ActionCancel", tid, confirmed=True)
            if t and not t.get("ended"):
                t["ended"], t["state"] = time.time(), "CANCELLED"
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
            # The X2's relocalize-with-pose request is not confirmed yet (read-only check: C:\X2\inspect\inspect8.sh),
            # so: remember the operator's pose for route planning, and run the robot's documented global relocalization.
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

    # ------------------------------------------------- LiDAR vs the map
    @app.get("/api/reloc/scan")
    def reloc_scan():
        """The latest LiDAR scan (level body frame, metres) and the robot's own pose estimate, for the overlay."""
        b, now = robot.bridge, time.time()
        scan = robot.fresh_scan(max_age=60.0) or []          # the robot stands still: a scan up to 1 min old still fits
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
            return HTMLResponse("<h2>X2 Reception Console</h2><p>The web UI is not built. Run <code>npm run build</code> "
                                "in <code>web/</code> (needs Node.js).</p>",
                                status_code=503)
        target = (WEB_DIST / path).resolve()
        if path and target.is_file() and WEB_DIST.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
