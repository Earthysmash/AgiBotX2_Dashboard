"""The offline demo (tests/demo_server.py, NO robot) plus a simulated robot SLAM in 3D, for the Dashboard's 3D view:
the generated office as the SLAM's 3D map (walls 2.6 m high, furniture, floor), a SLAM pose walking the office, and
chest-LiDAR sweeps cut from that map (±45° ahead, nearest surface per direction). The 3D map "arrives" once the 3D
view asks for it, as the latched /reloc/map_cloud does after the console subscribes. Teleop (Teleop / Mapping page)
drives the simulated robot instead of a real one. Nothing reaches the network.
--no-slam: a robot whose SLAM licence is refused - no 3D map offered, no SLAM pose, only the LiDAR.

    .venv\\Scripts\\python.exe tests\\demo_slam3d.py [--port 8791] [--no-slam] [other demo_server.py options]
"""
import math
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402

import demo_server  # noqa: E402
from x2console.bridge import TORSO_LIDAR, level_scan  # noqa: E402
from x2console.teleop import Teleop  # noqa: E402

TORSO_Z = 0.78                     # torso above the floor (the map's floor is z = 0 here)
WALK = [(3.0, 1.0), (12.0, 1.0), (24.0, 0.5), (24.0, 7.0), (24.0, 0.5), (24.0, -5.0), (24.0, 0.5), (12.0, 1.0)]
BOXES = ((0, -2, 30, 3), (20, 4, 28, 9), (20, -8, 28, -3), (0, 4, 8, 8))           # demo_server.synthetic_map rooms
DOORS = ((22.5, 25.5, 3.0), (22.5, 25.5, -2.0), (3.0, 5.5, 3.0), (22.5, 25.5, 4.0), (22.5, 25.5, -3.0), (3.0, 5.5, 4.0))
FURNITURE = ((2.0, 1.8, 3.8, 2.4, 1.1), (21.0, 6.0, 23.0, 7.2, 0.75), (2.0, 5.5, 4.0, 6.3, 0.8), (26.0, -6.5, 27.0, -5.5, 1.4))


def office_cloud():
    """The demo office as a FAST-LIO-like 3D map: walls every 10 cm up to 2.6 m, furniture, a sparse floor."""
    pts = []
    zs = np.arange(0.0, 2.61, 0.1)

    def wall(x0, y0, x1, y1):
        n = max(2, int(math.hypot(x1 - x0, y1 - y0) / 0.1))
        for f in np.linspace(0, 1, n):
            x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
            if any(a <= x <= b and abs(y - yd) < 0.2 for a, b, yd in DOORS):
                continue
            pts.extend((x, y, z) for z in zs)

    for x0, y0, x1, y1 in BOXES:
        x0, y0, x1, y1 = x0 - 0.15, y0 - 0.15, x1 + 0.15, y1 + 0.15
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            wall(*a, *b)
        pts.extend((x, y, 0.0) for x in np.arange(x0 + 0.3, x1, 0.5) for y in np.arange(y0 + 0.3, y1, 0.5))
    for x0, y0, x1, y1, h in FURNITURE:
        for z in np.arange(0.0, h + 0.01, 0.1):
            for x in np.arange(x0, x1 + 0.01, 0.1):
                pts += [(x, y0, z), (x, y1, z)]
            for y in np.arange(y0, y1 + 0.01, 0.1):
                pts += [(x0, y, z), (x1, y, z)]
        pts.extend((x, y, h) for x in np.arange(x0, x1, 0.1) for y in np.arange(y0, y1, 0.1))
    return np.asarray(pts, np.float32)


def lidar_sweep(cloud, x, y, yaw, rng):
    """What the chest LiDAR sees from pose (x, y, yaw): the nearest surface per 1° direction (±45° ahead, 0.3-12 m),
    plus the floor ahead, in the LiDAR's own frame (rolled -90°) - at most 6000 points, like bridge.cloud_points."""
    c, s = math.cos(yaw), math.sin(yaw)
    d = cloud - (x, y, TORSO_Z)
    tx, ty = c * d[:, 0] + s * d[:, 1], -s * d[:, 0] + c * d[:, 1]           # map -> torso (level)
    r, az = np.hypot(tx, ty), np.degrees(np.arctan2(ty, tx))
    keep = (r > 0.3) & (r < 12) & (np.abs(az) <= 45) & (cloud[:, 2] > 0.05)
    bins = np.round(az).astype(int) + 45
    near = np.full(91, np.inf)
    np.minimum.at(near, bins[keep], r[keep])
    keep &= r <= near[np.clip(bins, 0, 90)] + 0.15                         # hidden behind a nearer surface: not seen
    torso = np.column_stack((tx[keep], ty[keep], d[keep, 2]))
    fr = rng.uniform(1.0, 6.0 if not np.isfinite(near[45]) else max(1.2, min(6.0, near[45] - 0.2)), 600)
    fa = np.radians(rng.uniform(-40, 40, 600))
    floor = np.column_stack((fr * np.cos(fa), fr * np.sin(fa), np.full(600, -TORSO_Z)))
    torso = np.vstack((torso, floor)) + rng.normal(0, 0.01, (len(torso) + 600, 3))
    if len(torso) > 6000:
        torso = torso[rng.choice(len(torso), 6000, replace=False)]
    p = torso - np.asarray(TORSO_LIDAR[0])
    return np.column_stack((p[:, 0], -p[:, 2], p[:, 1]))                    # torso -> LiDAR (inverse of the -90° roll)


class SimPublisher:
    """Teleop's stand-in for the robot's bridge in the demo: keeps what the console would send, and feed() walks the
    simulated robot by it. Nothing leaves this PC."""
    last = {"cmd": (0.0, 0.0, 0.0), "at": 0.0}

    def __init__(self, url):
        self.alive = True

    async def open(self):
        pass

    async def send(self, vx, vy, wz):
        SimPublisher.last.update(cmd=(vx, vy, wz), at=time.time())

    async def close(self):
        pass


def feed(robot, slam=True):
    """Keeps the demo robot's bridge 'live' with a SLAM pose walking WALK at 0.5 m/s and one sweep a second."""
    cloud, rng = office_cloud(), np.random.default_rng(3)
    legs = list(zip(WALK, WALK[1:] + WALK[:1]))
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in legs)
    t0, last_sweep, prev = time.time(), 0.0, time.time()
    manual, (x, y), yaw = False, WALK[0], 0.0
    while True:
        b, now = robot.bridge, time.time()
        dt, prev = now - prev, now
        tp = getattr(robot, "teleop", None)
        manual = manual or bool(tp and tp.state == "on")      # once teleop is on, the operator walks it (Teleop page)
        if manual:
            vx, vy, wz = SimPublisher.last["cmd"] if now - SimPublisher.last["at"] < 0.25 else (0.0, 0.0, 0.0)
            c, s = math.cos(yaw), math.sin(yaw)
            x, y, yaw = x + (vx * c - vy * s) * dt, y + (vx * s + vy * c) * dt, yaw + wz * dt
        else:
            dist = ((now - t0) * 0.5) % total
            for (ax, ay), (bx, by) in legs:
                seg = math.hypot(bx - ax, by - ay)
                if dist <= seg:
                    f = dist / seg if seg else 0.0
                    x, y, yaw = ax + (bx - ax) * f, ay + (by - ay) * f, math.atan2(by - ay, bx - ax)
                    break
                dist -= seg
        q = (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))
        sp = {"x": x, "y": y, "z": TORSO_Z, "yaw": yaw, "q": q, "frame": "map", "at": now} if slam else None
        b.status, b.slam_pose, b.map_offered, b.robot_topics = "live", sp, slam, 280
        if slam and b.map_cloud is None and now < b.map3d_wanted_until:  # the latched map comes once subscribed
            b.map_cloud = {"points": cloud, "frame": "map", "key": f"1797800000.000000000:{len(cloud)}:{now:.0f}", "at": now}
        if now - last_sweep >= 1.0:
            last_sweep = now
            pts = [tuple(p) for p in lidar_sweep(cloud, x, y, yaw, rng)]
            b.lidar, b.lidar_pose = (pts, now, "lidar_chest_front"), sp
            b.scan2d = (level_scan(pts, q if slam else None), now, {"x": x, "y": y, "yaw": yaw, "at": now} if slam else None)
        time.sleep(0.05)


captured = {}
real_create_app = demo_server.create_app


async def no_bridge(state, url_getter):
    """The simulation owns the bridge state: the console's own bridge loop (no URL in the demo) would set it to
    'off' every 5 s - and teleop rightly switches itself off when the bridge isn't live."""
    import asyncio
    while True:
        await asyncio.sleep(3600)


def create_app(cfg, api, robot, log, **kw):
    captured["robot"] = robot
    robot.teleop = Teleop(robot, cfg, log=log, publisher_factory=SimPublisher, register=False)   # drives the simulation
    threading.Thread(target=feed, args=(robot, "--no-slam" not in SLAM_FLAGS), daemon=True).start()
    return real_create_app(cfg, api, robot, log, **kw)


SLAM_FLAGS = [a for a in sys.argv if a == "--no-slam"]

if __name__ == "__main__":
    sys.argv = [a for a in sys.argv if a != "--no-slam"]          # demo_server.py doesn't know it
    demo_server.create_app = create_app
    demo_server.server_module.run_bridge = no_bridge
    if "--port" not in sys.argv:
        sys.argv += ["--port", "8791"]
    print("demo: + simulated robot SLAM in 3D (Dashboard)", flush=True)
    demo_server.main()
