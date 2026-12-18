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

done()
