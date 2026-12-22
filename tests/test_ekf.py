"""The pose filter: prediction from odometry, correction by matches, refusing a match that cannot be right."""
import math

import numpy as np

from harness import check, done
from onprem.ekf import PoseEKF
from onprem.geometry import compose

f = PoseEKF((1.0, 2.0, 0.3), sigma_xy=0.01, sigma_th=math.radians(0.5))
p0 = f.P.copy()
f.predict((0.5, 0.0, math.radians(10)))
check("predict moves the pose by the odometry step", np.allclose(f.pose, compose((1.0, 2.0, 0.3), (0.5, 0.0, math.radians(10)))))
check("and grows the uncertainty", np.trace(f.P) > np.trace(p0))

R = np.diag([0.02 ** 2, 0.02 ** 2, math.radians(0.5) ** 2])
before = f.pose
z = (before[0] + 0.03, before[1] - 0.02, before[2] + math.radians(0.5))
used = f.update(z, R)
check("a match that agrees is used: the pose moves toward it, the uncertainty shrinks",
      used and 0 < f.pose[0] - before[0] < 0.03 and np.trace(f.P) < np.trace(p0) + 0.01, f"{f.pose}")

held = f.pose
used = f.update((held[0] + 2.0, held[1], held[2]), R)
check("a match two metres off is refused and changes nothing", not used and f.pose == held and f.refused == 1,
      f"d2 {f.last_d2:.0f}")
used = f.update((held[0], held[1], held[2] + math.radians(30)), R)
check("a wrong rotation (30 deg) is refused too", not used and f.refused == 2)

f.update((held[0] + 0.01, held[1], held[2]), R, take=True)
check("take=True: past the gate the match is taken as it is (mapping)", np.allclose(f.pose, (held[0] + 0.01, held[1], held[2]))
      and np.allclose(f.P, R) and f.refused == 0)

g = PoseEKF((0.0, 0.0, 0.0))
rng = np.random.default_rng(1)
ok = True
for _ in range(300):
    g.predict((rng.uniform(0, 0.2), rng.normal(0, 0.01), rng.normal(0, 0.05)))
    g.update(tuple(np.array(g.pose) + rng.normal(0, [0.01, 0.01, 0.005])), R)
    ok &= np.allclose(g.P, g.P.T) and np.all(np.linalg.eigvalsh(g.P) > 0)
check("the uncertainty stays a proper covariance over 300 steps", ok)
check("sigma reports position and heading", len(g.sigma) == 2 and 0 < g.sigma[0] < 0.1)

g.reset((5.0, 5.0, 1.0), np.diag([0.09, 0.09, 0.03]))
check("reset starts again from a pose", g.pose == (5.0, 5.0, 1.0) and g.refused == 0)

done()
