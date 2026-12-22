"""Offline tests: console path planner + trip/tour executor on a synthetic map (no robot).
Run: .venv\\Scripts\\python.exe tests\\test_planner.py"""
import asyncio
import io
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image, ImageDraw  # noqa: E402

from x2console import navigator, planner, rooms  # noqa: E402
from x2console.aimdk import ActivityLog  # noqa: E402
from x2console.bridge import BridgeState  # noqa: E402
from x2console.mapstore import MapStore  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


# ---------------------------------------------------------- synthetic map
# 20 px/m like the X2. 30 x 20 m. An L-shaped corridor (2 m wide) and a closed room nobody can reach.
RES, W, H = 20, 600, 400
img = Image.new("L", (W, H), 255)                        # unknown
d = ImageDraw.Draw(img)
FREE, WALL = 229, 170
d.rectangle([40, 300, 560, 340], fill=FREE)              # horizontal corridor  (y = 300..340 px)
d.rectangle([520, 40, 560, 340], fill=FREE)              # vertical corridor    (x = 520..560 px)
d.rectangle([38, 298, 518, 299], fill=WALL)              # top wall stops where the vertical corridor joins
d.rectangle([38, 341, 562, 342], fill=WALL)
d.rectangle([100, 60, 200, 160], fill=FREE)              # unreachable room
d.rectangle([98, 58, 202, 59], fill=WALL)
buf = io.BytesIO()
img.save(buf, format="PNG")
PNG = buf.getvalue()
META = {"w": W, "h": H, "res": float(RES), "ox": 0.0, "oy": float(H)}   # metres: x = u/20, y = (400 - v)/20


def m(u, v):
    return u / RES, (H - v) / RES


grid = planner.Grid(PNG, META, inflate_m=0.45)
start = (*m(80, 320), 0.0)                               # west end of the corridor
goal = (*m(540, 70), math.pi / 2)                        # north end of the vertical corridor, facing north

res = planner.plan(grid, start, goal, via_max_m=6.0)
min_clear = min(grid.dist[grid.to_cell(x, y)[1] * grid.w + grid.to_cell(x, y)[0]] for x, y in res["path"])
check("plan finds the L-shaped route", res["length"] > 30, f"{res['length']} m")
check("route keeps clear of walls", min_clear >= 0.45 - 1e-6, f"min clearance {min_clear:.2f} m")
check("route turns the corner (a via-point near the corner)",
      any(abs(x - 27.0) < 1.2 and abs(y - 4.0) < 1.5 for x, y, _ in res["via"]), str(res["via"]))
check("legs are at most 6 m", all(math.hypot(b[0] - a[0], b[1] - a[1]) <= 6.0 + 1e-6
                                  for a, b in zip([start[:2]] + [v[:2] for v in res["via"]], [v[:2] for v in res["via"]])))
check("final via-point is the waypoint with its heading",
      res["via"][-1][:2] == (round(goal[0], 3), round(goal[1], 3)) and abs(res["via"][-1][2] - math.pi / 2) < 1e-3)
v0, v1 = res["via"][0], res["via"][1]
check("intermediate heading points to the next via-point",
      abs(v0[2] - math.atan2(v1[1] - v0[1], v1[0] - v0[0])) < 1e-3)

for name, g_, msg in (("unreachable room refused", (*m(150, 110), 0.0), "No route"),
                      ("goal in unexplored area refused", (*m(300, 100), 0.0), "too close"),
                      ("goal outside the map refused", (99.0, 99.0, 0.0), "outside")):
    try:
        planner.plan(grid, start, g_)
        check(name, False)
    except planner.PlanError as exc:
        check(name, msg in str(exc), str(exc))

near_wall = (*m(80, 302), 0.0)                           # robot standing 0.15 m from the wall
check("start next to a wall is snapped into open space", planner.plan(grid, near_wall, goal)["snapped_start"])


# -------------------------------------------------------------- executor
class FakeAPI:
    def __init__(self):
        self.sent, self.actions, self.n, self.fail_at = [], [], 0, None
        self.seq, self.maps, self.action_ids = {}, [], []     # task id -> goal number; map of each goal; (action, id)

    def map_image(self, map_id):
        return {"id": map_id, "name": "synthetic", "png": PNG, **META}

    def navigate_to(self, map_id, x, y, yaw, confirmed=False, task_id=None):
        assert confirmed and task_id, "goals go out confirmed, with the task id the console chose"
        self.n += 1
        self.seq[str(task_id)] = self.n
        self.sent.append((x, y, yaw))
        self.maps.append(str(map_id))
        return str(task_id)                                  # the X2 sends no reply: the console's id stands

    def navigation_state(self, task_id="0"):
        if self.fail_at and self.seq.get(str(task_id)) == self.fail_at:
            return task_id, "FAILED"
        return task_id, "SUCCESS"

    def navigation_action(self, action, task_id, confirmed=False):
        self.actions.append(action)
        self.action_ids.append((action, str(task_id)))


navigator.POLL_S = 0.01


def make():
    tmp = Path(tempfile.mkdtemp())
    cfg = {"slam": "agibot", "planner": "console", "plan_inflate_m": 0.45, "plan_via_max_m": 6.0, "read_only": False}
    api = FakeAPI()
    robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"),
                  store=MapStore(tmp / "maps"))          # map copies go to the temp folder, not data\maps
    robot.working = "1"
    return cfg, api, robot, navigator.Navigator(cfg, api, robot)


async def wait_done(nav, timeout=10):
    for _ in range(int(timeout / 0.02)):
        if not nav.busy():
            return
        await asyncio.sleep(0.02)


async def scenarios():
    stopA = {"name": "A", "x": goal[0], "y": goal[1], "yaw": goal[2], "dwell": 0.05}
    stopB = {"name": "B", "x": start[0] + 2, "y": start[1], "yaw": math.pi, "dwell": 0}

    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    nav.start("tour", "demo", [stopA, stopB])
    await wait_done(nav)
    job = nav.public()
    check("tour completes", job["state"] == "done", f"{job['state']} {job['message']}")
    check("tour sends several via-points, in order, ending at each stop",
          len(api.sent) >= 4 and api.sent[-1][:2] == (round(stopB["x"], 3), round(stopB["y"], 3)), f"{len(api.sent)} sent")
    check("robot pose follows the arrivals", robot.pose and robot.pose["source"] == "reached B")

    cfg, api, robot, nav = make()
    nav.start("trip", "A", [stopA])                      # no pose known: goal goes straight to the robot planner
    await wait_done(nav)
    check("unknown start falls back to the robot planner", len(api.sent) == 1 and nav.public()["state"] == "done",
          str(api.sent))

    # the robot's own SLAM pose (from the bridge) is the start: the console plans and sends via-points
    import time as _t
    cfg, api, robot, nav = make()
    robot.bridge.slam_pose = {"x": start[0], "y": start[1], "yaw": start[2], "q": (0, 0, 0, 1), "at": _t.time()}
    est = robot.pose_estimate()
    check("the robot's SLAM pose is the planning start", est and est["source"] == "robot (SLAM)", str(est))
    nav.start("trip", "A", [stopA])
    await wait_done(nav)
    leg = nav.public().get("leg") or {}
    check("trip from the SLAM pose is planned on the PC (path + via-points)",
          len(api.sent) >= 2 and len(leg.get("path") or []) > 2 and nav.public()["state"] == "done", f"{len(api.sent)} sent")

    # the robot's own pose over MQTT (/loc_tele/current_pose) is the start when there is no bridge
    cfg, api, robot, nav = make()
    robot.live.robot_pose = {"x": start[0], "y": start[1], "yaw": start[2], "at": _t.time()}
    robot.loc_running = False
    check("MQTT pose not used while the robot's SLAM is not localizing", robot.pose_estimate() is None,
          str(robot.pose_estimate()))
    robot.loc_running = True
    est = robot.pose_estimate()
    check("MQTT pose is the planning start (no bridge)", est and est["source"] == "robot (SLAM, MQTT)"
          and abs(est["x"] - start[0]) < 1e-9, str(est))
    robot.live.robot_pose["at"] = _t.time() - 10
    check("a stale MQTT pose is not used", robot.pose_estimate() is None, str(robot.pose_estimate()))
    robot.live.robot_pose["at"] = _t.time()
    leg = await nav.plan_to(stopA)
    check("a start in open space gives no warning", not leg.get("warning") and leg["start_clearance"] >= 0.45,
          str(leg.get("start_clearance")))
    tight = (*m(80, 303), 0.0)                           # 0.2 m below the corridor's top wall
    leg = await nav.plan_to(stopA, start={"x": tight[0], "y": tight[1], "yaw": 0.0, "source": "robot (SLAM, MQTT)"})
    check("a start next to a wall warns before Go (the robot's planner refused such starts)",
          leg.get("warning") and "from a wall or an unmapped part" in leg["warning"] and leg["start_clearance"] < 0.45,
          str(leg.get("warning")))
    cfg, api, robot, nav = make()
    robot.set_pose(*tight, "set by operator")
    api.fail_at = 1
    nav.start("trip", "A", [stopA])
    await wait_done(nav)
    j = nav.public()
    check("first leg fails from a tight start: the hint says to move the robot into the open room",
          j["state"] == "failed" and "open room" in (j.get("hint") or ""), str(j.get("hint")))

    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    api.fail_at = 2
    nav.start("trip", "A", [stopA])
    await wait_done(nav)
    check("robot failure ends the job and sends nothing more", nav.public()["state"] == "failed" and len(api.sent) == 2,
          nav.public()["message"])
    check("pose is forgotten after a failed leg", robot.pose is None)

    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    orig = api.navigation_state
    api.navigation_state = lambda task_id="0": (task_id, "RUNNING")
    nav.start("trip", "A", [stopA])
    for _ in range(200):                                 # until the first goal is out (planning takes a moment)
        if api.sent:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    nav.cancel()
    await asyncio.sleep(0.1)
    api.navigation_state = orig
    check("cancel stops sending via-points", nav.public()["state"] == "cancelled" and len(api.sent) == 1, str(len(api.sent)))
    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    slow_send = api.navigate_to

    def send_then_stop(*a, **k):                         # STOP pressed while the goal is in flight
        tid = slow_send(*a, **k)
        nav.cancel()
        return tid
    api.navigate_to = send_then_stop
    nav.start("trip", "A", [stopA])
    await wait_done(nav)
    await asyncio.sleep(0.05)
    check("goal sent during STOP is cancelled at once", api.actions == ["ActionCancel"] and len(api.sent) == 1, str(api.actions))
    api.navigate_to = slow_send
    try:
        nav.start("trip", "A", [stopA])
        nav.start("trip", "A", [stopA])
        check("second job refused while one runs", False)
    except Exception as exc:
        check("second job refused while one runs", "already running" in str(exc))
    nav.cancel()
    await wait_done(nav)

    # the X2 never answers a goal (its request runs to the 3 s timeout): STOP must name the task meanwhile
    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    seen = {}
    plain_send = api.navigate_to

    def slow_goal(*a, **k):
        seen["job"], seen["trip"] = nav.job["task_id"], (robot.trip or {}).get("task_id")
        _t.sleep(0.4)
        return plain_send(*a, **k)
    api.navigate_to = slow_goal
    api.navigation_state = lambda task_id="0": (task_id, "RUNNING")
    nav.start("trip", "A", [stopA])
    for _ in range(300):
        if seen:
            break
        await asyncio.sleep(0.01)
    tid = seen.get("job")
    check("the task is named and followed before its goal goes out (STOP and Pause can act on it)",
          tid and seen.get("trip") == tid, str(seen))
    nav.cancel()                                         # STOP while the goal is still on its way
    await asyncio.sleep(0.6)
    check("...and once that goal is out, the task is cancelled again (the STOP may have reached the robot first)",
          ("ActionCancel", tid) in api.action_ids and nav.public()["state"] == "cancelled", str(api.action_ids))

    # Pause pressed while the goal was on its way: paused again once it is out
    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    plain_send = api.navigate_to

    def slow_goal2(*a, **k):
        _t.sleep(0.3)
        return plain_send(*a, **k)
    api.navigate_to = slow_goal2
    api.navigation_state = lambda task_id="0": (task_id, "PAUSED" if nav.job and nav.job["paused"] else "RUNNING")
    nav.start("trip", "A", [stopA])
    for _ in range(300):
        if nav.job["task_id"]:
            break
        await asyncio.sleep(0.01)
    nav.set_paused(True)
    await asyncio.sleep(0.6)
    check("a Pause sent before the goal arrived is sent again once the goal is out",
          ("ActionPause", nav.job["task_id"]) in api.action_ids, str(api.action_ids))
    nav.cancel()
    await wait_done(nav)

    # the X2 reports FAILED for a task it is still starting (robot test 2026-12-16 19:57: the console said "can't go"
    # while the robot walked): the state is read only once the goal request is over
    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    plain_send = api.navigate_to

    def starting(*a, **k):
        _t.sleep(0.3)                                    # the request runs to its timeout; the robot is starting
        return plain_send(*a, **k)
    api.navigate_to = starting
    api.navigation_state = lambda task_id="0": (task_id, "SUCCESS" if str(task_id) in api.seq else "FAILED")
    nav.start("trip", "A", [stopA])
    await wait_done(nav)
    check("a task the robot is still starting is not taken for failed: the trip goes on to the end",
          nav.public()["state"] == "done", f"{nav.public()['state']} {nav.public().get('reason')}")

    # a trip keeps the map it started on, even if the working map changes under it
    cfg, api, robot, nav = make()
    robot.set_pose(*start, "set by operator")
    plain_send = api.navigate_to

    def switch_map(*a, **k):
        tid = plain_send(*a, **k)
        robot.working = "2"
        return tid
    api.navigate_to = switch_map
    nav.start("tour", "demo", [stopA, stopB])
    await wait_done(nav)
    check("every goal of a trip goes to the map it started on", len(api.maps) >= 2 and set(api.maps) == {"1"}, str(api.maps))
    robot.working = None
    try:
        nav.start("trip", "A", [stopA])
        check("no trip without a working map", False)
    except Exception as exc:
        check("no trip without a working map", "No working map" in str(exc), str(exc))


asyncio.run(scenarios())


# ------------------------------------------------- a door narrower than the robot (Warehouse map, 2026-12-14)
# 30 x 10 m. A 2 m corridor (y = 80..120 px) cut by a 0.2 m wall at x = 300..303 px with a 0.6 m gap (y = 94..105 px).
DW, DH = 600, 200
dimg = Image.new("L", (DW, DH), 255)
dd = ImageDraw.Draw(dimg)
dd.rectangle([40, 80, 560, 120], fill=FREE)
dd.rectangle([38, 78, 562, 79], fill=WALL)
dd.rectangle([38, 121, 562, 122], fill=WALL)
dd.rectangle([300, 80, 303, 93], fill=WALL)
dd.rectangle([300, 106, 303, 120], fill=WALL)
dbuf = io.BytesIO()
dimg.save(dbuf, format="PNG")
DPNG = dbuf.getvalue()
DMETA = {"w": DW, "h": DH, "res": float(RES), "ox": 0.0, "oy": float(DH)}
DSTART, DGOAL = (2.5, 5.0, 0.0), (27.5, 5.0, 0.0)

g45, g15 = planner.Grid(DPNG, DMETA, 0.45), planner.Grid(DPNG, DMETA, 0.15)
try:
    planner.plan(g45, DSTART, DGOAL)
    check("a 0.6 m door is closed at 0.45 m clearance", False)
except planner.PlanError as exc:
    check("a 0.6 m door is closed at 0.45 m clearance", str(exc).startswith("No route"), str(exc))
r15 = planner.plan(g15, DSTART, DGOAL, 2.0)
gap = r15["narrowest"] or {}
check("at 0.15 m the route goes through the door, and names it as the narrowest spot",
      14.5 < gap.get("x", 0) < 15.7 and 0.45 <= gap.get("width", 0) <= 0.7, str(gap))
check("gap width across the open corridor is about 2 m", 1.9 <= g15.gap_width(10.0, 5.0) <= 2.15, str(g15.gap_width(10.0, 5.0)))
check("gap width in a wall is 0", g15.gap_width(15.05, 4.0) == 0.0)


class DoorAPI(FakeAPI):
    def __init__(self):
        super().__init__()
        self.states = None                                   # callable(task_id) -> state, else SUCCESS

    def map_image(self, map_id):
        return {"id": map_id, "name": "door", "png": DPNG, **DMETA}

    def navigation_state(self, task_id="0"):
        return task_id, (self.states(task_id) if self.states else "SUCCESS")


def make_door(planner_mode="robot", inflate=0.45):
    tmp = Path(tempfile.mkdtemp())
    cfg = {"slam": "agibot", "planner": planner_mode, "plan_inflate_m": inflate, "plan_via_max_m": 2.0, "read_only": False}
    api = DoorAPI()
    robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"), store=MapStore(tmp / "maps"))
    robot.working = "1"
    return cfg, api, robot, navigator.Navigator(cfg, api, robot)


async def door_scenarios():
    import time as _t
    stop = {"name": "Rest", "x": DGOAL[0], "y": DGOAL[1], "yaw": 0.0, "dwell": 0}

    cfg, api, robot, nav = make_door("console", 0.15)
    robot.set_pose(*DSTART, "set by operator")
    leg = await nav.plan_to(stop)
    check("a console route through a gap narrower than the robot warns before Go",
          leg.get("narrow") and "gap only about" in (leg.get("warning") or ""), str(leg.get("warning")))
    way = await nav.check_way(stop)
    check("the way check finds the door and its width", way and way["narrow"] and 14.5 < way["narrow"]["x"] < 15.7, str(way))
    way_back = await nav.check_way({"name": "Winter", "x": 8.0, "y": 5.0, "yaw": 0.0})
    check("the way check is quiet when the robot fits", way_back == {"narrow": None, "closed": False, "warning": None}, str(way_back))

    # robot plans: its planner refuses (FAILED) -> job failed, says where, no extra cancel (the robot ended the task)
    cfg, api, robot, nav = make_door("robot")
    robot.set_pose(*DSTART, "set by operator")
    api.states = lambda tid: "FAILED"
    nav.start("trip", "Rest", [stop])
    await wait_done(nav)
    j = nav.public()
    check("robot refuses the goal: trip stopped and the reason names the gap",
          j["state"] == "failed" and j["message"].startswith("Can't get to Rest") and "gap only about" in (j.get("reason") or "")
          and j.get("blocked_at") and "Map that passage again" in (j.get("hint") or ""), f"{j['message']} | {j.get('reason')}")
    check("no cancel after FAILED (the robot already stopped its task)", api.actions == [], str(api.actions))

    # robot "running" but standing still -> STUCK: the console cancels the robot task and says so
    old_stuck = navigator.STUCK_S
    navigator.STUCK_S = 0.3
    cfg, api, robot, nav = make_door("robot")
    robot.loc_running = True
    robot.live.robot_pose = {"x": 14.0, "y": 5.0, "yaw": 0.0, "at": _t.time()}
    api.states = lambda tid: "RUNNING"
    nav.start("trip", "Rest", [stop])
    await wait_done(nav, timeout=5)
    j = nav.public()
    check("robot standing still while running: task cancelled and the trip stopped",
          j["state"] == "failed" and api.actions == ["ActionCancel"] and "stood still" in (j.get("reason") or ""),
          f"{j['state']} {api.actions} {j.get('reason')}")
    check("the stuck message also names the gap ahead", "gap only about" in (j.get("reason") or "") and j.get("blocked_at"))

    # a robot that keeps moving is never called stuck
    navigator.STUCK_S = 0.05
    cfg, api, robot, nav = make_door("robot")
    robot.loc_running = True
    robot.live.robot_pose = {"x": 3.0, "y": 5.0, "yaw": 0.0, "at": _t.time()}
    calls = {"n": 0}

    def moving(tid):
        calls["n"] += 1
        robot.live.robot_pose = {"x": 3.0 + 0.3 * calls["n"], "y": 5.0, "yaw": 0.0, "at": _t.time()}
        return "SUCCESS" if calls["n"] > 30 else "RUNNING"
    api.states = moving
    nav.start("trip", "Rest", [{"name": "Winter", "x": 13.0, "y": 5.0, "yaw": 0.0, "dwell": 0}])
    await wait_done(nav, timeout=5)
    check("a moving robot is not stopped as stuck", nav.public()["state"] == "done" and api.actions == [],
          f"{nav.public()['state']} {api.actions}")
    navigator.STUCK_S = old_stuck

    # a leg that never ends -> TIMEOUT now cancels the robot task too
    old_to = navigator.NAV_TIMEOUT_S
    navigator.NAV_TIMEOUT_S = 0.3
    cfg, api, robot, nav = make_door("robot")
    api.states = lambda tid: "RUNNING"
    nav.start("trip", "Winter", [{"name": "Winter", "x": 13.0, "y": 5.0, "yaw": 0.0, "dwell": 0}])
    await wait_done(nav, timeout=5)
    j = nav.public()
    check("a timed-out leg cancels the robot task", j["state"] == "failed" and api.actions == ["ActionCancel"]
          and "did not arrive" in (j.get("reason") or ""), f"{api.actions} {j.get('reason')}")
    navigator.NAV_TIMEOUT_S = old_to

    # console plans with the default clearance: no route through the door -> nothing sent, the reason names the gap
    cfg, api, robot, nav = make_door("console", 0.45)
    robot.set_pose(*DSTART, "set by operator")
    nav.start("trip", "Rest", [stop])
    await wait_done(nav)
    j = nav.public()
    check("no console route: nothing sent, the trip stops and names the gap",
          j["state"] == "failed" and api.sent == [] and "no route" in j["message"] and j.get("blocked_at")
          and "gap only about" in (j.get("reason") or ""), f"{j['message']} | {j.get('reason')}")


asyncio.run(door_scenarios())


# ------------------------------------------------------------ virtual walls (drawn in the console, kept on the PC)
# the L map's horizontal corridor spans y = 3.0 .. 5.0 m; a wall across it at x = 10 m
FULL = [[10.0, 2.9], [10.0, 5.1]]
PART = [[10.0, 2.9], [10.0, 3.9]]                           # leaves a 1.1 m opening at the top
try:
    planner.plan(planner.Grid(PNG, META, 0.3, walls=[FULL]), start, goal)
    check("a virtual wall across the corridor closes it", False)
except planner.PlanError as exc:
    check("a virtual wall across the corridor closes it", str(exc).startswith("No route"), str(exc))
gw = planner.Grid(PNG, META, 0.3, walls=[PART])
rw = planner.plan(gw, start, goal, 2.0)
crossing = [y for (x0, y0), (x1, y1) in zip(rw["path"], rw["path"][1:]) if min(x0, x1) <= 10.0 <= max(x0, x1) for y in [y0]]
check("the route goes through the opening, clear of the wall", crossing and all(y > 3.9 + 0.25 for y in crossing), str(crossing))
check("gap width counts the virtual wall", gw.gap_width(10.0, 4.45) < 1.2, str(gw.gap_width(10.0, 4.45)))

store = rooms.Walls(Path(tempfile.mkdtemp()) / "walls.json")
w1 = store.add("1", [[1, 1], [1, 1.01], [2, 1]])
w2 = store.add("1", [[3, 3], [4, 4], [5, 3]])
check("walls get names in order and repeated clicks are dropped",
      w1["name"] == "Virtual wall 1" and w2["name"] == "Virtual wall 2" and len(w1["points"]) == 2, str((w1, w2)))
for bad, why in (([[1, 1]], "one point"), ([[1, 1], [1, 1.02]], "two clicks on the same spot"), ([[1, "x"], [2, 2]], "not numbers")):
    try:
        store.add("1", bad)
        check(f"wall refused: {why}", False)
    except ValueError:
        check(f"wall refused: {why}", True)
store.rename("1", w1["id"], "Kitchen door")
check("rename", [w["name"] for w in store.list("1")] == ["Kitchen door", "Virtual wall 2"])
store.remove("1", w2["id"])
check("delete", [w["id"] for w in store.list("1")] == [w1["id"]] and store.add("1", [[0, 0], [1, 0]])["name"] == "Virtual wall 1")   # renamed wall 1 freed the name


def cancels_only(api):
    """The task was cancelled: once, or twice when the wall was hit while its goal request was still open (the X2 lets
    that request run to its 3 s timeout, and a cancel that reaches the robot before the goal is sent again)."""
    return api.actions in (["ActionCancel"], ["ActionCancel", "ActionCancel"])


async def wall_scenarios():
    import time as _t
    tmp = Path(tempfile.mkdtemp())
    stopA = {"name": "A", "x": goal[0], "y": goal[1], "yaw": goal[2], "dwell": 0}

    def make_w(mode, wall):
        cfg, api, robot, nav = make()
        cfg["planner"] = mode
        nav.walls = rooms.Walls(tmp / f"w{_t.time_ns()}.json")
        nav.walls.add("1", wall)
        robot.set_pose(*start, "set by operator")
        return cfg, api, robot, nav

    # behind a wall: refused before anything is sent (robot plans and console plans)
    for mode in ("robot", "console"):
        cfg, api, robot, nav = make_w(mode, FULL)
        nav.start("trip", "A", [stopA])
        await wait_done(nav)
        j = nav.public()
        check(f"{mode} plans: a stop behind a virtual wall is refused, nothing sent",
              j["state"] == "failed" and api.sent == [] and "behind a virtual wall" in j["message"], f"{j['message']} | {api.sent}")

    # robot plans: its own route crosses the wall -> cancelled, and the job says which wall
    cfg, api, robot, nav = make_w("robot", PART)

    def running_with_route(task_id="0"):
        robot.bridge.paths["/path"] = {"frame": "map", "pts": [(5.0, 3.4), (15.0, 3.4)], "at": _t.time()}
        return task_id, "RUNNING"
    api.navigation_state = running_with_route
    nav.start("trip", "A", [stopA])
    await wait_done(nav, timeout=5)
    j = nav.public()
    check("the robot's own route through a virtual wall: task cancelled, wall named",
          j["state"] == "failed" and cancels_only(api) and "crosses the virtual wall 'Virtual wall 1'" in (j.get("reason") or "")
          and (j.get("wall_hit") or {}).get("how") == "route", f"{j.get('reason')} | {api.actions}")
    check("the bridge was asked to follow the route topics", robot.bridge.paths_wanted_until > _t.time())

    # a route that stays clear of the wall, or an old route from before the leg, does not stop the trip
    cfg, api, robot, nav = make_w("robot", PART)
    robot.bridge.paths["/path"] = {"frame": "map", "pts": [(5.0, 3.4), (15.0, 3.4)], "at": _t.time() - 60}
    calls = {"n": 0}

    def clear_route(task_id="0"):
        calls["n"] += 1
        robot.bridge.paths["/path_local"] = {"frame": "map", "pts": [(5.0, 4.5), (15.0, 4.5)], "at": _t.time()}
        return task_id, "SUCCESS" if calls["n"] > 3 else "RUNNING"
    api.navigation_state = clear_route
    nav.start("trip", "A", [stopA])
    await wait_done(nav, timeout=5)
    check("a route through the opening (and an old crossing route) does not stop the trip",
          nav.public()["state"] == "done" and api.actions == [], f"{nav.public()['state']} {nav.public().get('reason')}")

    # the robot itself next to the wall -> cancelled
    cfg, api, robot, nav = make_w("robot", PART)
    robot.loc_running = True
    robot.live.robot_pose = {"x": 10.2, "y": 3.4, "yaw": 0.0, "at": _t.time()}
    api.navigation_state = lambda task_id="0": (task_id, "RUNNING")
    nav.start("trip", "A", [stopA])
    await wait_done(nav, timeout=5)
    j = nav.public()
    check("the robot at a virtual wall: task cancelled", j["state"] == "failed" and cancels_only(api)
          and (j.get("wall_hit") or {}).get("how") == "position", f"{j.get('reason')} | {api.actions}")

    # console plans: the via-points go round the wall (no leg crosses it)
    cfg, api, robot, nav = make_w("console", PART)
    leg = await nav.plan_to(stopA)
    pts = [start[:2]] + [v[:2] for v in leg["via"]]
    check("console plans: no leg crosses the virtual wall",
          not any(navigator.seg_cross(a, b, tuple(PART[0]), tuple(PART[1])) for a, b in zip(pts, pts[1:])), str(leg["via"]))


asyncio.run(wall_scenarios())
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
