"""Go to a waypoint (onprem/nav.py) in the simulated hall - no robot:
- the way keeps 0.4 m from walls, goes round them, refuses waypoints in walls or behind gaps the robot can't pass;
- the follower walks a simulated robot there (forward only, turning on the spot), and turns to the waypoint heading;
- a person standing in the way stops it at a distance, and it walks on after they leave;
- the trip itself: needs teleop on in the console, drives through it, ends "done"; Stop halts it.
Run: python tests/test_nav.py"""
import math
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim  # noqa: E402
from harness import check, done  # noqa: E402
from onprem.geometry import wrap  # noqa: E402
from onprem.grid import OccupancyGrid  # noqa: E402
from onprem.nav import (GOAL_TOL, RATE_HZ, ROBOT_R, YAW_TOL, Follower, Navigator, NavError, path_length,  # noqa: E402
                        plan)


def hall_grid(extra=()):
    """The simulated hall as a map: free inside, walls occupied, the cut-out corner unknown."""
    res, ox, oy = 0.05, -1.0, -1.0
    w, h = int(20 / res), int(14 / res)
    l = np.zeros((h, w), np.float32)
    cx = lambda x: int(round((x - ox) / res))  # noqa: E731
    cy = lambda y: int(round((y - oy) / res))  # noqa: E731
    l[cy(0):cy(12), cx(0):cx(18)] = -2.0
    l[cy(7):cy(12) + 1, cx(11) + 1:cx(18) + 1] = 0.0                  # outside the L: never seen
    for (a, b) in list(sim.WALLS) + list(extra):
        cv2.line(l, (cx(a[0]), cy(a[1])), (cx(b[0]), cy(b[1])), 3.0, 2)
    return OccupancyGrid(res=res, origin=(ox, oy), logodds=l)


G = hall_grid()
path = plan(G, (2.0, 1.5), (16.5, 6.0))
pts = np.array([p for a, b in zip(path, path[1:]) for p in np.linspace(a, b, 20)])
clear = sim.wall_distance(pts)
check("a way round the hall: keeps 0.35 m+ from every wall", path and clear.min() > ROBOT_R - 0.06,
      f"{len(path)} points, {path_length(path):.1f} m, closest wall {clear.min():.2f} m")
check("... straightened: a few turns, not a staircase", len(path) <= 12, f"{len(path)} points")
for goal, word in (((14.5, 2.5), "inside the counter"), ((15.0, 10.0), "on unknown floor")):
    try:
        plan(G, (2.0, 1.5), goal)
        msg = None
    except NavError as exc:
        msg = str(exc)
    check(f"a waypoint {word}: refused", msg is not None, msg)
narrow = hall_grid(extra=[((6, 0), (6, 3.6)), ((6, 4.3), (6, 12))])     # a 0.7 m door in a wall across the hall
try:
    plan(narrow, (2.0, 6.0), (10.0, 6.0))
    msg = None
except NavError as exc:
    msg = str(exc)
check("a 0.7 m door (the robot needs 0.8 m): no way", msg and "no way" in msg, msg)


def drive(start, goal_xy, goal_yaw=None, people=(), leave_at=None, grid=G, max_s=200):
    """Follow a plan with a simulated robot (it answers commands with a 0.3 s lag), LiDAR ±45° ahead at 10 Hz."""
    way = plan(grid, start[:2], goal_xy)
    fol = Follower(way, goal_yaw)
    pose, v, w = list(start), 0.0, 0.0
    t, dt, log, closest_person = 0.0, 1.0 / RATE_HZ, [], 9.0
    while t < max_s:
        crowd = [p for p in people if leave_at is None or t < leave_at]
        scan = sim.raycast(pose, fov=math.radians(90), step=math.radians(1.0), noise=0.0, people=crowd)
        vx, wz, phase, _ = fol.step(pose, scan, t)
        log.append((t, phase, vx, wz))
        if phase == "done":
            return pose, t, log, closest_person, way
        v += (vx - v) * min(1.0, dt / 0.3)
        w += (wz - w) * min(1.0, dt / 0.3)
        pose = [pose[0] + v * math.cos(pose[2]) * dt, pose[1] + v * math.sin(pose[2]) * dt, wrap(pose[2] + w * dt)]
        for cx, cy, r in crowd:
            closest_person = min(closest_person, math.hypot(pose[0] - cx, pose[1] - cy) - r)
        t += dt
    return pose, t, log, closest_person, way


pose, t, log, _, way = drive((2.0, 1.5, math.pi / 2), (10.0, 10.5), goal_yaw=math.pi)
walked = np.array([[0, 0]])
check("the simulated robot walks there (forward only)", math.hypot(pose[0] - 10.0, pose[1] - 10.5) < GOAL_TOL + 0.05
      and all(vx >= 0 for _, _, vx, _ in log), f"ends at ({pose[0]:.2f}, {pose[1]:.2f}) after {t:.0f} s")
check("... and turns to the waypoint's heading", abs(wrap(pose[2] - math.pi)) < YAW_TOL + 0.03, f"{math.degrees(pose[2]):.1f} deg")
check("... at most 0.3 m/s, turning at most 0.4 rad/s", max(vx for _, _, vx, _ in log) <= 0.3 + 1e-9
      and max(abs(wz) for _, _, _, wz in log) <= 0.4 + 1e-9)

person = (6.0, 1.5 + 0.0, 0.25)                                         # stands on the way along the bottom corridor
pose_p, t_p, log_p, closest, way_p = drive((2.0, 1.5, 0.0), (8.0, 1.6), people=[person])
stopped = [ph for _, ph, _, _ in log_p if ph == "blocked"]
check("a person standing in the way: it stops and waits", stopped and math.hypot(pose_p[0] - 8.0, pose_p[1] - 1.6) > 1.0,
      f"{len(stopped)} blocked ticks, stands at ({pose_p[0]:.2f}, {pose_p[1]:.2f})")
check("... at a safe distance from them", closest > 0.3, f"closest {closest:.2f} m")
pose_l, t_l, log_l, closest_l, _ = drive((2.0, 1.5, 0.0), (8.0, 1.6), people=[person], leave_at=20.0)
check("... and walks on once they leave", math.hypot(pose_l[0] - 8.0, pose_l[1] - 1.6) < GOAL_TOL + 0.05 and t_l > 20.0,
      f"arrives after {t_l:.0f} s")


# ------------------------------------------------------------------ the trip, with a fake engine and a fake console
class FakeLoc:
    def __init__(self, grid):
        self.name, self.status, self.grid, self.pose = "Hall", "tracking", grid, (2.0, 1.5, 0.0)


class FakeScan:
    def __init__(self, pose):
        self.points = sim.raycast(pose, fov=math.radians(90), step=math.radians(1.0), noise=0.0)


class FakeEngine:
    def __init__(self, folder):
        self.lock = threading.RLock()
        self.maps_dir = folder
        (folder / "Hall").mkdir(parents=True, exist_ok=True)
        self.mode, self.localizer = "localizing", FakeLoc(G)
        self.scan, self.last_sweep_at = FakeScan(self.localizer.pose), time.time()

    def _pose_now(self, scan, pose):
        return pose


class FakeDrive:
    """The console's teleop, simulated: commands move the fake robot (no lag)."""
    def __init__(self, eng):
        self.eng, self.on, self.sent, self.halted, self.last = eng, False, 0, 0, time.time()

    def ready(self):
        if not self.on:
            raise NavError("enable Teleop in the console first (it is off)")

    def send(self, vx, wz):
        now = time.time()
        dt, self.last = min(0.2, now - self.last), now
        with self.eng.lock:
            x, y, a = self.eng.localizer.pose
            self.eng.localizer.pose = (x + vx * math.cos(a) * dt, y + vx * math.sin(a) * dt, wrap(a + wz * dt))
            self.eng.scan, self.eng.last_sweep_at = FakeScan(self.eng.localizer.pose), now
        self.sent += 1

    def halt(self):
        self.halted += 1


import tempfile  # noqa: E402

eng = FakeEngine(Path(tempfile.mkdtemp()))
fd = FakeDrive(eng)
nav = Navigator(eng, drive=fd)
nav.add_here("Start")
with eng.lock:
    eng.localizer.pose = (3.5, 1.5, 0.0)
nav.add_here("Desk")
with eng.lock:
    eng.localizer.pose = (2.0, 1.5, 0.0)
check("waypoints saved at the robot's place, per map", [w["name"] for w in nav.waypoints("Hall")] == ["Start", "Desk"])
try:
    nav.go("Desk")
    msg = None
except NavError as exc:
    msg = str(exc)
check("Go with the console's teleop off: refused, says so", msg and "Teleop" in msg, msg)
fd.on = True
job = nav.go("Desk")
check("Go: a planned way, walking through the console", job["state"] in ("turning", "walking") and job["length"] > 1.0, str(job)[:120])
end = time.time() + 30
while nav.status()["ended"] is None and time.time() < end:
    time.sleep(0.2)
st = nav.status()
check("... arrives: done, and the console told to stop", st["state"] == "done" and fd.halted >= 1 and fd.sent > 10,
      f"{st['state']} {st.get('reason')} after {st['elapsed']} s, {fd.sent} commands")
check("the plan shows on the map while running, not after", nav.view_extra()["plan"] == [] and len(nav.view_extra()["waypoints"]) == 2)
job = nav.go("Start")
time.sleep(1.0)
st = nav.stop()
check("Stop: halts at once", st["state"] == "stopped" and fd.halted >= 2, str(st)[:120])
nav.remove("Hall", "Start")
check("a waypoint can be removed", [w["name"] for w in nav.waypoints("Hall")] == ["Desk"])
done()
