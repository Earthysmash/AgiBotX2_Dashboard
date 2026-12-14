"""Match a LiDAR scan to a saved robot map, on this PC (pure Python, read-only).

The scan is a list of 2D points (metres) in the robot's level body frame: x forward, y left, from the chest LiDAR
after its mounting transform and a height filter (see bridge.level_scan). A pose (x, y, yaw) puts those points on
the map; its score is how close they land to walls. `refine` searches near a guess (the operator's rough pose or the
robot's own estimate); `search` scans the whole free area at every heading and refines the best candidates.
"""
import io
import math

from PIL import Image

WALL_LUM = 205         # robot map PNG: walls (157,166,189) are darker than free space (224,229,241); unknown is white
FREE_MAX_LUM = 250
CAP_PX = 10            # distances beyond 10 px (0.5 m at 20 px/m) all count as "far"
ON_WALL_PX = 3         # a point within 3 px (0.15 m) of a wall counts as matching


class MapField:
    """Distance from every map pixel to the nearest wall pixel (3-4 chamfer, capped), plus the free pixels."""

    def __init__(self, png, meta):
        lum = Image.open(io.BytesIO(png)).convert("L")
        self.w, self.h = lum.size
        self.res, self.ox, self.oy = float(meta["res"]), float(meta["ox"]), float(meta["oy"])
        data = lum.tobytes()
        cap = CAP_PX * 3
        d = [0 if v <= WALL_LUM else cap for v in data]
        w, h = self.w, self.h
        for y in range(h):                                  # forward pass
            row = y * w
            for x in range(w):
                i = row + x
                v = d[i]
                if v == 0:
                    continue
                if x > 0 and d[i - 1] + 3 < v:
                    v = d[i - 1] + 3
                if y > 0:
                    j = i - w
                    if d[j] + 3 < v:
                        v = d[j] + 3
                    if x > 0 and d[j - 1] + 4 < v:
                        v = d[j - 1] + 4
                    if x < w - 1 and d[j + 1] + 4 < v:
                        v = d[j + 1] + 4
                d[i] = v
        for y in range(h - 1, -1, -1):                      # backward pass
            row = y * w
            for x in range(w - 1, -1, -1):
                i = row + x
                v = d[i]
                if v == 0:
                    continue
                if x < w - 1 and d[i + 1] + 3 < v:
                    v = d[i + 1] + 3
                if y < h - 1:
                    j = i + w
                    if d[j] + 3 < v:
                        v = d[j] + 3
                    if x < w - 1 and d[j + 1] + 4 < v:
                        v = d[j + 1] + 4
                    if x > 0 and d[j - 1] + 4 < v:
                        v = d[j - 1] + 4
                d[i] = v
        self.dist = [v / 3.0 for v in d]                    # pixels, capped at CAP_PX
        self.free = [WALL_LUM < v <= FREE_MAX_LUM for v in data]

    def _offsets(self, pts, yaw):
        c, s, r = math.cos(yaw), math.sin(yaw), self.res
        return [(r * (c * x - s * y), -r * (s * x + c * y)) for x, y in pts]

    def _score_offsets(self, offs, u0, v0):
        """Mean closeness (1 = on a wall, 0 = 0.5 m or more away) and the on-wall count."""
        w, h, dist, total, on = self.w, self.h, self.dist, 0.0, 0
        for du, dv in offs:
            u, v = int(u0 + du + 0.5), int(v0 + dv + 0.5)
            dd = dist[v * w + u] if 0 <= u < w and 0 <= v < h else CAP_PX
            total += 1.0 - dd / CAP_PX
            if dd <= ON_WALL_PX:
                on += 1
        return total / len(offs), on

    def score(self, pts, x, y, yaw):
        """-> (closeness 0..1, fraction of points on walls 0..1) for the scan at this pose."""
        if not pts:
            return 0.0, 0.0
        sc, on = self._score_offsets(self._offsets(pts, yaw), self.ox + x * self.res, self.oy - y * self.res)
        return sc, on / len(pts)

    def refine(self, pts, x, y, yaw, span_m=0.6, span_deg=20.0):
        """Best pose near the guess: coarse grid, then a fine one around the best."""
        if not pts:
            return x, y, yaw, 0.0
        coarse = _thin(pts, 250)
        best = (-1.0, x, y, yaw)
        for steps in ((span_m, 0.1, span_deg, 2.0), (0.12, 0.025, 2.4, 0.4)):
            sm, st, sd, sdeg = steps
            bx, by, byaw = best[1:] if best[0] >= 0 else (x, y, yaw)
            pts_now = coarse if st >= 0.1 else _thin(pts, 600)
            n = int(round(sm / st))
            k = int(round(sd / sdeg))
            for a in range(-k, k + 1):
                yw = byaw + math.radians(a * sdeg)
                offs = self._offsets(pts_now, yw)
                for i in range(-n, n + 1):
                    for j in range(-n, n + 1):
                        px, py = bx + i * st, by + j * st
                        sc, _ = self._score_offsets(offs, self.ox + px * self.res, self.oy - py * self.res)
                        if sc > best[0]:
                            best = (sc, px, py, yw)
        return best[1], best[2], _wrap(best[3]), best[0]

    def search(self, pts, step_m=0.3, step_deg=6.0, keep=4):
        """Whole-map search over free space at every heading; returns the best refined pose (x, y, yaw, closeness)."""
        if not pts:
            return None
        sample = _thin(pts, 120)
        stride = max(1, int(round(step_m * self.res)))
        cells = [(u, v) for v in range(0, self.h, stride) for u in range(0, self.w, stride) if self.free[v * self.w + u]]
        if not cells:
            return None
        cands = []
        for a in range(int(round(360 / step_deg))):
            yw = math.radians(a * step_deg)
            offs = self._offsets(sample, yw)
            for u, v in cells:
                sc, _ = self._score_offsets(offs, u, v)
                cands.append((sc, u, v, yw))
        cands.sort(reverse=True)
        picked = []
        for sc, u, v, yw in cands:                          # best few, not all at the same spot
            if all(math.hypot(u - pu, v - pv) > 0.6 * self.res or abs(_wrap(yw - pyw)) > math.radians(30)
                   for _, pu, pv, pyw in picked):
                picked.append((sc, u, v, yw))
            if len(picked) >= keep:
                break
        best = None
        for _, u, v, yw in picked:
            x, y = (u - self.ox) / self.res, (self.oy - v) / self.res
            r = self.refine(pts, x, y, yw, span_m=0.3, span_deg=8.0)
            if best is None or r[3] > best[3]:
                best = r
        return best


def _thin(pts, n):
    if len(pts) <= n:
        return list(pts)
    step = len(pts) / n
    return [pts[int(i * step)] for i in range(n)]


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi
