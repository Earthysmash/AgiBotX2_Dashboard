"""Mapping the simulated hall with drifting odometry: the poses stay right and the walls land on the real walls."""
import time

import numpy as np

from harness import check, done
import sim
from onprem.geometry import between, to_world
from onprem.mapper import Mapper

walk = sim.walk()
odom = sim.odometry(walk)
scans = sim.scans(walk, odom)
truth = [between(walk[0], p) for p in walk]                 # the map's frame is the robot at the first sweep

mapper = Mapper()
t0 = time.perf_counter()
for s in scans:
    mapper.add(s)
per = (time.perf_counter() - t0) / len(scans)

odom_rel = [between(odom[0], p) for p in odom]
drift = sim.pose_error(odom_rel[-1], truth[-1])
errs = [sim.pose_error(p[1:], t) for p, t in zip(mapper.path, truth)]
final, worst_d, worst_a = errs[-1], max(e[0] for e in errs), max(e[1] for e in errs)
check("odometry alone drifts badly (so the test means something)", drift[0] > 1.0, f"{drift[0]:.2f} m, {drift[1]:.0f} deg")
check("mapping ends where the robot really is", final[0] < 0.08 and final[1] < 1.0, f"{final[0]:.3f} m, {final[1]:.2f} deg")
check("and stays on track the whole walk", worst_d < 0.10 and worst_a < 1.0, f"worst {worst_d:.3f} m, {worst_a:.2f} deg")
check("almost every sweep fits the map", mapper.matched / max(1, mapper.matched + mapper.weak) > 0.9,
      f"{mapper.matched} fitted, {mapper.weak} weak")

rows, cols = np.nonzero(mapper.grid.occupied())
centres = np.column_stack((mapper.grid.ox + (cols + 0.5) * mapper.grid.res, mapper.grid.oy + (rows + 0.5) * mapper.grid.res))
dist = sim.wall_distance(to_world(walk[0], centres))
check("the map's walls are on the real walls", float((dist < 0.1).mean()) > 0.97, f"{(dist < 0.1).mean():.1%} within 10 cm")
free_m2 = float(mapper.grid.free().sum()) * mapper.grid.res ** 2
check("the map covers the hall", free_m2 > 120, f"{free_m2:.0f} m2 free")
check("fast enough for the live LiDAR", per < 0.1, f"{per * 1000:.0f} ms per sweep")
s = mapper.summary()
check("summary", s["sweeps"] == len(scans) and s["added"] > 50 and abs(s["path_m"] - 49) < 5, f"{s}")

done()
