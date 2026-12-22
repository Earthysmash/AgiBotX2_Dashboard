"""After mapping: the clean map, voted over the whole run - "3D first, 2D last", the way the robot's own SLAM saves
its occupancy_map.png from the 3D map it built.

Every recorded sweep is placed at its final pose and counted per cell: how often the cell was seen holding something
(a hit) and how often a ray crossed it on its way to something farther (seen empty). A cell stays a wall only if both
- over the whole run, a good share of the looks saw something there (someone who walked through is a hit for a few
  sweeps and seen empty for the rest), and
- replayed in order, it still holds something at the end (someone who stood in front of the robot for a long time and
  then left was seen empty afterwards - a share alone would keep them).
The 3D point map is built from the same sweeps and loses the columns where something moved through.
"""
from __future__ import annotations

import cv2
import numpy as np

from .geometry import to_world
from .grid import HIT, L_MAX, L_MIN, MISS, OCC_L, OccupancyGrid
from .matcher import changed_mask

OCC_SHARE = 0.35          # a cell is a wall when at least this share of the looks at it saw something there
MIN_HITS = 2              # ... and it was seen holding something in at least 2 sweeps
MIN_EMPTY = 2             # free floor: seen empty at least twice
MOVED_EMPTY = 3           # a cell hit sometimes, not a wall, and seen empty at least this often: something moved
VOXEL = 0.05              # 3D point map: one point per 5 cm cube ...
VOXEL_MIN_SWEEPS = 2      # ... seen in at least 2 sweeps (a single echo is noise)
Z_MIN, Z_MAX = 0.08, 2.6  # ... from just above the floor to 2.6 m
PEOPLE_H = 2.0            # where something moved through, the 3D points below this height go too
_OFF, _OFFZ = 1 << 20, 1 << 11


def _regrow(a, old_origin, grid):
    """Pad a counter array the way grid.ensure padded grid.l (its origin moved down / left by whole cells)."""
    left = int(round((old_origin[0] - grid.ox) / grid.res))
    down = int(round((old_origin[1] - grid.oy) / grid.res))
    h, w = grid.l.shape
    return np.pad(a, ((down, h - a.shape[0] - down), (left, w - a.shape[1] - left)))


def vote(scans, poses, res=0.05):
    """-> (OccupancyGrid of the voted map, hits, seen_empty, moved) for sweeps at their poses. moved: cells something
    moved through or stood in for a while (people), as a bool array of the grid's shape."""
    grid = OccupancyGrid(res)
    hits = np.zeros(grid.l.shape, np.int32)
    empty = np.zeros(grid.l.shape, np.int32)
    last = np.zeros(grid.l.shape, np.float32)          # the run replayed in order, as the live map would see it
    for scan, pose in zip(scans, poses):
        origin = (grid.ox, grid.oy)
        cells = grid.sweep_cells(pose, scan.points, scan.sensor)
        if cells is None:
            continue
        if grid.l.shape != hits.shape:
            hits, empty, last = (_regrow(a, origin, grid) for a in (hits, empty, last))
        hit, cleared = cells
        hits.reshape(-1)[hit] += 1                      # each index appears once per sweep
        empty.reshape(-1)[cleared] += 1
        flat = last.reshape(-1)
        flat[cleared] = np.maximum(flat[cleared] + MISS, L_MIN)
        flat[hit] = np.minimum(flat[hit] + HIT, L_MAX)
    looks = hits + empty
    occupied = (hits >= MIN_HITS) & (hits >= OCC_SHARE * looks) & (last > OCC_L)
    near_wall = cv2.dilate(occupied.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)   # within 10 cm
    moved = (hits >= 1) & ~occupied & (empty >= MOVED_EMPTY) & ~near_wall   # (a wall's edge, grazed by rays, is not)
    free = (empty >= MIN_EMPTY) & ~occupied
    l = np.zeros(grid.l.shape, np.float32)
    l[occupied] = np.clip(1.6 + 0.4 * np.log2(np.maximum(hits[occupied], 1)), 1.6, L_MAX)
    l[free] = np.clip(-1.0 - 0.2 * empty[free], L_MIN, -1.0)
    grid.l = l
    grid.version += 1
    return grid, hits, empty, moved


def _pack(k):
    return ((k[:, 0] + _OFF) << 33) | ((k[:, 1] + _OFF) << 12) | (k[:, 2] + _OFFZ)


def _unpack(keys):
    return np.column_stack((((keys >> 33) & ((1 << 21) - 1)) - _OFF, ((keys >> 12) & ((1 << 21) - 1)) - _OFF,
                            (keys & ((1 << 12) - 1)) - _OFFZ))


class VoxelCounter:
    """How many sweeps saw each 5 cm cube: the 3D point map, kept as packed voxel keys and counts."""

    def __init__(self, voxel=VOXEL):
        self.voxel = voxel
        self.keys = np.zeros(0, np.int64)
        self.counts = np.zeros(0, np.int64)
        self._pending = []
        self.version = 0

    def add(self, scan, pose, field=None):
        """One sweep's recorded 3D points (robot frame, z = height above the floor) placed at its map pose. With the
        live map's field, points below PEOPLE_H standing on floor already seen empty are people: left out."""
        if scan.cloud is None or not len(scan.cloud):
            return
        c = scan.cloud.astype(np.float64) / 100.0
        c = c[(c[:, 2] >= Z_MIN) & (c[:, 2] <= Z_MAX)]
        if field is not None and len(c):
            c = c[~(changed_mask(field, c[:, :2], pose) & (c[:, 2] < PEOPLE_H))]
        if not len(c):
            return
        xyz = np.column_stack((to_world(pose, c[:, :2]), c[:, 2]))
        self._pending.append(np.unique(_pack(np.floor(xyz / self.voxel).astype(np.int64))))
        self.version += 1
        if len(self._pending) >= 50:
            self._merge()

    def _merge(self):
        if not self._pending:
            return
        allk = np.concatenate([self.keys] + self._pending)
        allc = np.concatenate([self.counts] + [np.ones(len(p), np.int64) for p in self._pending])
        self._pending = []
        self.keys, inv = np.unique(allk, return_inverse=True)
        self.counts = np.bincount(inv, weights=allc).astype(np.int64)

    def points(self, min_sweeps=VOXEL_MIN_SWEEPS):
        """(N, 3) float32 centres of the cubes seen in at least min_sweeps sweeps."""
        self._merge()
        keys = self.keys[self.counts >= min_sweeps]
        return ((_unpack(keys) + 0.5) * self.voxel).astype(np.float32)


def cloud3d(scans, poses, grid=None, moved=None):
    """The 3D point map of a run: cubes seen in 2+ sweeps, without the columns where something moved through."""
    vc = VoxelCounter()
    for scan, pose in zip(scans, poses):
        vc.add(scan, pose)
    pts = vc.points()
    if grid is not None and moved is not None and len(pts):
        cx, cy = grid.cell_of(pts[:, :2])
        h, w = moved.shape
        ok = (cx >= 0) & (cx < w) & (cy >= 0) & (cy < h)
        drop = np.zeros(len(pts), bool)
        drop[ok] = moved[cy[ok], cx[ok]] & (pts[ok, 2] < PEOPLE_H)
        pts = pts[~drop]
    return pts
