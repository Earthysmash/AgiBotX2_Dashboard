"""Guided trips and tours, driven by the console.

A job is a list of stops (waypoints with a heading). For each stop the console plans the route on the PC
(planner.py), then sends the via-points one at a time to the robot's own navigation (PlanningNaviToPose2D) and
waits until the robot reports SUCCESS before sending the next. The robot keeps doing the local obstacle
avoidance and it always knows its true position, so a stale start estimate only makes the route less direct.

Stop / pause / resume act on the robot task and on the job. Any failure ends the job and leaves the robot standing.
The console names each task before its goal goes out (the X2 never answers PlanningNaviToPose2D, so the request only
ends at its timeout): STOP and Pause act on the right task from the moment the goal is sent, and a STOP or Pause that
reached the robot before the goal itself is sent again once the request is over. The task's state is read only after
that (the robot reports FAILED for a task it is still starting).
A trip keeps the working map it started on (the server refuses map and relocalization commands while one runs).

When the robot can't get through - its planner refuses the goal, it stands still for STUCK_S while its task is
running, or a leg times out - the console makes sure the robot's task is stopped (ActionCancel when the robot may
still be trying), ends the job and says why: if the map's way to the stop squeezes through a gap narrower than the
robot, the message says where and how wide (job["blocked_at"]; the map marks it).

Virtual walls (drawn in the console, kept on this PC per map) are walls for the console's planner. A trip to a stop
that is only reachable through one is refused before anything is sent. The robot's own navigation does not know them,
so during every leg the console also watches the robot's planned route (its nav_msgs/Path topics, via the bridge) and
its position: when the route crosses a virtual wall, or the robot comes within WALL_NEAR_M of one, the console cancels
the robot's task and says which wall (job["wall_hit"]; the map marks it).
"""
import asyncio
import math
import time

from . import errors, planner
from .aimdk import NAV_SEND_TIMEOUT, RpcError, new_task_id

POLL_S = 0.5
NAV_TIMEOUT_S = 240          # one via-point leg; the robot walks about 0.5 m/s
STUCK_S = 30.0               # task running, but the robot has not moved STUCK_MOVE_M or turned STUCK_TURN for this long
STUCK_MOVE_M = 0.25
STUCK_TURN = math.radians(20)
ROBOT_WIDTH_M = 0.8          # X2 footprint radius about 0.39 m: the robot's own planner needs a gap about this wide
ROBOT_CLEAR_M = 0.4          # console grid clearance at which the robot fits
MIN_CLEARANCE_M = 0.15       # lowest Wall clearance accepted in Settings; also used to find the narrowest gap
TIGHT_START = ("The robot stands {d:.2f} m from a wall or an unmapped part of the map. The robot's own planner found no "
               "route from spots like this twice (2026-12-09 and 12-14): drive it about 1 m into the open room first.")
NARROW = ("The way passes a gap only about {w:.2f} m wide at ({x:.1f}, {y:.1f}) m on the map - narrower than the robot "
          "(about {r:.1f} m). The robot's own planner may refuse it; if it does, the console stops the trip and says so.")
BLOCKED = ("On the map, the way to {name} passes a gap only about {w:.2f} m wide at ({x:.1f}, {y:.1f}) m - narrower "
           "than the robot (about {r:.1f} m), so the robot's planner won't take it.")
CLOSED = "On the map there is no way at all from where the robot stands to {name}: walls or unexplored area close it."
NO_ROUTE_GAP = ("No route with {c:.2f} m wall clearance: the way passes a gap only about {w:.2f} m wide "
                "at ({x:.1f}, {y:.1f}) m")
NARROW_HINT = ("The map is probably off there: walls drawn out of line while mapping make a passage look narrower "
               "than it is. Map that passage again (walk the robot through it slowly), then try again. A smaller Wall "
               "clearance (Settings) only changes the console's route - the robot's own planner still needs about {r:.1f} m.")
WALL_NEAR_M = 0.3            # the robot's centre this close to a virtual wall: its body is at the line - stop
WALLED = ("{name} is behind a virtual wall: there is a way on the map, but every way crosses one of the virtual walls "
          "drawn on this map.")
WALL_HINT = ("The robot's own navigation doesn't know the console's virtual walls. Use Console plans (Settings -> "
             "Route planning) so the route goes around them, or move the wall (Navigation -> Virtual wall).")
GENERIC_HINT = ("Check the way is clear and the robot is still localized and standing (STAND_DEFAULT), "
                "then set its position again if needed and retry.")


def fail_reason(result):
    return {
        "FAILED": "The robot's navigation reported FAILED: its planner found the goal blocked or unreachable, "
                  "or the robot lost its localization.",
        "DROPPED": "The robot went back to idle without arriving - its emergency stop, a fault, "
                   "or someone taking control with the remote ends the task.",
        "TIMEOUT": f"The robot did not arrive within {NAV_TIMEOUT_S / 60:.0f} minutes, so the console cancelled its task.",
        "STUCK": f"The robot stood still for {STUCK_S:.0f} s without getting any closer, so the console cancelled its task.",
        "WALL": "The robot was heading through a virtual wall, so the console cancelled its task.",
    }.get(result, f"The robot reported {result}.")


def _turn(a):
    return abs((a + math.pi) % (2 * math.pi) - math.pi)


def seg_cross(p1, p2, q1, q2):
    """Where segments p1-p2 and q1-q2 cross (x, y), or None."""
    dx, dy, ex, ey = p2[0] - p1[0], p2[1] - p1[1], q2[0] - q1[0], q2[1] - q1[1]
    d = dx * ey - dy * ex
    if abs(d) < 1e-12:
        return None
    fx, fy = q1[0] - p1[0], q1[1] - p1[1]
    t, u = (fx * ey - fy * ex) / d, (fx * dy - fy * dx) / d
    return (p1[0] + t * dx, p1[1] + t * dy) if 0 <= t <= 1 and 0 <= u <= 1 else None


def seg_dist(p, a, b):
    """Distance from point p to segment a-b, and the nearest point on it."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    q = (a[0] + t * dx, a[1] + t * dy)
    return math.hypot(p[0] - q[0], p[1] - q[1]), q


class Navigator:
    def __init__(self, cfg, api, robot, walls=None):
        self.cfg, self.api, self.robot = cfg, api, robot
        self.walls = walls          # rooms.Walls (virtual walls per map) or None
        self.job = None
        self._task = None
        self._grids = {}

    # ------------------------------------------------------------ planning
    def wall_list(self, map_id):
        """Virtual walls of a map: [{id, name, points}]."""
        return self.walls.list(map_id) if self.walls and map_id else []

    async def grid(self, map_id, inflate=None, walls=True):
        inflate = float(self.cfg.get("plan_inflate_m", 0.45) if inflate is None else inflate)
        lines = tuple(tuple(map(tuple, w["points"])) for w in self.wall_list(map_id)) if walls else ()
        key = (str(map_id), inflate, lines)              # editing the walls makes a new grid
        if key not in self._grids:
            mv = await self.robot.map_view(map_id)
            g = await asyncio.to_thread(planner.Grid, mv["png"], mv["meta"], inflate, 1.0, [list(x) for x in lines])
            self._grids = {k: v for k, v in self._grids.items() if k[0] == key[0]}   # this map's grids only
            self._grids[key] = g
            while len(self._grids) > 3:                                              # settings clearance, robot, minimum
                self._grids.pop(next(iter(self._grids)))
        return self._grids[key]

    async def plan_to(self, stop, start=None, map_id=None):
        """Plan from the robot's estimated pose (or `start`) to a stop on `map_id` (default: the working map).
        Raises PlanError."""
        start = start or self.robot.pose_estimate()
        if not start:
            raise planner.PlanError("Robot position unknown - set it on the map (Navigation page)")
        g = await self.grid(map_id or self.robot.working)
        res = await asyncio.to_thread(planner.plan, g, (start["x"], start["y"], start["yaw"]),
                                      (stop["x"], stop["y"], stop.get("yaw", 0.0)), self.cfg.get("plan_via_max_m", 10.0))
        res["start"] = start
        warnings = []
        if res.get("snapped_start"):                    # inside the console's safety margin (walls and unmapped area)
            res["tight"] = True
            warnings.append(TIGHT_START.format(d=res.get("start_clearance", 0.0)))
        gap = res.get("narrowest")
        if gap and gap["width"] < ROBOT_WIDTH_M:         # only with a Wall clearance below the robot's own
            res["narrow"] = gap
            warnings.append(NARROW.format(w=gap["width"], x=gap["x"], y=gap["y"], r=ROBOT_WIDTH_M))
        if warnings:
            res["warning"] = " ".join(warnings)
        return res

    async def check_way(self, stop, start=None, map_id=None):
        """Does the map (`map_id`, default the working map) have a way from the robot to the stop that the robot fits
        through? -> {"narrow": gap or None, "closed": bool, "warning": text or None}; None if the robot position or map
        is unknown. Sends nothing to the robot."""
        start = start or self.robot.pose_estimate()
        map_id = map_id or self.robot.working
        if not start or not map_id:
            return None
        a, b = (start["x"], start["y"], start["yaw"]), (stop["x"], stop["y"], stop.get("yaw", 0.0))
        try:
            try:
                await asyncio.to_thread(planner.plan, await self.grid(map_id, ROBOT_CLEAR_M), a, b, 50.0)
                return {"narrow": None, "closed": False, "warning": None}           # a way the robot fits exists
            except planner.PlanError as exc:
                if not str(exc).startswith("No route"):
                    return None                                                     # start/goal problem: said elsewhere
            try:
                res = await asyncio.to_thread(planner.plan, await self.grid(map_id, MIN_CLEARANCE_M), a, b, 50.0)
            except planner.PlanError as exc:
                if not str(exc).startswith("No route"):
                    return None
                if self.wall_list(map_id):                       # closed by the map, or only by the virtual walls?
                    try:
                        await asyncio.to_thread(planner.plan, await self.grid(map_id, MIN_CLEARANCE_M, walls=False),
                                                a, b, 50.0)
                        return {"narrow": None, "closed": True, "walled": True, "warning": WALLED.format(name=stop["name"])}
                    except planner.PlanError:
                        pass
                return {"narrow": None, "closed": True, "warning": CLOSED.format(name=stop["name"])}
        except (RpcError, OSError):
            return None                                                             # map not available
        gap = res.get("narrowest")
        if gap and gap["width"] < ROBOT_WIDTH_M:
            return {"narrow": gap, "closed": False, "warning": NARROW.format(w=gap["width"], x=gap["x"], y=gap["y"], r=ROBOT_WIDTH_M)}
        return {"narrow": None, "closed": False, "warning": None}

    # ---------------------------------------------------------------- jobs
    def busy(self):
        return bool(self.job and self.job["state"] in ("planning", "running", "paused", "dwell"))

    def public(self):
        if not self.job:
            return None
        j = dict(self.job)
        j.pop("cancel", None)
        j["elapsed"] = (j["ended"] or time.time()) - j["started"]
        return j

    def start(self, kind, name, stops):
        if self.busy():
            raise RpcError("A trip is already running - stop it first")
        if not self.robot.working:
            raise RpcError("No working map - set one first")
        self.job = {"kind": kind, "name": name, "stops": stops, "stop_i": 0, "via_i": 0, "leg": None,
                    "state": "planning", "message": "", "started": time.time(), "ended": None, "task_id": None,
                    "paused": False, "cancel": False, "mode": self.cfg.get("planner", "console"), "blocked_at": None,
                    "wall_hit": None, "reached": -1,       # reached: index of the last stop arrived at (trip speech)
                    "map_id": str(self.robot.working)}     # every goal of this trip goes to the map it started on
        self._task = asyncio.create_task(self._run(self.job))
        return self.job

    def cancel(self, reason="Stopped by the operator", end_trip=True):
        """Stop the job (no more goals). end_trip=False: keep following the robot's task (robot.trip) until the robot
        has taken the ActionCancel - the server's STOP ends it then, so a STOP that didn't get through can be repeated."""
        if self.busy():
            self.job["cancel"] = True
            self._finish(self.job, "cancelled", reason, end_trip=end_trip)

    def set_paused(self, paused):
        if self.busy():
            self.job["paused"] = paused
            self.job["state"] = "paused" if paused else "running"

    def _finish(self, job, state, message, reason="", hint="", end_trip=True):
        if job.get("ended"):
            return
        job["state"], job["message"], job["ended"] = state, message, time.time()
        job["reason"], job["hint"] = reason, hint
        t = self.robot.trip
        if end_trip and t and not t.get("ended"):
            t["ended"], t["state"] = time.time(), {"done": "SUCCESS", "cancelled": "CANCELLED"}.get(state, "FAILED")

    def wall_hit(self, walls, since):
        """The robot heading through a virtual wall: its planned route (any path topic newer than `since`, in the map
        frame) crosses one, or it stands within WALL_NEAR_M of one. -> {name, x, y, how, topic?} or None."""
        segs = [(w["name"], a, b) for w in walls for a, b in zip(w["points"], w["points"][1:])]
        if not segs:
            return None
        for topic, path in list(getattr(self.robot.bridge, "paths", {}).items()):
            if path["at"] < since or path.get("frame", "map") not in ("map", "", "/map"):
                continue
            pts = path["pts"]
            for p1, p2 in zip(pts, pts[1:]):
                for name, a, b in segs:
                    c = seg_cross(p1, p2, a, b)
                    if c:
                        return {"name": name, "x": round(c[0], 2), "y": round(c[1], 2), "how": "route", "topic": topic}
        p = self.robot.live_pose()
        if p:
            for name, a, b in segs:
                d, q = seg_dist((p["x"], p["y"]), a, b)
                if d < WALL_NEAR_M:
                    return {"name": name, "x": round(q[0], 2), "y": round(q[1], 2), "how": "position"}
        return None

    async def _wait(self, job, task_id, since=None):
        """Wait for the robot to finish one navigation task:
        'SUCCESS', 'FAILED', 'DROPPED', 'TIMEOUT', 'STUCK', 'WALL' or 'cancelled'.
        since: when its goal went out (the robot's routes and the timeout count from then)."""
        t0 = since = time.time() if since is None else since
        idle_since = None
        still, still_since = None, time.time()          # where the robot last moved from, and since when
        walls = self.wall_list(job.get("map_id") or self.robot.working)
        while True:
            if job["cancel"]:
                return "cancelled"
            if walls and hasattr(self.robot.bridge, "paths_wanted_until"):
                self.robot.bridge.paths_wanted_until = time.time() + 5     # the bridge follows the robot's route topics
            await asyncio.sleep(POLL_S)
            now = time.time()
            hit = self.wall_hit(walls, since=since) if walls else None
            if hit:
                job["wall_hit"] = hit
                return "WALL"
            try:
                _, st = await asyncio.to_thread(self.api.navigation_state, task_id)
            except RpcError:
                st = None                                   # keep waiting; STOP still works
            if st == "SUCCESS":
                return "SUCCESS"
            if st == "FAILED":
                return "FAILED"
            if st == "PAUSED" or job["paused"]:
                t0 = now - min(now - t0, NAV_TIMEOUT_S - 30)   # don't time out while paused
                still, still_since = None, now
                continue
            if st == "IDLE":
                idle_since = idle_since or now
                if now - idle_since > 4:
                    return "DROPPED"                        # robot went back to idle without arriving
            else:
                idle_since = None
                p = self.robot.live_pose()                  # the robot's own position (bridge or MQTT)
                if p is None:
                    still, still_since = None, now          # can't tell without it
                elif (still is None or math.hypot(p["x"] - still["x"], p["y"] - still["y"]) >= STUCK_MOVE_M
                      or _turn(p["yaw"] - still["yaw"]) >= STUCK_TURN):
                    still, still_since = p, now
                elif now - still_since > STUCK_S:
                    return "STUCK"
            if now - t0 > NAV_TIMEOUT_S:
                return "TIMEOUT"

    async def _cant_go(self, job, leg, stop, j, task_id, result):
        """The robot can't get through: make sure its task is stopped, then end the job saying why and where."""
        stopped = result in ("FAILED", "DROPPED")          # the robot ended the task itself
        if not stopped:                                     # STUCK / TIMEOUT / WALL: it may still be walking
            try:
                await asyncio.to_thread(self.api.navigation_action, "ActionCancel", task_id, confirmed=True)
                stopped = True
            except Exception:  # noqa: BLE001 - say so below, never leave the job hanging
                stopped = False
        way = await self.check_way(stop, map_id=job.get("map_id")) if result not in ("DROPPED", "WALL") else None
        self.robot.forget_pose("navigation did not finish")
        where = f"via-point {j + 1} on the way to {stop['name']}" if j < len(leg["via"]) - 1 else stop["name"]
        reason, hint = fail_reason(result), GENERIC_HINT
        hit = job.get("wall_hit") if result == "WALL" else None
        if hit:
            reason = (f"The robot's own route crosses the virtual wall '{hit['name']}' at ({hit['x']:.1f}, {hit['y']:.1f}) m, "
                      if hit["how"] == "route" else
                      f"The robot came within {WALL_NEAR_M:.1f} m of the virtual wall '{hit['name']}' at "
                      f"({hit['x']:.1f}, {hit['y']:.1f}) m, ") + "so the console cancelled its task before it went through."
            hint = WALL_HINT
        elif way and way["narrow"]:
            gap = way["narrow"]
            job["blocked_at"] = gap
            reason += " " + BLOCKED.format(name=stop["name"], w=gap["width"], x=gap["x"], y=gap["y"], r=ROBOT_WIDTH_M)
            hint = NARROW_HINT.format(r=ROBOT_WIDTH_M)
        elif way and way["closed"]:
            reason += " " + way["warning"]
            hint = "Check the waypoint is on the explored part of this map, or map the area in between again."
        elif j == 0 and leg.get("tight") and result == "FAILED":
            hint = TIGHT_START.format(d=leg.get("start_clearance", 0.0))
        if not stopped:
            hint = "The console could not cancel the robot's task: press STOP NAVIGATION or use the remote. " + hint
        self._finish(job, "failed", f"Can't get to {where} - trip stopped. The robot stands where it stopped.",
                     reason=reason, hint=hint)

    async def _run(self, job):
        robot, api = self.robot, self.api
        map_id = job["map_id"]
        try:
            n = len(job["stops"])
            for i, stop in enumerate(job["stops"]):
                job["stop_i"], job["via_i"], job["state"] = i, 0, "planning"
                if job["mode"] == "console":
                    try:
                        leg = await self.plan_to(stop, map_id=map_id)
                    except planner.PlanError as exc:
                        if robot.pose_estimate():
                            raise
                        leg = {"path": [], "via": [(stop["x"], stop["y"], stop.get("yaw", 0.0))], "length": None,
                               "note": f"{exc} - sent straight to the robot's planner"}
                else:
                    way = await self.check_way(stop, map_id=map_id) if self.wall_list(map_id) else None
                    if way and way.get("walled"):                # the robot would plan straight through a virtual wall
                        self._finish(job, "failed", f"Can't go to {stop['name']}: it is behind a virtual wall - nothing was "
                                     "sent to the robot.", way["warning"], WALL_HINT)
                        return
                    leg = {"path": [], "via": [(stop["x"], stop["y"], stop.get("yaw", 0.0))], "length": None}
                job["leg"] = leg
                for j, (x, y, yaw) in enumerate(leg["via"]):
                    if job["cancel"]:
                        return
                    job["via_i"], job["state"] = j, "paused" if job["paused"] else "running"
                    tid = str(new_task_id())                # named first: STOP and Pause can act while it goes out
                    job["task_id"] = tid
                    robot.start_trip({"name": stop["name"], "x": stop["x"], "y": stop["y"]}, tid)
                    sent_at = time.time()
                    if self.wall_list(map_id) and hasattr(robot.bridge, "paths_wanted_until"):
                        robot.bridge.paths_wanted_until = sent_at + NAV_SEND_TIMEOUT + 5   # its first route counts too
                    # The X2 starts the task at once but lets this request run to its timeout (~3 s). Its task state
                    # is asked only after that: asked sooner, it answered FAILED for a task it was just starting, and
                    # the console gave up on a robot that was walking (robot test 2026-12-16 19:57).
                    got = await asyncio.to_thread(api.navigate_to, map_id, x, y, yaw, confirmed=True, task_id=tid)
                    if str(got or "") not in ("", "0", tid):   # the robot named the task itself: follow that one
                        tid = job["task_id"] = str(got)
                        if robot.trip and not robot.trip.get("ended"):
                            robot.trip["task_id"] = tid
                    if job["cancel"]:                       # STOP came while the goal was on its way: the server's
                        try:                                # cancel may have reached the robot before the goal did
                            await asyncio.to_thread(api.navigation_action, "ActionCancel", tid, confirmed=True)
                        except Exception:  # noqa: BLE001 - the first cancel stands; STOP still works
                            pass
                        return
                    if job["paused"]:                       # likewise a Pause
                        try:
                            await asyncio.to_thread(api.navigation_action, "ActionPause", tid, confirmed=True)
                        except Exception:  # noqa: BLE001 - the operator still has STOP
                            pass
                    result = await self._wait(job, tid, since=sent_at)
                    if result == "cancelled" or job["cancel"]:
                        return
                    if result != "SUCCESS":
                        await self._cant_go(job, leg, stop, j, tid, result)
                        return
                    robot.set_pose(x, y, yaw, f"reached {stop['name']}" if j == len(leg["via"]) - 1 else "reached via-point")
                job["reached"] = i
                if i < n - 1 and stop.get("dwell", 0) > 0:
                    job["state"] = "dwell"
                    until = time.time() + float(stop["dwell"])
                    while time.time() < until:
                        if job["cancel"]:
                            return
                        await asyncio.sleep(0.25)
            self._finish(job, "done", f"Arrived at {job['stops'][-1]['name']}")
        except planner.PlanError as exc:
            stop, msg = job["stops"][job["stop_i"]], str(exc)
            if msg.startswith("No route"):                 # nothing sent: say whether a narrow gap is the cause
                way = await self.check_way(stop)
                if way and way.get("walled"):
                    self._finish(job, "failed", f"Can't get to {stop['name']}: it is behind a virtual wall - nothing was "
                                 "sent to the robot.", way["warning"], "Move the waypoint, or change the virtual walls "
                                 "(Navigation -> Virtual wall).")
                    return
                if way and way["narrow"]:
                    gap = job["blocked_at"] = way["narrow"]
                    msg = NO_ROUTE_GAP.format(c=float(self.cfg.get("plan_inflate_m", 0.45)), w=gap["width"], x=gap["x"], y=gap["y"])
            info = errors.explain(msg)
            self._finish(job, "failed", f"Can't get to {stop['name']}: no route, nothing was sent to the robot.",
                         info["reason"], info["hint"])
        except RpcError as exc:
            info = errors.explain(str(exc), exc.robot_code, command=True)
            self._finish(job, "failed", f"The robot didn't take the goal for {job['stops'][job['stop_i']]['name']}.",
                         info["reason"], info["hint"])
        except Exception as exc:  # never leave a job hanging
            self._finish(job, "failed", "The trip stopped because of an internal error in the console.",
                         f"{exc.__class__.__name__}: {exc}", "Check the console window for details and try again.")
