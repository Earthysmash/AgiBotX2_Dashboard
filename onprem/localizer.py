"""Follow the robot on a saved map.

Start from a pose the operator places by hand, or from a whole-map search (locate). An EKF (ekf.py) then carries the
pose: the leg odometry predicts it at every sweep, the sweep's match against the map corrects it - weighed by how
sure the match is, refused when it disagrees beyond both uncertainties (someone in front, a corridor, a wrong
rotation in a fast turn). A run of refused or poor fits turns the status to "uncertain", then "lost" (it keeps
following the odometry meanwhile). The saved map is never changed.
"""
from __future__ import annotations

import math

import numpy as np

from .ekf import PoseEKF
from .geometry import between
from .matcher import HEADING_PRIOR, Field, changed_mask, global_search, match

GOOD_SCORE, GOOD_INLIERS = 0.35, 0.40
TRACK_LIN, TRACK_ANG = 0.25, math.radians(6)
START_LIN, START_ANG = 0.60, math.radians(20)    # right after placing by hand: allow a rough click
LOST_AFTER = 8                                    # poor or refused fits in a row
RESET_AFTER = 4         # this many good fits in a row the filter refused: the odometry slipped (the robot was pushed,
                        # carried) - start again from the map's answer
CONFIDENT_MARGIN = 0.03                           # locate: the best must beat the next different spot by this much
PATH_MAX = 5000
MAX_CHANGED = 0.5                                 # more of a sweep than this on open floor: not a fit, whatever is left
TRACK_POINTS = 1200                               # points used per sweep while tracking
PLACED_BY_HAND = np.diag([0.3 ** 2, 0.3 ** 2, math.radians(10) ** 2])
FOUND = np.diag([0.1 ** 2, 0.1 ** 2, math.radians(3) ** 2])


class Localizer:
    def __init__(self, grid, name="", sigma=0.1):
        self.grid, self.name = grid, name
        self.field = Field.from_grid(grid, sigma, with_free=True)
        self.ekf = None
        self.pose = None                 # (x, y, yaw) on the map, None until placed
        self.odom = None                 # odometry pose the current pose belongs to
        self.status = "not placed"       # not placed / checking / tracking / uncertain / lost
        self.weak = 0
        self.score = self.inliers = None
        self.changed = None              # share of the last sweep's points on open floor of the map (people, moved things)
        self.moving = None               # ... as a bool mask over that sweep's points
        self.checking = False
        self.path = []
        self.cloud3d = None              # the map's 3D points, when it was saved with them

    def set_pose(self, pose, odom=None, P=None):
        """Put the robot at pose; odom = the odometry pose of that moment (None: the next sweep's)."""
        self.ekf = PoseEKF(pose)
        self.ekf.reset(pose, PLACED_BY_HAND if P is None else P)
        self.pose = self.ekf.pose
        self.odom = odom
        self.status, self.weak, self.checking = "checking", 0, True
        self.path = []

    def add(self, scan):
        """Follow one sweep; returns the pose (None while not placed)."""
        if self.ekf is None:
            return None
        if self.odom is not None:
            self.ekf.predict(between(self.odom, scan.odom))
        pred = self.ekf.pose
        points = np.asarray(scan.points)
        if self.status == "tracking":     # the pose is good: points on open floor are things that came after mapping
            self.moving = changed_mask(self.field, points, pred)              # (people, moved furniture): not fitted
            self.changed = float(self.moving.mean()) if len(points) else 0.0
            m = match(self.field, points[~self.moving], pred, TRACK_LIN, TRACK_ANG, max_points=TRACK_POINTS,
                      prior=HEADING_PRIOR)
            good = self.changed <= MAX_CHANGED
        else:                            # placed by hand, uncertain or lost: every point counts, wider search when unsure
            wide = self.checking or self.status == "lost"
            m = match(self.field, points, pred, START_LIN if wide else TRACK_LIN, START_ANG if wide else TRACK_ANG)
            self.changed, self.moving, good = None, None, True
        self.score, self.inliers = m.score, m.inliers
        used = False
        if good and m.score >= GOOD_SCORE and m.inliers >= GOOD_INLIERS and m.cov is not None:
            used = self.ekf.update(m.pose, m.cov)
            if not used and (self.checking or self.ekf.refused >= RESET_AFTER):
                self.ekf.reset(m.pose, np.asarray(m.cov) * 4)   # a rough hand placement, or the odometry slipped
                used = True
        if used:
            self.weak, self.status, self.checking = 0, "tracking", False
        else:
            self.weak += 1
            if not self.checking:
                self.status = "lost" if self.weak >= LOST_AFTER else "uncertain"
            elif self.weak >= LOST_AFTER:
                self.status, self.checking = "lost", False
        self.pose = self.ekf.pose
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
