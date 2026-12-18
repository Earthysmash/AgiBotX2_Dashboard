"""Following the robot on a saved map: a rough hand placement, drifting odometry, the whole-map search, getting lost."""
import math

import numpy as np

from harness import check, done
import sim
from onprem.grid import OccupancyGrid
from onprem.localizer import LOST_AFTER, Localizer

rng = np.random.default_rng(4)
walk = sim.walk()
grid = OccupancyGrid(0.05)
for p in walk[::3]:
    grid.insert(p, sim.raycast(p, rng=rng), (0.0, 0.0))

odom = sim.odometry(walk, seed=5, start=(-20.0, 7.0, -2.0))
scans = sim.scans(walk, odom, seed=6)
loc = Localizer(grid, "hall")
check("not placed yet: no pose", loc.add(scans[0]) is None and loc.status == "not placed")
loc.set_pose((walk[0][0] + 0.3, walk[0][1] - 0.25, walk[0][2] + math.radians(7)))
errs, states = [], []
for tp, s in zip(walk, scans):
    errs.append(sim.pose_error(loc.add(s), tp))
    states.append(loc.status)
check("a rough hand placement is corrected at once", errs[2][0] < 0.08 and errs[2][1] < 1.5, f"{errs[2]}")
worst = max(e[0] for e in errs[3:]), max(e[1] for e in errs[3:])
check("it follows the whole walk", worst[0] < 0.15 and worst[1] < 2.0, f"worst {worst[0]:.3f} m, {worst[1]:.2f} deg")
check("and says it is tracking", states.count("tracking") / len(states) > 0.95, f"{states.count('tracking')}/{len(states)}")

found = loc.locate(scans[150])
d, a = sim.pose_error(found["pose"], walk[150]) if found.get("found") else (99, 99)
check("the whole-map search finds the robot and is sure", found.get("confident") and d < 0.25 and a < 5,
      f"{d:.2f} m, {a:.1f} deg, score {found.get('score')}, next {found.get('runner_up')}")

box_room = np.array([[a[0], a[1], b[0], b[1]] for a, b in sim.box(-1.5, -1.5, 1.5, 1.5)], float)
elsewhere = [sim.Scan(2000.0 + i, (0.0, 0.0, 0.0), sim.raycast((0.3, 0.2, 0.1), box_room, rng=rng), (0.0, 0.0))
             for i in range(LOST_AFTER + 2)]
other = Localizer(grid, "hall")
other.set_pose(walk[0])
seen = [other.status for s in elsewhere if other.add(s) or True]
check("sweeps from somewhere else end as lost", seen[-1] == "lost" and "tracking" not in seen, f"{seen}")
check("lost keeps following the odometry", other.pose is not None)

# people come and stand in front of the robot after mapping: it keeps tracking and says how much of the view changed
crowded = Localizer(grid, "hall")
crowded.set_pose(walk[0])
odom2 = sim.odometry(walk, seed=9)
worst, changed = 0.0, []
for i, (tp, op) in enumerate(zip(walk, odom2)):
    pts = sim.raycast(tp, rng=rng)
    if i > 5:                                                         # a group 1.2-1.6 m ahead, from the 6th sweep on
        pts = np.vstack((pts, [[1.2 + 0.08 * a, -0.4 + 0.08 * b] for a in range(5) for b in range(10)]))
    pose = crowded.add(sim.Scan(3000.0 + i, op, pts.astype(np.float32), (0.0, 0.0)))
    if i > 8:
        worst = max(worst, sim.pose_error(pose, tp)[0])
        changed.append(crowded.changed or 0.0)
check("people in front: still tracking, and the share not on the map is reported",
      worst < 0.05 and crowded.status == "tracking" and 0.03 < float(np.median(changed)) < 0.5,
      f"worst {worst * 100:.1f} cm, changed median {np.median(changed):.0%}")

done()
