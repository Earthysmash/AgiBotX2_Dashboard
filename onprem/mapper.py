"""Build a map while the operator drives the robot around (or later, from a recording).

Each sweep's pose is predicted from the leg odometry (how far the robot moved since the last sweep), corrected by
matching the sweep against the map built so far, and the sweep is then added to the map. The map's frame is the
robot's pose at the first sweep. There is no loop closure yet: long loops can bend a little.
"""
from __future__ import annotations

import math

from .geometry import between, compose
from .grid import OccupancyGrid
from .matcher import Field, match, split_changes

MIN_SCORE, MIN_INLIERS = 0.30, 0.35     # a weaker fit keeps the odometry's prediction for that sweep
LIN_WINDOW, ANG_WINDOW = 0.35, math.radians(10)
INSERT_MOVE, INSERT_TURN, INSERT_EVERY_S = 0.10, math.radians(3), 5.0   # standing still: a sweep every 5 s
# (every 2 s thickened the walls with each small wobble of the pose)
FIRST_SWEEPS = 1    # the first sweep starts the map; every later one is matched first (adding a few unmatched ones
                    # tilted the whole map by the odometry's error - 15 cm off in the simulated hall)


class Mapper:
    def __init__(self, res=0.05, sigma=0.1):
        self.grid = OccupancyGrid(res)
        self.sigma = sigma
        self.pose = None                # the robot (torso) on the map: (x, y, yaw)
        self.odom = None                # odometry pose of the last sweep
        self.path = []                  # [(t, x, y, yaw)] one per sweep
        self.field, self.field_version = None, -1
        self.last_insert = None         # (t, pose)
        self.sweeps = self.inserted = self.matched = self.weak = 0
        self.score = self.inliers = self.changed = None

    def add(self, scan):
        """Place one Scan on the map and add it; returns its pose on the map."""
        self.sweeps += 1
        pose = (0.0, 0.0, 0.0) if self.pose is None else compose(self.pose, between(self.odom, scan.odom))
        if self.inserted >= FIRST_SWEEPS and len(scan.points) >= 30:
            if self.field is None or self.field_version != self.grid.version:
                self.field, self.field_version = Field.from_grid(self.grid, self.sigma, with_free=True), self.grid.version
            pts, n = split_changes(self.field, scan.points, pose)   # people walking through: not matched
            self.changed = n / max(1, len(scan.points))
            # no odometry Prior here: with biased odometry it held back the corrections (8.5 cm instead of 3.6 cm off
            # in the simulated hall)
            m = match(self.field, pts, pose, LIN_WINDOW, ANG_WINDOW)
            self.score, self.inliers = m.score, m.inliers
            if m.score >= MIN_SCORE and m.inliers >= MIN_INLIERS:
                pose = m.pose
                self.matched += 1
            else:
                self.weak += 1
        self.pose, self.odom = pose, scan.odom
        self.path.append((scan.t, *pose))
        if self._due(scan.t, pose) and self.grid.insert(pose, scan.points, scan.sensor):
            self.inserted += 1
            self.last_insert = (scan.t, pose)
        return pose

    def _due(self, t, pose):
        if self.inserted < FIRST_SWEEPS or self.last_insert is None:
            return True
        t0, p0 = self.last_insert
        d = between(p0, pose)
        return math.hypot(d[0], d[1]) >= INSERT_MOVE or abs(d[2]) >= INSERT_TURN or t - t0 >= INSERT_EVERY_S

    def summary(self):
        tried = self.matched + self.weak
        return {"sweeps": self.sweeps, "added": self.inserted, "matched": self.matched, "weak": self.weak,
                "matched_share": round(self.matched / tried, 3) if tried else None,
                "path_m": round(sum(math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(self.path, self.path[1:])), 1)}
