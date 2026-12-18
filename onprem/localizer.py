"""Follow the robot on a saved map.

Start from a pose the operator places by hand, or from a whole-map search (locate). Then, for every sweep: predict
with the leg odometry, match the sweep against the map near the prediction, and keep the match when it fits well
enough. A run of poor fits turns the status to "uncertain", then "lost" (it keeps following the odometry meanwhile).
The saved map is never changed.
"""
from __future__ import annotations

import math

from .geometry import between, compose
from .matcher import Field, global_search, match

GOOD_SCORE, GOOD_INLIERS = 0.35, 0.40
TRACK_LIN, TRACK_ANG = 0.25, math.radians(6)
START_LIN, START_ANG = 0.60, math.radians(20)    # right after placing by hand: allow a rough click
LOST_AFTER = 8                                    # poor fits in a row
CONFIDENT_MARGIN = 0.03                           # locate: the best must beat the next different spot by this much
PATH_MAX = 5000


class Localizer:
    def __init__(self, grid, name="", sigma=0.1):
        self.grid, self.name = grid, name
        self.field = Field.from_grid(grid, sigma, with_free=True)
        self.pose = None                 # (x, y, yaw) on the map, None until placed
        self.odom = None                 # odometry pose the current pose belongs to
        self.status = "not placed"       # not placed / checking / tracking / uncertain / lost
        self.weak = 0
        self.score = self.inliers = None
        self.checking = False
        self.path = []

    def set_pose(self, pose, odom=None):
        """Put the robot at pose; odom = the odometry pose of that moment (None: the next sweep's)."""
        self.pose = (float(pose[0]), float(pose[1]), float(pose[2]))
        self.odom = odom
        self.status, self.weak, self.checking = "checking", 0, True
        self.path = []

    def add(self, scan):
        """Follow one sweep; returns the pose (None while not placed)."""
        if self.pose is None:
            return None
        pred = self.pose if self.odom is None else compose(self.pose, between(self.odom, scan.odom))
        lin, ang = (START_LIN, START_ANG) if self.checking else (TRACK_LIN, TRACK_ANG)
        m = match(self.field, scan.points, pred, lin, ang)
        self.score, self.inliers = m.score, m.inliers
        if m.score >= GOOD_SCORE and m.inliers >= GOOD_INLIERS:
            self.pose, self.weak, self.status, self.checking = m.pose, 0, "tracking", False
        else:
            self.pose = pred
            self.weak += 1
            if not self.checking:
                self.status = "lost" if self.weak >= LOST_AFTER else "uncertain"
            elif self.weak >= LOST_AFTER:
                self.status, self.checking = "lost", False
        self.odom = scan.odom
        self.path.append((scan.t, *self.pose))
        if len(self.path) > PATH_MAX:
            del self.path[:len(self.path) - PATH_MAX]
        return self.pose

    def locate(self, scan):
        """Search the whole map for this sweep (reads the map only). -> dict with the best pose, its score, the
        runner-up's score and whether it is confident enough to use."""
        cands = global_search(self.field, scan.points)
        if not cands:
            return {"found": False, "reason": "no free space on the map or too few LiDAR points"}
        best = cands[0]
        second = next((c.score for c in cands[1:]
                       if math.hypot(c.pose[0] - best.pose[0], c.pose[1] - best.pose[1]) > 0.75
                       or abs(c.pose[2] - best.pose[2]) > math.radians(25)), 0.0)
        confident = (best.score >= GOOD_SCORE and best.inliers >= GOOD_INLIERS
                     and best.score - second >= CONFIDENT_MARGIN)
        return {"found": True, "confident": confident, "pose": best.pose, "score": round(best.score, 3),
                "inliers": round(best.inliers, 3), "runner_up": round(second, 3)}
