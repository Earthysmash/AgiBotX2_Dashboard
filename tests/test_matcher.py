"""Scan matching on the simulated hall: local refinement and the whole-map search."""
import math
import time

import numpy as np

from harness import check, done
import sim
from onprem.grid import OccupancyGrid
from onprem.matcher import Field, global_search, match

rng = np.random.default_rng(3)
walk = sim.walk()
grid = OccupancyGrid(0.05)
for p in walk[::3]:
    grid.insert(p, sim.raycast(p, rng=rng), (0.0, 0.0))
field = Field.from_grid(grid, with_free=True)

good, scores, slow = 0, [], 0.0
for _ in range(40):
    tp = walk[int(rng.integers(len(walk)))]
    guess = (tp[0] + rng.uniform(-0.25, 0.25), tp[1] + rng.uniform(-0.25, 0.25), tp[2] + math.radians(rng.uniform(-7, 7)))
    t0 = time.perf_counter()
    m = match(field, sim.raycast(tp, rng=rng), guess, lin=0.3, ang=math.radians(8))
    slow = max(slow, time.perf_counter() - t0)
    d, a = sim.pose_error(m.pose, tp)
    good += d < 0.03 and a < 0.5
    scores.append(m.score)
check("local match recovers 25 cm / 7 deg errors to within 3 cm / 0.5 deg", good >= 37, f"{good}/40")
check("the true pose scores high", float(np.median(scores)) > 0.6, f"median {np.median(scores):.2f}")
check("a local match is fast enough for 10 sweeps/s", slow < 0.1, f"slowest {slow * 1000:.0f} ms")
junk = rng.uniform(-8, 8, size=(300, 2))
check("points that belong nowhere score low", match(field, junk, walk[0]).score < 0.25)
check("too few points: the guess comes back unchanged", match(field, junk[:5], walk[0]).pose == tuple(walk[0]))

for idx in (40, 150, 260):
    tp = walk[idx]
    t0 = time.perf_counter()
    cands = global_search(field, sim.raycast(tp, rng=rng))
    secs = time.perf_counter() - t0
    d, a = sim.pose_error(cands[0].pose, tp) if cands else (99, 99)
    check(f"the whole-map search finds pose #{idx}", d < 0.25 and a < 5, f"{d:.2f} m, {a:.1f} deg, {secs:.1f} s")
try:
    global_search(Field.from_grid(grid), sim.raycast(walk[0]))
    refused = False
except ValueError:
    refused = True
check("the whole-map search needs the free-space mask", refused)

# sub-cell accuracy: the true pose sits between the 5 cm / 0.5 deg grid steps. (A wall exactly on a cell border fills
# the cells on both sides: a 5 cm flat ridge where any place within +-2.5 cm fits as well - the map's own limit. Here
# the grid is offset half a cell so the walls run through cell centres and the matching itself is measured.)
centred = OccupancyGrid(0.05, size_m=40.0, origin=(-20.025, -20.025))
for p in walk[::3]:
    centred.insert(p, sim.raycast(p, noise=0.0), (0.0, 0.0))
cfield = Field.from_grid(centred)
tp = (walk[120][0] + 0.023, walk[120][1] - 0.012, walk[120][2] + math.radians(0.3))
m = match(cfield, sim.raycast(tp, noise=0.0), (tp[0] + 0.1, tp[1] - 0.08, tp[2] - math.radians(3)))
d, a = sim.pose_error(m.pose, tp)
check("sub-cell accuracy (between the 5 cm / 0.5 deg grid steps)", d < 0.01 and a < 0.2, f"{d * 100:.1f} cm, {a:.2f} deg")

# people in front of the robot: points on open floor are found and can be left out
from onprem.matcher import Prior, split_changes  # noqa: E402
tp = walk[60]
crowd = np.array([[1.2 + 0.05 * i, -0.3 + 0.05 * j] for i in range(6) for j in range(12)])       # robot frame
scan = np.vstack((sim.raycast(tp, rng=rng), crowd))
kept, dropped = split_changes(field, scan, tp)
check("people on open floor are picked out, walls kept", dropped >= len(crowd) - 3 and len(kept) >= len(scan) - len(crowd) - 3,
      f"{dropped} dropped of {len(crowd)} crowd points")
plain = match(field, scan, (tp[0] + 0.12, tp[1] - 0.1, tp[2]))
clean = match(field, kept, (tp[0] + 0.12, tp[1] - 0.1, tp[2]))
check("leaving them out restores the fit", clean.score > plain.score + 0.05 and sim.pose_error(clean.pose, tp)[0] < 0.03,
      f"fit {plain.score:.2f} -> {clean.score:.2f}")

# a corridor: nothing tells where along it - the prior keeps the odometry's guess, without it the answer is arbitrary
cg = OccupancyGrid(0.05, size_m=30.0, origin=(-15.025, -15.025))      # walls through cell centres
corridor = np.array([[a[0], a[1], b[0], b[1]] for a, b in (((-12, -1), (12, -1)), ((-12, 1), (12, 1)))], float)
for x0 in np.arange(-6, 6.1, 0.5):
    cg.insert((x0, 0.0, 0.0), sim.raycast((x0, 0.0, 0.0), corridor, fov=math.radians(120), max_range=8, noise=0.0), (0.0, 0.0))
cf = Field.from_grid(cg)
pts = sim.raycast((0.0, 0.0, 0.0), corridor, fov=math.radians(120), max_range=8, noise=0.0)
held = match(cf, pts, (0.15, 0.04, 0.0), prior=Prior())
check("in a corridor the prior keeps the odometry's place along it", abs(held.pose[0] - 0.15) < 0.02 and abs(held.pose[1]) < 0.02,
      f"x {held.pose[0]:.3f}, y {held.pose[1]:.3f}")

done()
