"""Offline tests: LiDAR scan vs map matching (scanmatch.py) and the chest-LiDAR projection (bridge.level_scan).
A synthetic room is drawn like the robot's map PNG; scans are ray-cast from a known pose with the X2's 120° field
of view. Run: .venv\\Scripts\\python.exe tests\\test_scanmatch.py"""
import io
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image, ImageDraw  # noqa: E402

from x2console import bridge, scanmatch  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


RES, OX, OY, W, H = 20.0, 40.0, 180.0, 220, 220          # 20 px/m, 11 x 11 m image
META = {"res": RES, "ox": OX, "oy": OY, "w": W, "h": H}
FREE, WALL = (224, 229, 241), (157, 166, 189)            # the robot's map colours (unknown stays white)


def px(x, y):
    return OX + x * RES, OY - y * RES


img = Image.new("RGB", (W, H), (255, 255, 255))
d = ImageDraw.Draw(img)
room = [px(0, 0), px(7, 0), px(7, 3), px(5, 3), px(5, 5), px(0, 5)]      # L-shaped room: no symmetry
d.polygon(room, fill=FREE)
d.line(room + [room[0]], fill=WALL, width=3)
d.rectangle([*px(1.8, 2.2), *px(2.3, 1.7)], fill=WALL)                   # a pillar
d.rectangle([*px(4.0, 4.6), *px(4.8, 4.2)], fill=WALL)                   # a cabinet by the wall
buf = io.BytesIO()
img.save(buf, "PNG")
PNG = buf.getvalue()
lum = img.convert("L").load()


def raycast(x, y, yaw, fov=120, step_deg=1.0, rmax=8.0):
    pts = []
    for k in range(int(fov / step_deg) + 1):
        a = math.radians(-fov / 2 + k * step_deg)
        r = 0.3
        while r < rmax:
            u, v = px(x + r * math.cos(yaw + a), y + r * math.sin(yaw + a))
            if 0 <= u < W and 0 <= v < H and lum[int(u), int(v)] <= 205:
                pts.append((r * math.cos(a), r * math.sin(a)))
                break
            r += 0.02
    return pts


t0 = time.time()
field = scanmatch.MapField(PNG, META)
check("distance field built", field.w == W and field.dist[int(px(0, 0)[1]) * W + int(px(0, 0)[0])] == 0,
      f"{time.time() - t0:.2f} s")

TRUE = (3.2, 1.4, math.radians(35))
scan = raycast(*TRUE)
sc, on = field.score(scan, *TRUE)
check("scan at the true pose lies on the walls", on >= 0.9, f"{len(scan)} points, {on:.0%} on walls")
_, on_off = field.score(scan, TRUE[0] + 0.5, TRUE[1] - 0.4, TRUE[2] + math.radians(20))
check("a wrong pose scores clearly lower", on_off < 0.5, f"{on_off:.0%}")

t0 = time.time()
x, y, yaw, s = field.refine(scan, TRUE[0] + 0.35, TRUE[1] - 0.25, TRUE[2] + math.radians(12))
err = math.hypot(x - TRUE[0], y - TRUE[1])
derr = abs(math.degrees(scanmatch._wrap(yaw - TRUE[2])))
check("Snap recovers the pose from a rough guess", err < 0.08 and derr < 3, f"{err:.2f} m, {derr:.1f} deg, {time.time() - t0:.1f} s")

t0 = time.time()
r = field.search(scan)
err = math.hypot(r[0] - TRUE[0], r[1] - TRUE[1])
derr = abs(math.degrees(scanmatch._wrap(r[2] - TRUE[2])))
check("Auto-align finds the pose on the whole map", err < 0.15 and derr < 5, f"{err:.2f} m, {derr:.1f} deg, {time.time() - t0:.1f} s")

# chest LiDAR -> level body frame: the LiDAR is rolled -90 deg (lidar z = body left, lidar y = body down)
tx, ty, tz = bridge.TORSO_LIDAR[0]
wall_x = 2.0 - tx                                          # a wall 2 m ahead of the torso
lidar = [(wall_x, -(h - tz), w) for h in [i * 0.1 - 0.6 for i in range(0, 25)] for w in [j * 0.1 for j in range(-10, 11)]]
lidar += [(x * 0.25, -(-0.6 - tz), w * 0.25) for x in range(2, 14) for w in range(-6, 7)]   # floor 0.6 m below the torso
flat = bridge.level_scan(lidar)
xs = sorted({round(p[0], 1) for p in flat})
check("LiDAR mounting + height band keep the wall, drop the floor", flat and xs == [2.0], f"{len(flat)} points at x={xs}")
check("empty LiDAR frames give no scan", bridge.level_scan([]) == [])

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
