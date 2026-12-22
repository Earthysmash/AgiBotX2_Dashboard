"""From robot messages to what mapping uses.

cloud_xyz      a sensor_msgs/PointCloud2 (decoded) -> (N, 3) float32 points
OdomHistory    the leg odometry as a short pose history, for the pose at a LiDAR sweep's own time
ScanBuilder    one sweep + the odometry pose at its time -> a Scan: level 2D points around the robot (x forward, y left,
               metres) from a height band above the floor, and the robot's planar pose in the odometry frame

Frames (robot's /tf_static): the leg odometry is the pose of lidar_imu_chest_front in leg_odom (gravity-aligned, z = 0
about the floor); sweeps are in lidar_chest_front; the robot's position and heading are those of torso_link.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import cv2
import numpy as np

from . import robot_model as rm
from .geometry import Rigid, quat_slerp

_NUMPY = {1: "i1", 2: "u1", 3: "i2", 4: "u2", 5: "i4", 6: "u4", 7: "f4", 8: "f8"}   # sensor_msgs/PointField types
DEFAULT_SENSOR_H = 0.92       # LiDAR height above the floor until sweeps show the floor (IMU 0.909 m + 0.016 m)
BODY_BOX = (-0.55, 0.45, -0.45, 0.45)   # x0, x1, y0, y1 around the torso (m): the robot's own arms, never a wall


def stamp_of(msg):
    s = (msg.get("header") or {}).get("stamp") or {}
    return float(s.get("sec", 0)) + float(s.get("nanosec", 0)) * 1e-9


def cloud_xyz(msg):
    """PointCloud2 -> (N, 3) float32 array of its finite, non-zero points (empty if the sweep has no x/y/z)."""
    empty = np.zeros((0, 3), np.float32)
    fields = {f["name"]: f for f in msg.get("fields") or []}
    if not all(k in fields for k in "xyz"):
        return empty
    width, height = int(msg.get("width") or 0), int(msg.get("height") or 0)
    step, row = int(msg.get("point_step") or 0), int(msg.get("row_step") or 0)
    data = msg.get("data") or b""
    if width <= 0 or height <= 0 or step <= 0:
        return empty
    end = ">" if msg.get("is_bigendian") else "<"
    try:
        dtype = np.dtype({"names": ["x", "y", "z"],
                          "formats": [end + _NUMPY[int(fields[k]["datatype"])] for k in "xyz"],
                          "offsets": [int(fields[k]["offset"]) for k in "xyz"], "itemsize": step})
    except (KeyError, ValueError, TypeError):
        return empty
    row = row or width * step
    parts = []
    for r in range(height):
        start = r * row
        n = min(width, (len(data) - start) // step) if len(data) > start else 0
        if n <= 0:                                  # truncated message: use what is there
            break
        parts.append(np.frombuffer(data, dtype=dtype, count=n, offset=start))
    if not parts:
        return empty
    a = np.concatenate(parts) if len(parts) > 1 else parts[0]
    pts = np.column_stack((a["x"], a["y"], a["z"])).astype(np.float32)
    pts = pts[np.isfinite(pts).all(axis=1)]
    return pts[(np.abs(pts).max(axis=1) < 1000.0) & (np.abs(pts).sum(axis=1) > 1e-6)]   # (0, 0, 0) = no return


class OdomHistory:
    """Leg odometry poses in time order (robot clock); pose_at(t) interpolates between the two around t."""

    def __init__(self, keep_s=30.0):
        self.keep_s = keep_s
        self.t, self.p, self.q = [], [], []

    def __len__(self):
        return len(self.t)

    def add(self, t, p, q):
        t = float(t)
        if self.t and t <= self.t[-1]:
            if t >= self.t[-1] - 2.0:
                return                              # repeated or out of order: keep the history increasing
            self.t, self.p, self.q = [], [], []     # the robot's clock went back (a restart): start over
        self.t.append(t)
        self.p.append(np.asarray(p, dtype=float))
        self.q.append(np.asarray(q, dtype=float))
        if self.t[0] < t - self.keep_s - 5.0:       # trim in batches
            i = bisect.bisect_left(self.t, t - self.keep_s)
            del self.t[:i], self.p[:i], self.q[:i]

    def newest(self):
        return self.t[-1] if self.t else None

    def latest(self):
        """(t, position, quaternion) of the newest message, or None."""
        return (self.t[-1], self.p[-1], self.q[-1]) if self.t else None

    def oldest(self):
        return self.t[0] if self.t else None

    def pose_at(self, t, max_ahead=0.3):
        """(position, quaternion) at robot time t; None if t is before the history or more than max_ahead s after it."""
        if not self.t or t < self.t[0]:
            return None
        if t >= self.t[-1]:
            return (self.p[-1], self.q[-1]) if t - self.t[-1] <= max_ahead else None
        i = bisect.bisect_right(self.t, t)          # t[i-1] <= t < t[i]
        t0, t1 = self.t[i - 1], self.t[i]
        f = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
        return self.p[i - 1] + f * (self.p[i] - self.p[i - 1]), quat_slerp(self.q[i - 1], self.q[i], f)


@dataclass
class Scan:
    t: float                          # robot time of the sweep (s)
    odom: tuple                       # the robot's planar pose (x, y, yaw) in the odometry frame at that time
    points: np.ndarray                # (N, 2) float32 level points in the robot frame: x forward, y left (m)
    sensor: tuple = (0.10, 0.0)       # where the LiDAR is in the robot frame (x, y)
    cloud: np.ndarray | None = None   # (M, 3) int16 cm: robot-frame points, z = height above the floor (recordings)
    sensor_h: float = DEFAULT_SENSOR_H
    raw: int = 0                      # points in the sweep


def thin(points, cell):
    """One point per cell of this size (the first of each), in the original order."""
    if len(points) == 0:
        return points
    k = np.floor(points / cell).astype(np.int64)
    key = k[:, 0] * 2_000_003 + k[:, 1]
    if k.shape[1] > 2:
        key = key * 4_001 + k[:, 2]
    _, first = np.unique(key, return_index=True)
    return points[np.sort(first)]


def in_body(x, y):
    x0, x1, y0, y1 = BODY_BOX
    return (x > x0) & (x < x1) & (y > y0) & (y < y1)


@dataclass
class Band:
    min_h: float = 0.25      # keep what stands this high above the floor ... (lower: floor bumps, cables)
    max_h: float = 1.80      # ... up to this high (higher: ceiling, lights)
    min_range: float = 0.35  # from the LiDAR, m
    max_range: float = 15.0
    cell: float = 0.05       # one point per 5 cm
    nearest_deg: float = 0.5  # then only the nearest point in each 0.5 deg direction, like a 2D laser scanner: desk
                              # tops, chair seats and whatever is behind the first obstacle no longer fill the map with
                              # blobs (real "Lab" run: walls 23 m2 -> 4 m2). 0 = keep every point.
    lonely: bool = True       # drop lone points: before that step, points with no other within +-10 cm (LiDAR noise,
                              # edge echoes - one could be "the nearest" in its direction); after it, points with fewer
                              # than 2 others within +-15 cm (a lone chair leg, a stray echo: specks on the map)


def drop_lonely(points, cell=0.05, reach=2, min_neighbours=1):
    """Keep the points with at least min_neighbours others within +-reach cells (a square, cell metres each)."""
    if len(points) == 0:
        return points
    k = np.floor(points[:, :2] / cell).astype(np.int64)
    ij = k - (k.min(axis=0) - reach)
    img = np.zeros((int(ij[:, 1].max()) + reach + 1, int(ij[:, 0].max()) + reach + 1), np.float32)
    np.add.at(img, (ij[:, 1], ij[:, 0]), 1.0)
    count = cv2.boxFilter(img, -1, (2 * reach + 1, 2 * reach + 1), normalize=False, borderType=cv2.BORDER_CONSTANT)
    return points[count[ij[:, 1], ij[:, 0]] - 1 >= min_neighbours - 1e-3]


def scan_points(points, sensor, band):
    """Level band points (one per 5 cm, robot frame) -> the scan used for maps and matching."""
    if band.lonely:
        points = drop_lonely(points, band.cell, reach=2, min_neighbours=1)
    points = nearest_per_direction(points, sensor, band.nearest_deg)
    if band.lonely:
        points = drop_lonely(points, band.cell, reach=3, min_neighbours=2)
    return points.astype(np.float32)


def nearest_per_direction(points, sensor, step_deg):
    """The nearest point in each step_deg direction seen from the LiDAR (points: (N, 2) robot frame)."""
    if step_deg <= 0 or len(points) == 0:
        return points
    rel = points - np.asarray(sensor, dtype=points.dtype)
    d = np.hypot(rel[:, 0], rel[:, 1])
    b = np.floor((np.arctan2(rel[:, 1], rel[:, 0]) + math.pi) / math.radians(step_deg)).astype(np.int64)
    order = np.lexsort((d, b))
    first = np.ones(len(order), bool)
    first[1:] = b[order[1:]] != b[order[:-1]]
    return points[np.sort(order[first])]


def band_points(cloud_cm, sensor, band=Band()):
    """A recorded (M, 3) int16 cm cloud -> the 2D points of the height band (the same rules as ScanBuilder)."""
    if cloud_cm is None or len(cloud_cm) == 0:
        return np.zeros((0, 2), np.float32)
    c = np.asarray(cloud_cm, dtype=np.float64) / 100.0
    rng = np.hypot(c[:, 0] - sensor[0], c[:, 1] - sensor[1])
    keep = ((c[:, 2] >= band.min_h) & (c[:, 2] <= band.max_h) & (rng >= band.min_range) & (rng <= band.max_range)
            & ~in_body(c[:, 0], c[:, 1]))
    return scan_points(thin(c[keep, :2], band.cell), sensor, band)


class ScanBuilder:
    """Sweep (LiDAR frame) + leg odometry pose at its time -> Scan."""

    def __init__(self, band=None):
        self.band = band or Band()
        self.sensor_h = None              # LiDAR height above the floor, learnt from sweeps that see the floor
        self.set_static(rm.STATIC)

    def set_static(self, static):
        t, q = static[(rm.LIDAR_FRAME, rm.IMU_FRAME)]
        self.T_IL = Rigid.from_tq(t, q).inverse()       # the LiDAR's pose in the IMU frame
        t, q = static[(rm.TORSO_FRAME, rm.LIDAR_FRAME)]
        self.T_LT = Rigid.from_tq(t, q).inverse()       # the torso's pose in the LiDAR frame

    def planar(self, odom_p, odom_q):
        """The robot's planar pose (torso x, y and heading) in the odometry frame, from a leg odometry message."""
        T_OT = Rigid.from_tq(odom_p, odom_q) @ self.T_IL @ self.T_LT
        return float(T_OT.t[0]), float(T_OT.t[1]), math.atan2(T_OT.R[1, 0], T_OT.R[0, 0])

    def build(self, t, pts, odom_p, odom_q, keep_cloud=False):
        if len(pts) == 0:
            return None
        b = self.band
        T_OL = Rigid.from_tq(odom_p, odom_q) @ self.T_IL  # LiDAR in the odometry frame
        T_OT = T_OL @ self.T_LT                         # torso in the odometry frame
        yaw = math.atan2(T_OT.R[1, 0], T_OT.R[0, 0])    # where the torso's x axis points, seen from above
        P = T_OL.apply(pts)
        c, s = math.cos(yaw), math.sin(yaw)
        dx, dy = P[:, 0] - T_OT.t[0], P[:, 1] - T_OT.t[1]
        bx, by = c * dx + s * dy, -s * dx + c * dy       # robot frame: x forward, y left
        ex, ey = T_OL.t[0] - T_OT.t[0], T_OL.t[1] - T_OT.t[1]
        lx, ly = c * ex + s * ey, -s * ex + c * ey       # the LiDAR in the robot frame
        rng = np.hypot(bx - lx, by - ly)
        dz = P[:, 2] - T_OL.t[2]                        # height relative to the LiDAR
        self._learn_floor(dz, rng, float(T_OL.t[2]))
        zf = dz + self.sensor_h                         # height above the floor
        keep = ((zf >= b.min_h) & (zf <= b.max_h) & (rng >= b.min_range) & (rng <= b.max_range)
                & ~in_body(bx, by))
        points = scan_points(thin(np.column_stack((bx[keep], by[keep])), b.cell), (lx, ly), b)
        cloud = None
        if keep_cloud:
            k = (zf > -0.3) & (zf < 2.5) & (rng >= b.min_range) & (rng <= b.max_range)
            cloud = np.round(thin(np.column_stack((bx[k], by[k], zf[k])), b.cell) * 100).astype(np.int16)
        return Scan(float(t), (float(T_OT.t[0]), float(T_OT.t[1]), yaw), points, (float(lx), float(ly)), cloud,
                    float(self.sensor_h), int(len(pts)))

    def _learn_floor(self, dz, rng, lidar_z):
        """The floor is the lowest few percent of the points 0.4-5 m away, when that gives a believable LiDAR height."""
        est = None
        near = (rng > 0.4) & (rng < 5.0)
        if near.sum() >= 200:
            cand = -float(np.percentile(dz[near], 3))
            if 0.4 <= cand <= 1.6:
                est = cand
        if est is None and self.sensor_h is None and 0.4 <= lidar_z <= 1.6:
            est = lidar_z                               # the leg odometry's z = 0 is about the floor
        if est is not None:
            self.sensor_h = est if self.sensor_h is None else 0.9 * self.sensor_h + 0.1 * est
        if self.sensor_h is None:
            self.sensor_h = DEFAULT_SENSOR_H
