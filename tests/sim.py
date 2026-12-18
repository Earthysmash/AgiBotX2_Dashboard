"""A simulated floor for the tests: walls as line segments, a front-facing LiDAR that sees them, a walk through the
rooms, and leg odometry that drifts the way real odometry does."""
import math

import numpy as np

from onprem.geometry import between, compose, wrap
from onprem.sensors import Scan


def box(x0, y0, x1, y1):
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]


# An L-shaped hall (18 x 12 m) with a partition, a short wall, pillars and a counter - nothing symmetric, like a lobby
WALLS = [((0, 0), (18, 0)), ((18, 0), (18, 7)), ((18, 7), (11, 7)), ((11, 7), (11, 12)), ((11, 12), (0, 12)),
         ((0, 12), (0, 0)), ((6, 4), (6, 9)), ((9, 0), (9, 2.5))]
WALLS += box(13, 2, 16, 3) + box(3, 3, 3.4, 3.4) + box(8.5, 9.5, 8.9, 9.9) + box(14.5, 5, 14.9, 5.4)
SEGS = np.array([[a[0], a[1], b[0], b[1]] for a, b in WALLS], dtype=float)

ROUTE = [(2, 1.5), (8, 1.5), (8, 4.2), (16.5, 4.2), (16.5, 6.0), (10, 6.0), (10, 10.5), (2, 10.5), (2, 1.5), (4, 1.5)]


def raycast(pose, segs=SEGS, fov=math.radians(220), step=math.radians(0.5), max_range=20.0, noise=0.01, rng=None):
    """2D points (robot frame: x forward, y left) a LiDAR at pose would see; noise = range noise (m)."""
    angles = np.arange(-fov / 2, fov / 2 + 1e-9, step)
    th = pose[2] + angles
    d = np.column_stack((np.cos(th), np.sin(th)))
    q, e = segs[:, :2], segs[:, 2:] - segs[:, :2]
    qp = q[None, :, :] - np.array(pose[:2])[None, None, :]
    denom = d[:, :1] * e[None, :, 1] - d[:, 1:] * e[None, :, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (qp[..., 0] * e[None, :, 1] - qp[..., 1] * e[None, :, 0]) / denom
        u = (qp[..., 0] * d[:, None, 1] - qp[..., 1] * d[:, None, 0]) / denom
    ok = (np.abs(denom) > 1e-12) & (t > 0.05) & (u >= 0) & (u <= 1)
    t = np.where(ok, t, np.inf).min(axis=1)
    hit = t < max_range
    r = t[hit] + (rng.normal(0, noise, int(hit.sum())) if rng is not None and noise else 0.0)
    a = angles[hit]
    return np.column_stack((r * np.cos(a), r * np.sin(a))).astype(np.float32)


def walk(route=ROUTE, step=0.2, turn=math.radians(7.5)):
    """True poses along the route: straight steps of `step` m, turning on the spot in `turn` steps at corners."""
    x, y = route[0]
    yaw = math.atan2(route[1][1] - y, route[1][0] - x)
    poses = [(x, y, yaw)]
    for (ax, ay), (bx, by) in zip(route, route[1:]):
        target = math.atan2(by - ay, bx - ax)
        while abs(wrap(target - yaw)) > 1e-9:
            yaw = wrap(yaw + max(-turn, min(turn, wrap(target - yaw))))
            poses.append((x, y, yaw))
        n = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / step)))
        for i in range(1, n + 1):
            x, y = ax + (bx - ax) * i / n, ay + (by - ay) * i / n
            poses.append((x, y, yaw))
    return poses


def odometry(true_poses, scale=1.04, turn_scale=1.03, yaw_per_m=math.radians(1.2), noise=(0.005, math.radians(0.2)),
             start=(5.0, -3.0, 0.7), seed=1):
    """What drifting leg odometry reports: steps 4% too long, turns 3% too big, the heading creeping 1.2 deg per metre,
    plus noise - in an odometry frame of its own (starting at `start`)."""
    rng = np.random.default_rng(seed)
    out = [start]
    for a, b in zip(true_poses, true_poses[1:]):
        dx, dy, dth = between(a, b)
        dist = math.hypot(dx, dy)
        out.append(compose(out[-1], (dx * scale + rng.normal(0, noise[0]), dy * scale + rng.normal(0, noise[0]),
                                     dth * turn_scale + yaw_per_m * dist + rng.normal(0, noise[1]))))
    return out


def scans(true_poses, odom_poses, seed=2, with_cloud=False, dt=0.3):
    """Scans for a walk: LiDAR points from the true poses, odometry from odom_poses (sensor at the robot's origin)."""
    rng = np.random.default_rng(seed)
    out = []
    for i, (tp, op) in enumerate(zip(true_poses, odom_poses)):
        pts = raycast(tp, rng=rng)
        cloud = None
        if with_cloud:                                   # a wall slice at 1 m plus some floor points (dropped later)
            z = np.full((len(pts), 1), 1.0, np.float32)
            floor = np.column_stack((pts[::5] * 0.5, np.full((len(pts[::5]), 1), 0.02, np.float32)))
            cloud = np.round(np.vstack((np.hstack((pts, z)), floor)) * 100).astype(np.int16)
        out.append(Scan(1000.0 + i * dt, op, pts, (0.0, 0.0), cloud, 0.92, len(pts)))
    return out


def pose_error(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1]), abs(math.degrees(wrap(a[2] - b[2])))


def wall_distance(xy, segs=SEGS):
    """Distance from each point (N, 2) to the nearest wall segment."""
    p = np.asarray(xy, float)[:, None, :]
    a, b = segs[None, :, :2], segs[None, :, 2:]
    ab = b - a
    t = np.clip(((p - a) * ab).sum(-1) / (ab * ab).sum(-1), 0, 1)
    return np.linalg.norm(p - (a + t[..., None] * ab), axis=-1).min(axis=1)
