"""An extended Kalman filter for the robot's planar pose (x, y, yaw) on a map.

predict: the leg odometry moves the estimate - how far the robot walked and turned since the last sweep - and the
         uncertainty grows with that motion.
update:  each sweep's match against the map corrects it, weighed against how sure the match is (Match.cov). A match
         that disagrees with the prediction far beyond both uncertainties - someone standing in front of the LiDAR, a
         corridor with nothing to hold on to, a wrong rotation picked in a fast turn - is refused (Mahalanobis gate)
         instead of pulling the pose away. FAST-LIO2 on the robot is a filter of the same family (an iterated EKF fed
         by the IMU and the full 3D LiDAR).
"""
from __future__ import annotations

import math

import numpy as np

from .geometry import compose, wrap

# odometry noise (1 sigma): per metre walked, per radian turned, and a floor per step. Wide enough for the simulated
# odometry (steps 4 % long, 1.2 deg/m heading creep, turns 3 % big); the real legs (IMU heading) are better than that
TRANS_PER_M, TRANS_PER_RAD, TRANS_FLOOR = 0.06, 0.02, 0.003
ROT_PER_RAD, ROT_PER_M, ROT_FLOOR = 0.05, math.radians(1.5), math.radians(0.15)
GATE = 16.27                    # chi-square, 3 degrees of freedom, 99.9 %: beyond this a match is refused


class PoseEKF:
    def __init__(self, pose, sigma_xy=0.05, sigma_th=math.radians(2.0)):
        self.x = np.array([float(pose[0]), float(pose[1]), wrap(float(pose[2]))])
        self.P = np.diag([sigma_xy ** 2, sigma_xy ** 2, sigma_th ** 2])
        self.refused = 0                            # matches refused in a row
        self.last_d2 = None

    @property
    def pose(self):
        return (float(self.x[0]), float(self.x[1]), float(self.x[2]))

    @property
    def sigma(self):
        """(position, heading) 1-sigma: how unsure the estimate is now."""
        return math.sqrt(max(self.P[0, 0], self.P[1, 1])), math.sqrt(self.P[2, 2])

    def predict(self, delta):
        """delta = (dx, dy, dyaw) moved in the robot's own frame since the last step (from the leg odometry)."""
        dx, dy, dth = (float(v) for v in delta)
        c, s = math.cos(self.x[2]), math.sin(self.x[2])
        F = np.array([[1.0, 0.0, -s * dx - c * dy], [0.0, 1.0, c * dx - s * dy], [0.0, 0.0, 1.0]])
        G = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])     # robot-frame noise -> map frame
        d = math.hypot(dx, dy)
        st = TRANS_PER_M * d + TRANS_PER_RAD * abs(dth) + TRANS_FLOOR
        sr = ROT_PER_RAD * abs(dth) + ROT_PER_M * d + ROT_FLOOR
        self.x = np.array(compose(self.pose, (dx, dy, dth)))
        self.P = F @ self.P @ F.T + G @ np.diag([st * st, st * st, sr * sr]) @ G.T

    def update(self, z, R, take=False):
        """Correct with a measured pose z = (x, y, yaw) of covariance R (3x3). -> True if used, False if refused.
        take=True: once past the gate, take the measurement as it is (x = z, P = R) instead of blending - for mapping,
        where the map is built from these poses: blending in biased odometry would get painted into the map and come
        back in the next match (simulated hall: 17 cm off instead of 4)."""
        y = np.array([z[0] - self.x[0], z[1] - self.x[1], wrap(z[2] - self.x[2])])
        S = self.P + np.asarray(R, dtype=float)
        try:
            Si = np.linalg.inv(S)
        except np.linalg.LinAlgError:
            return False
        self.last_d2 = float(y @ Si @ y)
        if not math.isfinite(self.last_d2) or self.last_d2 > GATE:
            self.refused += 1
            return False
        if take:
            self.x = np.array([float(z[0]), float(z[1]), wrap(float(z[2]))])
            self.P = np.array(R, dtype=float)
            self.refused = 0
            return True
        K = self.P @ Si
        self.x = self.x + K @ y
        self.x[2] = wrap(self.x[2])
        A = np.eye(3) - K
        self.P = A @ self.P @ A.T + K @ np.asarray(R, dtype=float) @ K.T     # Joseph form: stays symmetric
        self.refused = 0
        return True

    def reset(self, pose, P):
        """Start again from a pose (a hand placement, a whole-map search, or after the odometry slipped)."""
        self.x = np.array([float(pose[0]), float(pose[1]), wrap(float(pose[2]))])
        self.P = np.array(P, dtype=float)
        self.refused = 0
