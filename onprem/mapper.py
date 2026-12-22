"""Build a map while the operator drives the robot around (or later, from a recording).

An EKF (ekf.py) carries the robot's pose: the leg odometry predicts how far it moved since the last sweep, and
matching the sweep against the map built so far corrects it - weighed by how sure that match is, and refused when it
disagrees beyond both uncertainties. The sweep is then added to the map, except for the points that landed on floor
already seen empty (people walking through: their trail is not painted; the floor up to them is still cleared).
The map's frame is the robot's pose at the first sweep. At save time the run is voted over again (clean.py).
"""
from __future__ import annotations

import math

import numpy as np

from .ekf import PoseEKF
from .geometry import between
from .grid import OccupancyGrid
from .matcher import HEADING_PRIOR, Field, changed_mask, match

MIN_SCORE, MIN_INLIERS = 0.30, 0.35     # a weaker fit is not used: the odometry's prediction stands for that sweep
LIN_WINDOW, ANG_WINDOW = 0.35, math.radians(10)
INSERT_MOVE, INSERT_TURN, INSERT_EVERY_S = 0.10, math.radians(3), 5.0   # standing still: a sweep every 5 s
# (every 2 s thickened the walls with each small wobble of the pose)
FIRST_SWEEPS = 1    # the first sweep starts the map; every later one is matched first (adding a few unmatched ones
                    # tilted the whole map by the odometry's error - 15 cm off in the simulated hall)


class Mapper:
    def __init__(self, res=0.05, sigma=0.1):
        self.grid = OccupancyGrid(res)
        self.sigma = sigma
        self.ekf = None
        self.pose = None                # the robot (torso) on the map: (x, y, yaw)
        self.odom = None                # odometry pose of the last sweep
        self.path = []                  # [(t, x, y, yaw)] one per sweep
        self.field, self.field_version = None, -1
        self.last_insert = None         # (t, pose)
        self.sweeps = self.inserted = self.matched = self.weak = self.refused = 0
        self.score = self.inliers = self.changed = None
        self.moving = None              # the last sweep's points that landed on floor seen empty (bool mask)

    def add(self, scan):
        """Place one Scan on the map and add it; returns its pose on the map."""
        self.sweeps += 1
        if self.ekf is None:            # the map's origin: exactly where the robot stands at the first sweep
            self.ekf = PoseEKF((0.0, 0.0, 0.0), sigma_xy=0.001, sigma_th=math.radians(0.05))
        else:
            self.ekf.predict(between(self.odom, scan.odom))
        pose = self.ekf.pose
        moving = None
        if self.inserted >= FIRST_SWEEPS and len(scan.points) >= 30:
            if self.field is None or self.field_version != self.grid.version:
                self.field, self.field_version = Field.from_grid(self.grid, self.sigma, with_free=True), self.grid.version
            moving = changed_mask(self.field, scan.points, pose)
            self.changed = float(moving.mean())
            m = match(self.field, np.asarray(scan.points)[~moving], pose, LIN_WINDOW, ANG_WINDOW, prior=HEADING_PRIOR)
            self.score, self.inliers = m.score, m.inliers
            if m.score >= MIN_SCORE and m.inliers >= MIN_INLIERS and m.cov is not None:
                if self.ekf.update(m.pose, m.cov, take=True):   # the gate refuses wrong fits; good ones are taken
                    self.matched += 1
                else:
                    self.refused += 1   # fits somewhere the odometry says it cannot be: not used
            else:
                self.weak += 1
        pose = self.ekf.pose
        self.pose, self.odom, self.moving = pose, scan.odom, moving
        self.path.append((scan.t, *pose))
        if self._due(scan.t, pose) and self.grid.insert(pose, scan.points, scan.sensor, moving):
            self.inserted += 1
            self.last_insert = (scan.t, pose)
        return pose

    def _due(self, t, pose):
        if self.inserted < FIRST_SWEEPS or self.last_insert is None:
            return True
        t0, p0 = self.last_insert
        d = between(p0, pose)
        return math.hypot(d[0], d[1]) >= INSERT_MOVE or abs(d[2]) >= INSERT_TURN or t - t0 >= INSERT_EVERY_S

    def poses(self):
        return [p[1:] for p in self.path]

    def summary(self):
        tried = self.matched + self.weak + self.refused
        return {"sweeps": self.sweeps, "added": self.inserted, "matched": self.matched, "weak": self.weak,
                "refused": self.refused, "matched_share": round(self.matched / tried, 3) if tried else None,
                "path_m": round(sum(math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(self.path, self.path[1:])), 1)}
