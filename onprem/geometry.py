"""The little geometry mapping needs: 3D rigid transforms (from ROS transforms) and planar poses (x, y, yaw)."""
from __future__ import annotations

import math

import numpy as np


def quat_matrix(q):
    """Rotation matrix of a quaternion (x, y, z, w); it need not be exactly unit length."""
    x, y, z, w = (float(v) for v in q)
    n = x * x + y * y + z * z + w * w
    if n < 1e-12:
        return np.eye(3)
    s = 2.0 / n
    return np.array([
        [1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
        [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
        [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)]])


def matrix_quat(R):
    """Quaternion (x, y, z, w) of a rotation matrix."""
    R = np.asarray(R, dtype=float)
    tr = R[0, 0] + R[1, 1] + R[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return ((R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s, 0.25 * s)
    if R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        return (0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s, (R[2, 1] - R[1, 2]) / s)
    if R[1, 1] > R[2, 2]:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        return ((R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s, (R[0, 2] - R[2, 0]) / s)
    s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
    return ((R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s, (R[1, 0] - R[0, 1]) / s)


def quat_slerp(q0, q1, f):
    """Spherical interpolation between two quaternions (x, y, z, w), f in 0..1."""
    q0, q1 = np.asarray(q0, dtype=float), np.asarray(q1, dtype=float)
    d = float(np.dot(q0, q1))
    if d < 0:                                   # the shorter way round
        q1, d = -q1, -d
    if d > 0.9995:
        q = q0 + f * (q1 - q0)
        return q / np.linalg.norm(q)
    th = math.acos(min(1.0, d))
    s = math.sin(th)
    return (math.sin((1 - f) * th) / s) * q0 + (math.sin(f * th) / s) * q1


class Rigid:
    """p_parent = R @ p_child + t: a child frame's pose in its parent (what a ROS transform parent -> child holds)."""
    __slots__ = ("R", "t")

    def __init__(self, R=None, t=None):
        self.R = np.eye(3) if R is None else np.asarray(R, dtype=float)
        self.t = np.zeros(3) if t is None else np.asarray(t, dtype=float)

    @classmethod
    def from_tq(cls, t, q):
        return cls(quat_matrix(q), t)

    def inverse(self):
        return Rigid(self.R.T, -self.R.T @ self.t)

    def __matmul__(self, other):
        return Rigid(self.R @ other.R, self.R @ other.t + self.t)

    def apply(self, pts):
        """(N, 3) points in the child frame -> the parent frame."""
        return np.asarray(pts, dtype=float) @ self.R.T + self.t


def wrap(a):
    """Angle in -pi..pi."""
    return (a + math.pi) % (2 * math.pi) - math.pi


def compose(a, b):
    """Pose b given relative to pose a -> in a's frame of reference. Poses are (x, y, yaw)."""
    c, s = math.cos(a[2]), math.sin(a[2])
    return (a[0] + c * b[0] - s * b[1], a[1] + s * b[0] + c * b[1], wrap(a[2] + b[2]))


def inverse(a):
    c, s = math.cos(a[2]), math.sin(a[2])
    return (-c * a[0] - s * a[1], s * a[0] - c * a[1], wrap(-a[2]))


def between(a, b):
    """b seen from a, so that compose(a, between(a, b)) == b."""
    return compose(inverse(a), b)


def to_world(pose, pts):
    """(N, 2) points relative to a pose -> the pose's frame of reference."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 2)
    c, s = math.cos(pose[2]), math.sin(pose[2])
    return np.column_stack((pose[0] + c * pts[:, 0] - s * pts[:, 1], pose[1] + s * pts[:, 0] + c * pts[:, 1]))
