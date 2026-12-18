"""Occupancy grid: hits and free space, growing, the likelihood field, saving and loading."""
import math
import tempfile

import cv2
import numpy as np

from harness import check, done
from onprem.grid import FREE_L, OCC_L, OccupancyGrid


def value_at(g, x, y):
    cx, cy = g.cell_of([[x, y]])
    return float(g.l[cy[0], cx[0]])


g = OccupancyGrid(0.05, size_m=10.0)
wall = np.array([[3.0, y] for y in np.arange(-1.0, 1.0, 0.05)])
for _ in range(3):
    g.insert((0.0, 0.0, 0.0), wall, (0.0, 0.0))
check("the wall's cells are occupied", value_at(g, 3.01, 0.01) > OCC_L)
check("the space in front of it is free", value_at(g, 1.5, 0.01) < FREE_L and value_at(g, 2.8, 0.01) < FREE_L)
check("behind the wall stays unknown", value_at(g, 4.0, 0.01) == 0.0)
check("beside the beams stays unknown", value_at(g, 1.5, 3.0) == 0.0)
near_first = np.array([[2.0, 0.0], [3.0, 0.0]])                     # a post in front of the wall, same direction
g2 = OccupancyGrid(0.05, size_m=10.0)
for _ in range(3):
    g2.insert((0.0, 0.0, 0.0), near_first, (0.0, 0.0))
check("free space stops at the nearest point in a direction", value_at(g2, 2.0, 0.0) > OCC_L and value_at(g2, 3.0, 0.0) > OCC_L
      and value_at(g2, 2.5, 0.0) == 0.0)

before = (g.ox, g.oy, g.l.shape)
g.insert((30.0, -12.0, math.pi / 2), wall, (0.0, 0.0))
check("the grid grows for a far sweep", g.l.shape[1] > before[2][1] and g.l.shape[0] > before[2][0])
check("and keeps what it had at the same place", value_at(g, 3.01, 0.01) > OCC_L)
check("the far sweep is placed by its pose", value_at(g, 30.0, -9.0) > 0)
check("a sweep that would make the map huge is refused", not g.insert((5000.0, 0.0, 0.0), wall))

lk = g.likelihood(0.1)
check("likelihood 1.0 on a wall", abs(lk[g.cell_of([[3.01, 0.01]])[1][0], g.cell_of([[3.01, 0.01]])[0][0]] - 1.0) < 1e-6)
cx, cy = g.cell_of([[2.81, 0.01]])
check("and about exp(-2) 0.2 m away", abs(float(lk[cy[0], cx[0]]) - math.exp(-2)) < 0.05, f"{float(lk[cy[0], cx[0]]):.3f}")
check("an empty grid has an all-zero field", not OccupancyGrid(0.05, 5.0).likelihood().any())

with tempfile.TemporaryDirectory() as tmp:
    meta = g.save(tmp, {"name": "test"})
    back = OccupancyGrid.load(tmp)
    img = cv2.imdecode(np.frombuffer(open(f"{tmp}/map.png", "rb").read(), np.uint8), cv2.IMREAD_GRAYSCALE)
check("saving crops to what was seen", back.l.shape[0] < g.l.shape[0] or back.l.shape[1] < g.l.shape[1])
check("a loaded map has the same cells at the same places", value_at(back, 3.01, 0.01) == value_at(g, 3.01, 0.01)
      and value_at(back, 30.0, -9.0) == value_at(g, 30.0, -9.0))
check("map.png matches map.json", img.shape == (meta["height"], meta["width"]) and meta["name"] == "test")
check("picture: walls dark, free light, unknown grey", int(img.min()) < 60 and int(img.max()) > 240 and 205 in img)
png, pmeta = g.png()
check("the live picture says where it sits", pmeta["width"] > 0 and abs(pmeta["origin"][0] - g.ox) < 50)

# the picture: a wall seen once stays faint, a floor crossed by one ray stays unknown (no streaks into the unknown)
one = OccupancyGrid(0.05, size_m=10.0)
one.insert((0.0, 0.0, 0.0), np.array([[3.0, 0.0]]), (0.0, 0.0))
pic = one.image()
r, c = one.l.shape[0] - 1 - one.cell_of([[3.01, 0.01]])[1][0], one.cell_of([[3.01, 0.01]])[0][0]
rf, cf = one.l.shape[0] - 1 - one.cell_of([[1.5, 0.01]])[1][0], one.cell_of([[1.5, 0.01]])[0][0]
check("a wall seen once is not drawn, a floor crossed once stays unknown", int(pic[r, c]) == 205 and int(pic[rf, cf]) == 205,
      f"wall {int(pic[r, c])}, floor {int(pic[rf, cf])}")
speck = OccupancyGrid(0.05, size_m=10.0)
for _ in range(4):                                       # a lone cell seen many times next to a real wall seen as often
    speck.insert((0.0, 0.0, 0.0), np.vstack(([[2.0, 3.0]], [[4.0, y] for y in np.arange(-1, 1, 0.05)])), (0.0, 0.0))
pic = speck.image()
cell = lambda x, y: (speck.l.shape[0] - 1 - speck.cell_of([[x, y]])[1][0], speck.cell_of([[x, y]])[0][0])
check("a lone cell is a speck, not a wall; the wall line is drawn", int(pic[cell(2.01, 3.01)]) == 205 and int(pic[cell(4.01, 0.01)]) < 60,
      f"speck {int(pic[cell(2.01, 3.01)])}, wall {int(pic[cell(4.01, 0.01)])}")

done()
