"""Occupancy grid map: log-odds per 5 cm cell, grown in 10 m steps as the robot explores. Saved as a picture (map.png),
its placement (map.json) and the grid itself (grid.npz), so a saved map can be re-rendered or used to localize."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

from .geometry import to_world

HIT, MISS = 0.85, -0.6          # log-odds added per sweep: a point in the cell / a ray through it (a ray clears a
                                # little faster than a hit fills: people passing and one-off reflections fade)
L_MIN, L_MAX = -4.0, 4.5
OCC_L, FREE_L = 0.6, -0.6       # above OCC_L counts as a wall or obstacle, below FREE_L as free; unknown in between
STRONG_L, WEAK_WEIGHT = 1.5, 0.6  # seen occupied twice or more: full weight when matching; once: 0.6
GROW_M = 10.0
MAX_CELLS = 8000                # 400 m at 5 cm: a sweep that would grow the map past this is ignored
RAY_BIN = math.radians(0.5)     # free space is cleared up to the nearest point in each 0.5 deg direction


class OccupancyGrid:
    """l[row, col] - row = y index from the smallest y, col = x index. Cell (col, row) spans
    x = ox + col*res .. ox + (col+1)*res and y = oy + row*res .. oy + (row+1)*res."""

    def __init__(self, res=0.05, size_m=20.0, origin=None, logodds=None):
        self.res = float(res)
        if logodds is None:
            n = int(round(size_m / self.res))
            logodds = np.zeros((n, n), np.float32)
            origin = origin or (-n * self.res / 2, -n * self.res / 2)
        self.l = np.ascontiguousarray(logodds, dtype=np.float32)
        self.ox, self.oy = float(origin[0]), float(origin[1])
        self.version = 0

    @property
    def size_m(self):
        h, w = self.l.shape
        return w * self.res, h * self.res

    def cell_of(self, xy):
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        return (np.floor((xy[:, 0] - self.ox) / self.res).astype(np.int64),
                np.floor((xy[:, 1] - self.oy) / self.res).astype(np.int64))

    def ensure(self, x0, y0, x1, y1):
        """Grow the grid in GROW_M steps until the box x0..x1, y0..y1 fits. False if it would pass MAX_CELLS."""
        h, w = self.l.shape
        step = int(round(GROW_M / self.res))

        def cells(need):
            return step * math.ceil(need / GROW_M) if need > 0 else 0

        left, right = cells(self.ox - x0), cells(x1 - (self.ox + w * self.res))
        down, up = cells(self.oy - y0), cells(y1 - (self.oy + h * self.res))
        if not (left or right or down or up):
            return True
        if w + left + right > MAX_CELLS or h + down + up > MAX_CELLS:
            return False
        self.l = np.pad(self.l, ((down, up), (left, right)))
        self.ox -= left * self.res
        self.oy -= down * self.res
        self.version += 1
        return True

    def sweep_cells(self, pose, points, sensor=(0.0, 0.0), moving=None):
        """Cells a sweep seen from `pose` touches -> (hit cells, cleared cells) as flat indices of self.l, or None when
        the grid would grow too large. Hit: the cells of its points (not the `moving` ones - people). Cleared: the
        cells between the LiDAR and the nearest point in each direction (people's points included: the floor up to
        them is empty). Grows the grid when needed."""
        if len(points) == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        P = to_world(pose, points)
        s = to_world(pose, [sensor])[0]
        lo = np.minimum(P.min(axis=0), s) - 1.0
        hi = np.maximum(P.max(axis=0), s) + 1.0
        if not self.ensure(lo[0], lo[1], hi[0], hi[1]):
            return None
        w = self.l.shape[1]
        rel = P - s
        dist = np.hypot(rel[:, 0], rel[:, 1])
        idx = np.nonzero(dist > 2 * self.res)[0]
        free_lin = np.zeros(0, np.int64)
        if len(idx):
            bins = np.floor((np.arctan2(rel[idx, 1], rel[idx, 0]) + math.pi) / RAY_BIN).astype(np.int64)
            order = np.lexsort((dist[idx], bins))
            first = np.ones(len(order), bool)
            first[1:] = bins[order[1:]] != bins[order[:-1]]
            near = idx[order[first]]                        # the nearest point in each direction
            d = dist[near]
            u = rel[near] / d[:, None]
            step = self.res * 0.5
            n = np.floor((d - 1.5 * self.res) / step).astype(np.int64)
            if n.max(initial=0) > 0:
                k = np.arange(int(n.max()))
                mask = k[None, :] < n[:, None]
                tt = k[None, :] * step
                fx = (s[0] + u[:, :1] * tt)[mask]
                fy = (s[1] + u[:, 1:] * tt)[mask]
                cx, cy = self.cell_of(np.column_stack((fx, fy)))
                free_lin = np.unique(cy * w + cx)
        solid = P if moving is None or not np.any(moving) else P[~np.asarray(moving, bool)]
        hx, hy = self.cell_of(solid)
        hit_lin = np.unique(hy * w + hx)
        return hit_lin, np.setdiff1d(free_lin, hit_lin, assume_unique=True)

    def insert(self, pose, points, sensor=(0.0, 0.0), moving=None):
        """Add a sweep seen from `pose` (x, y, yaw on this map): its hit cells become more occupied, its cleared cells
        more free (see sweep_cells). False if the sweep was not added."""
        if len(points) == 0:
            return False
        cells = self.sweep_cells(pose, points, sensor, moving)
        if cells is None:
            return False
        hit_lin, free_lin = cells
        flat = self.l.reshape(-1)
        flat[free_lin] = np.maximum(flat[free_lin] + MISS, L_MIN)
        flat[hit_lin] = np.minimum(flat[hit_lin] + HIT, L_MAX)
        self.version += 1
        return True

    def occupied(self):
        return self.l > OCC_L

    def free(self):
        return self.l < FREE_L

    def likelihood(self, sigma=0.1):
        """How close each cell is to a wall: exp(-d^2 / 2 sigma^2) at distance d (m) from the nearest occupied cell -
        full weight for cells seen occupied more than once, WEAK_WEIGHT for cells seen once (someone walking past, a
        little smear), so the walls the map is sure of lead. float32, same shape."""
        out = np.zeros(self.l.shape, np.float32)
        for threshold, weight in ((OCC_L, WEAK_WEIGHT), (STRONG_L, 1.0)):
            occ = self.l > threshold
            if not occ.any():
                continue
            d = cv2.distanceTransform(np.where(occ, 0, 255).astype(np.uint8), cv2.DIST_L2, 5)
            d *= self.res / sigma
            np.maximum(out, weight * np.exp(-0.5 * d * d), out=out)
        return out

    def known_box(self, margin_m=1.0):
        """(r0, r1, c0, c1): the cells seen so far plus a margin (the whole grid if nothing was seen)."""
        seen = np.abs(self.l) > 0.05
        h, w = self.l.shape
        rows = np.nonzero(seen.any(axis=1))[0]
        cols = np.nonzero(seen.any(axis=0))[0]
        if not len(rows):
            return 0, h, 0, w
        m = int(round(margin_m / self.res))
        return max(0, rows[0] - m), min(h, rows[-1] + 1 + m), max(0, cols[0] - m), min(w, cols[-1] + 1 + m)

    def image(self, box=None):
        """uint8 picture, top row = largest y: free 254, unknown 205, walls 0, shades in between."""
        r0, r1, c0, c1 = box or (0, self.l.shape[0], 0, self.l.shape[1])
        l = self.l[r0:r1, c0:c1]
        # walls show once seen more than once and only with a wall cell next to them (a single hit or a lone cell is a
        # speck, not a wall); free floor once more than one ray crossed it (a lone ray through a gap would draw a streak)
        wall = np.clip((l - 1.0) / 1.5, 0.0, 1.0)
        some = (wall > 0).astype(np.float32)
        alone = cv2.boxFilter(some, -1, (3, 3), normalize=False, borderType=cv2.BORDER_CONSTANT) - some < 0.5
        wall[(some > 0) & alone] = 0.0
        img = np.where(l >= 0, 205.0 - 205.0 * wall, 205.0 + 49.0 * np.clip((-l - 0.8) / 1.2, 0.0, 1.0))
        return np.ascontiguousarray(np.flipud(img.astype(np.uint8)))

    def png(self, crop=True):
        """(PNG bytes, placement): res, origin = the picture's bottom-left corner (m), width and height (pixels)."""
        r0, r1, c0, c1 = self.known_box() if crop else (0, self.l.shape[0], 0, self.l.shape[1])
        ok, buf = cv2.imencode(".png", self.image((r0, r1, c0, c1)))
        if not ok:
            raise RuntimeError("PNG encoding failed")
        return buf.tobytes(), {"res": self.res, "origin": [self.ox + c0 * self.res, self.oy + r0 * self.res],
                               "width": int(c1 - c0), "height": int(r1 - r0)}

    def save(self, folder, info=None):
        """Write map.png, map.json and grid.npz (cropped to what was seen) into folder; returns map.json's content."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        r0, r1, c0, c1 = self.known_box()
        part = OccupancyGrid(self.res, logodds=self.l[r0:r1, c0:c1].copy(),
                             origin=(self.ox + c0 * self.res, self.oy + r0 * self.res))
        np.savez_compressed(folder / "grid.npz", logodds=part.l, res=part.res, origin=np.array([part.ox, part.oy]))
        png, meta = part.png(crop=False)
        (folder / "map.png").write_bytes(png)
        meta.update(info or {})
        meta["size_m"] = [round(meta["width"] * self.res, 2), round(meta["height"] * self.res, 2)]
        meta.setdefault("saved", time.strftime("%Y-%m-%d %H:%M:%S"))
        meta["format"] = "x2-onprem-map/1"
        (folder / "map.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return meta

    @classmethod
    def load(cls, folder):
        with np.load(Path(folder) / "grid.npz") as z:
            return cls(float(z["res"]), logodds=z["logodds"], origin=tuple(float(v) for v in z["origin"]))
