"""People walking through - and stopping to stand - while the robot maps: their trails stay off the live map, the whole-run vote removes what is
left, the walls stay - and the 3D point map has the walls at every height but not the people."""
import numpy as np

from harness import check, done
import sim
from onprem.clean import cloud3d, vote
from onprem.geometry import to_world
from onprem.grid import OccupancyGrid
from onprem.mapper import Mapper

walk = sim.walk()
odom = sim.odometry(walk)
scans = sim.scans(walk, odom, with_cloud=True, people=sim.walkers)


def cells_away_from_walls(grid, mask, origin):
    rows, cols = np.nonzero(mask)
    centres = np.column_stack((grid.ox + (cols + 0.5) * grid.res, grid.oy + (rows + 0.5) * grid.res))
    d = sim.wall_distance(to_world(origin, centres)) if len(centres) else np.zeros(0)
    return int((d > 0.3).sum()), int(len(d)), d


DRAWN = 1.0                                       # what the map picture shows as a wall
mapper = Mapper()
for s in scans:
    mapper.add(s)
grid, hits, empty, moved = vote(scans, mapper.poses())
live_away, live_all, _ = cells_away_from_walls(mapper.grid, mapper.grid.l > DRAWN, walk[0])
voted_away, voted_all, d = cells_away_from_walls(grid, grid.l > DRAWN, walk[0])
moved_away, moved_all, _ = cells_away_from_walls(grid, moved, walk[0])
check("three people walking and standing: no trail on the cleaned map", voted_away <= max(3, 0.005 * voted_all),
      f"{voted_away} of {voted_all} wall cells off the walls (live map: {live_away})")
check("and the walls stay", float((d < 0.1).mean()) > 0.97 and voted_all > 0.7 * live_all,
      f"{(d < 0.1).mean():.1%} on walls, {voted_all} vs {live_all} cells")
check("the cells people moved through are found", moved_away > 20 and moved_away > 0.6 * moved_all, f"{moved_away} of {moved_all}")

# what happened on the real robot: someone stands in front of the robot while it stands still, then leaves
P0 = walk[0]
person = (P0[0] + 2.0, P0[1], 0.25)
front = (person[0] - person[2], person[1])          # the side of them the LiDAR sees
def standing(n, who):
    return [sim.Scan(500.0 + i * 0.3, P0, *(lambda pts: (pts, (0.0, 0.0)))(sim.raycast(P0, noise=0.0, people=who(i))), None, 0.92, 0)
            for i in range(n)]
def cell_l(g, x, y, reach=0.08):
    """The strongest cell within reach of (x, y) - in the map's frame, which is the robot's first pose."""
    xs, ys = np.meshgrid(np.arange(-reach, reach + 1e-9, 0.025), np.arange(-reach, reach + 1e-9, 0.025))
    cx, cy = g.cell_of(np.column_stack((x - P0[0] + xs.ravel(), y - P0[1] + ys.ravel())))
    return float(g.l[cy, cx].max())
arrives = standing(80, lambda i: [person] if i >= 25 else [])      # the floor is seen empty first, then someone stops
live, naive = Mapper(), OccupancyGrid(0.05)
for s in arrives:
    live.add(s)
    naive.insert((0.0, 0.0, 0.0), s.points, s.sensor)
check("someone stopping on floor seen empty is not painted on the live map",
      cell_l(live.grid, *front) < DRAWN and cell_l(naive, *front) > DRAWN,
      f"live {cell_l(live.grid, *front):.2f}, without telling people apart {cell_l(naive, *front):.2f}")
leaves = standing(80, lambda i: [person] if i < 30 else [])        # someone there from the start, then they leave
g2, h2, e2, m2 = vote(leaves, [(0.0, 0.0, 0.0)] * len(leaves))
check("someone who stood there from the start and then left is voted off",
      cell_l(g2, *front) < DRAWN and m2.any(), f"{cell_l(g2, *front):.2f}")
check("the wall behind them stays", cell_l(g2, 9.0, P0[1]) > DRAWN, f"{cell_l(g2, 9.0, P0[1]):.2f}")

# the live 3D map keeps them out too (the same rule as the live 2D map)
from onprem.clean import VoxelCounter  # noqa: E402
arrive3d = sim.scans([P0] * 80, [P0] * 80, with_cloud=True, people=lambda i: [person] if i >= 25 else [])
m3, vc = Mapper(), VoxelCounter()
for s in arrive3d:
    p = m3.add(s)
    vc.add(s, p, m3.field)
p3 = vc.points()
near = np.hypot(p3[:, 0] - (front[0] - P0[0]), p3[:, 1] - (front[1] - P0[1])) < 0.3
check("someone stopping in front is not in the live 3D map either", len(p3) > 1000 and int(near.sum()) == 0,
      f"{int(near.sum())} points at them, {len(p3)} in all")

pts = cloud3d(scans, mapper.poses(), grid, moved)
z = pts[:, 2]
check("the 3D map has the walls at every height", len(pts) > 5000 and z.min() < 0.2 and z.max() > 2.2,
      f"{len(pts)} points, z {z.min():.2f}-{z.max():.2f} m")
xy_world = to_world(walk[0], pts[:, :2].astype(float))
away = (sim.wall_distance(xy_world) > 0.3) & (z < 2.0)
check("and not the people", int(away.sum()) <= 0.01 * len(pts), f"{int(away.sum())} of {len(pts)} points off the walls")
check("no floor points in the 3D map", z.min() >= 0.08)

done()
