"""Go to a waypoint on an On-Prem map - without AgiBot's licensed SLAM or navigation.

- Where the robot is: On-Prem's own localization on the saved map (EKF, moved on by the leg odometry between sweeps).
- The way: A* on the map (10 cm cells), never closer than ROBOT_R to a wall or obstacle and preferring SAFE_D, over
  floor the LiDAR has seen free only (unknown counts as blocked); then straightened where the way is clear.
- Walking: turn on the spot towards the way, then walk it (pure pursuit, LOOKAHEAD ahead), slowing near the end; at the
  waypoint turn to its heading. Forward only - the chest LiDAR sees only ±45° in front, nothing behind or beside.
- Stopping: anything within STOP_AHEAD in front of the body (people included) stops it at once; it walks on after the
  way stays clear CLEAR_S, and gives up after BLOCKED_FAIL_S. Also stops when localization is uncertain or lost, or
  the LiDAR goes quiet. It sees only 0.25-1.8 m above the floor: low things are not seen.
- The robot is driven only through the AgiBot Console's teleop (its input source, priority under the remote, its caps
  and dead man): On-Prem itself still never sends the robot anything. Teleop must be enabled in the console; the
  remote control always takes over.
"""
from __future__ import annotations

import heapq
import json
import math
import threading
import time
import urllib.error
import urllib.request

import cv2
import numpy as np

from .geometry import wrap
from .grid import FREE_L, OCC_L

PLAN_RES = 0.10
ROBOT_R = 0.40            # m: never closer to a wall (the X2 needs a ~0.8 m gap)
SAFE_D = 0.80             # m: keep this far from walls where the way allows
SNAP_M = 0.6              # m: a start or goal this close to free floor is moved onto it
V_MAX, V_MIN = 0.30, 0.12  # m/s: walking speed here (the robot starts walking from about 0.1 m/s)
W_MAX = 0.40              # rad/s turning
LOOKAHEAD = 0.6           # m
TURN_FIRST = math.radians(35)   # facing further off the way than this: turn on the spot first
GOAL_TOL, YAW_TOL = 0.15, math.radians(8)
STOP_AHEAD = 0.65         # m free in front of the body needed to walk (plus what half a second at speed covers)
HALF_W = 0.38             # m: half the width the body sweeps
TURN_CLEAR = 0.45         # m: nothing this close in front while turning on the spot
CLEAR_S = 1.5             # s the way must stay clear before walking on
BLOCKED_FAIL_S = 20.0
SCAN_MAX_AGE, SCAN_FAIL_S = 1.5, 5.0
UNCERTAIN_FAIL_S = 3.0
RATE_HZ = 10


class NavError(ValueError):
    pass


# ------------------------------------------------------------------ planning
def plan(grid, start, goal):
    """Way from start (x, y) to goal (x, y) on an OccupancyGrid -> list of (x, y) points (start first, goal last),
    straightened. Raises NavError when there is none."""
    f = max(1, int(round(PLAN_RES / grid.res)))
    h, w = grid.l.shape
    H, W = h // f, w // f
    l = grid.l[:H * f, :W * f].reshape(H, f, W, f)
    occ = (l > OCC_L).any(axis=(1, 3))
    free = (l < FREE_L).any(axis=(1, 3)) & ~occ
    res = grid.res * f
    dist = cv2.distanceTransform((~occ).astype(np.uint8), cv2.DIST_L2, 5) * res
    blocked = (dist < ROBOT_R) | ~free
    cost = 1.0 + 3.0 * np.clip((SAFE_D - dist) / (SAFE_D - ROBOT_R), 0.0, 1.0)

    def cell(p):
        return int(math.floor((p[1] - grid.oy) / res)), int(math.floor((p[0] - grid.ox) / res))

    def centre(c):
        return (grid.ox + (c[1] + 0.5) * res, grid.oy + (c[0] + 0.5) * res)

    def snap(p, what):
        r, c = cell(p)
        k = int(math.ceil(SNAP_M / res))
        best = None
        for dr in range(-k, k + 1):
            for dc in range(-k, k + 1):
                rr, cc = r + dr, c + dc
                if 0 <= rr < H and 0 <= cc < W and not blocked[rr, cc]:
                    d = math.hypot(dr, dc)
                    if d * res <= SNAP_M and (best is None or d < best[0]):
                        best = (d, (rr, cc))
        if best is None:
            raise NavError(f"the {what} is not on free floor of the map, or too close to a wall (keep {ROBOT_R:.1f} m)")
        return best[1]

    s, g = snap(start, "robot"), snap(goal, "waypoint")
    # A*, 8 neighbours
    moves = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
             (-1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)), (1, 1, math.sqrt(2))]
    came, best = {s: None}, {s: 0.0}
    heap = [(0.0, 0.0, s)]
    while heap:
        _, gcost, cur = heapq.heappop(heap)
        if cur == g:
            break
        if gcost > best.get(cur, math.inf):
            continue
        r, c = cur
        for dr, dc, step in moves:
            rr, cc = r + dr, c + dc
            if not (0 <= rr < H and 0 <= cc < W) or blocked[rr, cc]:
                continue
            if dr and dc and (blocked[r, cc] or blocked[rr, c]):         # no cutting corners
                continue
            ng = gcost + step * 0.5 * (cost[r, c] + cost[rr, cc])
            if ng < best.get((rr, cc), math.inf):
                best[(rr, cc)], came[(rr, cc)] = ng, cur
                heapq.heappush(heap, (ng + math.hypot(rr - g[0], cc - g[1]), ng, (rr, cc)))
    if g not in came:
        raise NavError("no way to the waypoint on this map (walls, unknown floor, or gaps under 0.8 m)")
    cells, cur = [], g
    while cur is not None:
        cells.append(cur)
        cur = came[cur]
    pts = [centre(c) for c in reversed(cells)]

    def clear(a, b):
        n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / (res * 0.5)))
        for t in np.linspace(0, 1, n):
            r, c = cell((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            if not (0 <= r < H and 0 <= c < W) or blocked[r, c]:
                return False
        return True

    straight, i = [pts[0]], 0
    while i < len(pts) - 1:
        j = len(pts) - 1
        while j > i + 1 and not clear(pts[i], pts[j]):
            j -= 1
        straight.append(pts[j])
        i = j
    out = [tuple(map(float, start))] + straight[1:-1] + [tuple(map(float, goal))]
    if math.hypot(out[0][0] - straight[0][0], out[0][1] - straight[0][1]) > 0.05:
        out.insert(1, straight[0])
    if math.hypot(out[-1][0] - straight[-1][0], out[-1][1] - straight[-1][1]) > 0.05:
        out.insert(len(out) - 1, straight[-1])
    return out


def path_length(path):
    return float(sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:])))


# ------------------------------------------------------------------ following
class Follower:
    """Pure step function: pose (x, y, yaw), robot-frame 2D LiDAR points, time -> (vx, wz, phase, note)."""

    def __init__(self, path, goal_yaw=None):
        self.path = np.asarray(path, float)
        self.goal_yaw = goal_yaw
        self.seg = 0
        self.phase = "turning"
        self.blocked_since, self.clear_since = None, None

    def remaining(self, pose):
        p = np.asarray(pose[:2])
        rest = path_length(self.path[self.seg + 1:])
        return float(np.hypot(*(self.path[self.seg + 1] - p)) + rest) if self.seg + 1 < len(self.path) else 0.0

    def _project(self, p):
        """Advance the current segment past what the robot has passed; -> point LOOKAHEAD ahead on the way."""
        while self.seg < len(self.path) - 2:
            a, b = self.path[self.seg], self.path[self.seg + 1]
            ab = b - a
            t = np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-9)
            if t >= 1.0 or np.hypot(*(b - p)) < LOOKAHEAD * 0.5:
                self.seg += 1
            else:
                break
        a, b = self.path[self.seg], self.path[self.seg + 1]
        ab = b - a
        t = float(np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-9), 0.0, 1.0))
        q, left, i = a + ab * t, LOOKAHEAD, self.seg
        while True:
            b = self.path[i + 1]
            d = float(np.hypot(*(b - q)))
            if d >= left or i + 1 == len(self.path) - 1:
                return q + (b - q) * min(1.0, left / max(d, 1e-9))
            left -= d
            q, i = b, i + 1

    def _blocked(self, pts, vx, turning):
        if pts is None or not len(pts):
            return False
        pts = np.asarray(pts)
        if turning:
            near = (pts[:, 0] > -0.05) & (np.hypot(pts[:, 0], pts[:, 1]) < TURN_CLEAR)
            return bool(near.any())
        reach = STOP_AHEAD + 0.5 * max(vx, V_MIN)
        ahead = (pts[:, 0] > 0.05) & (pts[:, 0] < reach) & (np.abs(pts[:, 1]) < HALF_W)
        return bool(ahead.any())

    def step(self, pose, pts, now):
        p = np.asarray(pose[:2], float)
        goal = self.path[-1]
        d_goal = float(np.hypot(*(goal - p)))
        if self.phase in ("turning", "walking") and d_goal < GOAL_TOL:
            self.phase = "aligning" if self.goal_yaw is not None else "done"
        if self.phase == "done":
            return 0.0, 0.0, "done", "arrived"
        if self.phase == "aligning":
            e = wrap(self.goal_yaw - pose[2])
            if abs(e) < YAW_TOL:
                self.phase = "done"
                return 0.0, 0.0, "done", "arrived"
            vx, wz, turning = 0.0, float(np.clip(1.2 * e, -W_MAX, W_MAX)), True
        else:
            target = self._project(p)
            e = wrap(math.atan2(target[1] - p[1], target[0] - p[0]) - pose[2])
            if abs(e) > TURN_FIRST or (self.phase == "turning" and abs(e) > TURN_FIRST * 0.5):
                self.phase = "turning"
                vx, wz, turning = 0.0, float(np.clip(1.2 * e, -W_MAX, W_MAX)), True
            else:
                self.phase = "walking"
                speed = min(V_MAX, max(V_MIN, 0.6 * d_goal)) * max(0.3, math.cos(e))
                vx, wz, turning = float(speed), float(np.clip(1.5 * e, -W_MAX, W_MAX)), False
            if turning and 0 < abs(wz) < 0.06:                       # under the robot's turning threshold
                wz = math.copysign(0.06, wz)
        if self._blocked(pts, vx, turning):
            self.clear_since = None
            self.blocked_since = self.blocked_since or now
            return 0.0, 0.0, "blocked", "something in the way - waiting"
        if self.blocked_since is not None:                          # was blocked: wait until it stays clear
            self.clear_since = self.clear_since or now
            if now - self.clear_since < CLEAR_S:
                return 0.0, 0.0, "blocked", "the way is clearing"
            self.blocked_since = self.clear_since = None
        return vx, wz, self.phase, ""


# ------------------------------------------------------------------ the console's teleop: the only way to the robot
class ConsoleDrive:
    """Sends the walking command through the AgiBot Console's teleop (POST /api/teleop/cmd, ~10 a second)."""

    def __init__(self, url="http://127.0.0.1:8780"):
        self.url = url.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _req(self, method, path, body=None, timeout=1.5):
        req = urllib.request.Request(self.url + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-X2-Console": "1"})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read() or b"{}").get("error") or f"HTTP {e.code}"
            except ValueError:
                msg = f"HTTP {e.code}"
            raise NavError(f"the console refused: {msg}") from None
        except (urllib.error.URLError, OSError) as e:
            raise NavError(f"the AgiBot Console doesn't answer at {self.url} ({e.__class__.__name__})") from None

    def ready(self):
        st = self._req("GET", "/api/teleop", timeout=2.0)
        if st.get("state") != "on":
            why = st.get("can_enable") or st.get("reason") or "it is off"
            raise NavError(f"enable Teleop in the console first ({why})")

    def send(self, vx, wz):
        self._req("POST", "/api/teleop/cmd", {"vx": vx, "vy": 0.0, "wz": wz})

    def halt(self):
        try:
            self._req("POST", "/api/teleop/stop", {})
        except NavError:
            pass


# ------------------------------------------------------------------ waypoints and the trip
def _clean(name):
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise NavError("a waypoint needs a name")
    return name


class Navigator:
    def __init__(self, engine, drive=None, clock=time.time):
        self.engine, self.drive, self.clock = engine, drive or ConsoleDrive(), clock
        self.lock = threading.Lock()
        self.job, self.thread, self.stop_flag = None, None, threading.Event()

    # ---- waypoints (per map: maps/<name>/waypoints.json)
    def _wp_file(self, map_name):
        folder = self.engine.maps_dir / map_name
        if not folder.is_dir():
            raise NavError(f"no saved map {map_name}")
        return folder / "waypoints.json"

    def waypoints(self, map_name):
        try:
            f = self._wp_file(map_name)
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        except (NavError, ValueError, OSError):
            return []

    def _save_wps(self, map_name, wps):
        f = self._wp_file(map_name)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(wps, indent=1), encoding="utf-8")
        tmp.replace(f)

    def add_here(self, name):
        """The robot's place and heading now (localizing) as a waypoint of the map in use."""
        inp = self.inputs()
        if inp["pose"] is None or inp["status"] != "tracking":
            raise NavError("the robot isn't placed on the map (Localization: tracking needed)")
        name = _clean(name)
        x, y, yaw = inp["pose"]
        wps = [w for w in self.waypoints(inp["map"]) if w["name"] != name]
        wps.append({"name": name, "x": round(x, 3), "y": round(y, 3), "yaw": round(yaw, 4)})
        self._save_wps(inp["map"], wps)
        return {"map": inp["map"], "waypoints": wps}

    def remove(self, map_name, name):
        wps = [w for w in self.waypoints(map_name) if w["name"] != name]
        self._save_wps(map_name, wps)
        return {"map": map_name, "waypoints": wps}

    # ---- what the engine knows now
    def inputs(self):
        e = self.engine
        with e.lock:
            loc = e.localizer if e.mode == "localizing" else None
            scan, last = e.scan, e.last_sweep_at
            if loc is None:
                return {"map": None, "status": e.mode, "pose": None, "pts": None, "scan_age": None, "grid": None}
            pose = e._pose_now(scan, loc.pose) if loc.pose is not None else None
            return {"map": loc.name, "status": loc.status, "pose": tuple(pose) if pose is not None else None,
                    "pts": np.asarray(scan.points) if scan is not None else None,
                    "scan_age": (time.time() - last) if last else None, "grid": loc.grid}

    # ---- the trip
    def go(self, name):
        with self.lock:
            if self.job and self.job["state"] in ("planning", "turning", "walking", "aligning", "blocked", "waiting"):
                raise NavError("a trip is already running - stop it first")
            inp = self.inputs()
            if inp["map"] is None:
                raise NavError("open a map on the Localization page first")
            if inp["status"] != "tracking" or inp["pose"] is None:
                raise NavError(f"the robot's place isn't sure ({inp['status']}) - place it on the map first")
            wp = next((w for w in self.waypoints(inp["map"]) if w["name"] == name), None)
            if wp is None:
                raise NavError(f"no waypoint {name} on {inp['map']}")
            path = plan(inp["grid"], inp["pose"][:2], (wp["x"], wp["y"]))
            self.drive.ready()
            now = self.clock()
            self.job = {"state": "turning", "target": name, "map": inp["map"], "path": [list(map(lambda v: round(v, 3), p)) for p in path],
                        "length": round(path_length(path), 2), "remaining": round(path_length(path), 2),
                        "started": now, "ended": None, "note": "", "reason": ""}
            self.stop_flag.clear()
            self.thread = threading.Thread(target=self._run, args=(Follower(path, wp.get("yaw")), wp), daemon=True)
            self.thread.start()
            return dict(self.job)

    def stop(self, reason="stopped by the operator"):
        self.stop_flag.set()
        th = self.thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)
        self.drive.halt()
        with self.lock:
            if self.job and self.job["ended"] is None:
                self.job.update(state="stopped", reason=reason, ended=self.clock())
        return self.status()

    def _end(self, state, reason=""):
        self.drive.halt()
        with self.lock:
            self.job.update(state=state, reason=reason, ended=self.clock())

    def _run(self, fol, wp):
        period = 1.0 / RATE_HZ
        limit = self.job["length"] / 0.08 + 60.0
        uncertain_since, quiet_since = None, None
        try:
            while not self.stop_flag.is_set():
                t0 = self.clock()
                if t0 - self.job["started"] > limit:
                    return self._end("failed", "it took too long")
                inp = self.inputs()
                if inp["map"] != self.job["map"]:
                    return self._end("failed", "the map was closed")
                if inp["status"] == "lost" or inp["pose"] is None:
                    return self._end("failed", "the robot lost its place on the map")
                hold = None
                if inp["status"] != "tracking":
                    uncertain_since = uncertain_since or t0
                    if t0 - uncertain_since > UNCERTAIN_FAIL_S:
                        return self._end("failed", f"localization stayed {inp['status']}")
                    hold = "waiting for a sure place on the map"
                else:
                    uncertain_since = None
                if inp["scan_age"] is None or inp["scan_age"] > SCAN_MAX_AGE:
                    quiet_since = quiet_since or t0
                    if t0 - quiet_since > SCAN_FAIL_S:
                        return self._end("failed", "no LiDAR sweeps")
                    hold = "waiting for the LiDAR"
                else:
                    quiet_since = None
                if hold:
                    self.drive.send(0.0, 0.0)
                    with self.lock:
                        self.job.update(state="waiting", note=hold)
                else:
                    vx, wz, phase, note = fol.step(inp["pose"], inp["pts"], t0)
                    if phase == "done":
                        return self._end("done", "arrived")
                    self.drive.send(vx, wz)
                    with self.lock:
                        self.job.update(state=phase, note=note, remaining=round(fol.remaining(inp["pose"]), 2), cmd=[round(vx, 3), round(wz, 3)])
                    if phase == "blocked" and fol.blocked_since and t0 - fol.blocked_since > BLOCKED_FAIL_S:
                        return self._end("failed", f"the way stayed blocked for {BLOCKED_FAIL_S:.0f} s")
                self.stop_flag.wait(max(0.0, period - (self.clock() - t0)))
        except NavError as exc:
            return self._end("failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            return self._end("failed", f"error: {exc}")

    def status(self):
        with self.lock:
            j = dict(self.job) if self.job else None
        if j:
            j["elapsed"] = round((j["ended"] or self.clock()) - j["started"], 1)
        return j

    def view_extra(self):
        """For /api/view: the planned way of a running trip, and the waypoints of the map in use."""
        j = self.status()
        with self.engine.lock:
            name = self.engine.localizer.name if self.engine.mode == "localizing" and self.engine.localizer else None
        return {"plan": j["path"] if j and j["ended"] is None and j["map"] == name else [],
                "waypoints": self.waypoints(name) if name else []}
