"""Where does a 2D scan fit on a map?

The map becomes a likelihood field: 1.0 on walls, fading to ~0 about 0.3 m away. A pose's score is the mean field
value under the scan's points (0..1). match() searches near a guess - a grid of positions and headings (10 cm, 2 deg),
a finer one around the best (5 cm, 0.5 deg) - then polishes with Gauss-Newton on the smooth field for sub-cell
accuracy. global_search() tries every free spot of the map at every heading on a coarse copy of the field and match()es
the best few.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .geometry import wrap

INLIER = 0.5            # a point whose field value is above this lies within ~0.12 m of a wall (sigma 0.1 m)


@dataclass
class Field:
    data: np.ndarray                # (H, W) float32 likelihood, row 0 = smallest y
    res: float
    ox: float
    oy: float
    free: np.ndarray | None = None  # (H, W) bool known-free cells (where the robot can stand), for global_search

    @classmethod
    def from_grid(cls, grid, sigma=0.1, with_free=False):
        return cls(grid.likelihood(sigma), grid.res, grid.ox, grid.oy, grid.free() if with_free else None)


@dataclass
class Match:
    pose: tuple            # (x, y, yaw) on the map
    score: float           # mean field value of the points there, 0..1
    inliers: float         # share of the points within ~0.12 m of a wall
    cov: np.ndarray | None = None   # 3x3: how sure the pose is, per direction (a corridor: unsure along it)


COV_SCALE = 4.0                                    # Gauss-Newton covariances are optimistic: widen them
COV_FLOOR = (0.02, 0.02, math.radians(0.5))        # never surer than 2 cm / 0.5 deg
COV_CAP = (1.0, 1.0, math.radians(20))             # nothing to hold on to: at most this unsure


def covariance(field, pts, pose):
    """How sure a matched pose is: the inverse of the fit's curvature (Gauss-Newton) times the leftover misfit."""
    px, py = pts[:, 0], pts[:, 1]
    c, s = math.cos(pose[2]), math.sin(pose[2])
    m, gx, gy = _bilinear(field, pose[0] + c * px - s * py, pose[1] + s * px + c * py)
    J = np.column_stack((gx, gy, gx * (-s * px - c * py) + gy * (c * px - s * py)))
    r = 1.0 - m
    s2 = float((r * r).sum()) / max(1, len(pts) - 3)
    floor = np.array(COV_FLOOR) ** 2
    cap = np.array(COV_CAP) ** 2
    try:
        cov = COV_SCALE * s2 * np.linalg.inv(J.T @ J + np.diag(1.0 / cap))
    except np.linalg.LinAlgError:
        return np.diag(cap)
    w, V = np.linalg.eigh((cov + cov.T) / 2)      # keep it a proper covariance within the floor and the cap
    cov = V @ np.diag(np.clip(w, floor.min(), cap.max())) @ V.T
    cov[np.diag_indices(3)] = np.clip(np.diag(cov), floor, cap)
    return cov


def sample(points, n):
    """At most n points spread over the whole scan - the same ones every time for the same scan."""
    points = np.asarray(points, dtype=float)
    if len(points) <= n:
        return points
    idx = np.random.default_rng(len(points)).choice(len(points), n, replace=False)
    return points[np.sort(idx)]


def _values(field, pts, pose):
    c, s = math.cos(pose[2]), math.sin(pose[2])
    u = np.floor((pose[0] + c * pts[:, 0] - s * pts[:, 1] - field.ox) / field.res).astype(np.int64)
    v = np.floor((pose[1] + s * pts[:, 0] + c * pts[:, 1] - field.oy) / field.res).astype(np.int64)
    h, w = field.data.shape
    ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    out = np.zeros(len(pts), np.float32)
    out[ok] = field.data[v[ok], u[ok]]
    return out


def evaluate(field, pts, pose):
    """(score, inlier share) of the points at this pose."""
    vals = _values(field, np.asarray(pts, dtype=float), pose)
    if not len(vals):
        return 0.0, 0.0
    return float(vals.mean()), float((vals > INLIER).mean())


def _grid_scores(field, pts, x0, y0, yaws, n, step):
    """Scores (A, K, K): every heading in yaws x every offset (i - n, j - n) * step cells from (x0, y0)."""
    h, w = field.data.shape
    flat = field.data.reshape(-1)
    c, s = np.cos(yaws)[:, None], np.sin(yaws)[:, None]
    ui = np.floor((x0 + c * pts[:, 0] - s * pts[:, 1] - field.ox) / field.res).astype(np.int64)
    vi = np.floor((y0 + s * pts[:, 0] + c * pts[:, 1] - field.oy) / field.res).astype(np.int64)
    offs = np.arange(-n, n + 1, dtype=np.int64) * step
    U = ui[:, None, None, :] + offs[None, :, None, None]
    V = vi[:, None, None, :] + offs[None, None, :, None]
    ok = (U >= 0) & (U < w) & (V >= 0) & (V < h)
    return np.where(ok, flat[np.where(ok, V * w + U, 0)], 0.0).mean(axis=-1)


def _bilinear(field, x, y):
    """Field values and their gradient (per metre) at world points, bilinear between cell centres; 0 off the map."""
    h, w = field.data.shape
    u = (x - field.ox) / field.res - 0.5
    v = (y - field.oy) / field.res - 0.5
    u0, v0 = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
    ok = (u0 >= 0) & (u0 < w - 1) & (v0 >= 0) & (v0 < h - 1)
    u0, v0 = np.clip(u0, 0, max(w - 2, 0)), np.clip(v0, 0, max(h - 2, 0))
    fu, fv = u - u0, v - v0
    d = field.data
    m00, m10, m01, m11 = d[v0, u0], d[v0, u0 + 1], d[v0 + 1, u0], d[v0 + 1, u0 + 1]
    val = (1 - fv) * ((1 - fu) * m00 + fu * m10) + fv * ((1 - fu) * m01 + fu * m11)
    gx = ((1 - fv) * (m10 - m00) + fv * (m11 - m01)) / field.res
    gy = ((1 - fu) * (m01 - m00) + fu * (m11 - m10)) / field.res
    return np.where(ok, val, 0.0), np.where(ok, gx, 0.0), np.where(ok, gy, 0.0)


@dataclass
class Prior:
    """What the leg odometry predicted, as a soft pull: moving sigma_xy (m) / sigma_th (rad) away from the prediction
    costs `weight` in score. A scan that clearly fits elsewhere still wins; one that fits several places about as well
    (a long corridor) stays with the odometry instead of wandering.
    Used for the heading only (HEADING_PRIOR): the leg odometry's heading comes from the IMU and held within ~1 deg over
    the real "Lab" run, while the scan matcher - with a LiDAR that sees only +-45 deg ahead - picked a wrong rotation in
    fast turns and kept it (51 deg off; with this prior 3.7 deg). A pull on the position held back the corrections of
    biased odometry (simulated hall: 8.5 cm off instead of 3.6), so sigma_xy is infinite there."""
    sigma_xy: float = 0.05
    sigma_th: float = math.radians(1.0)
    weight: float = 0.005

    def cost(self, dx, dy, dth):
        return self.weight * ((dx / self.sigma_xy) ** 2 + (dy / self.sigma_xy) ** 2 + (dth / self.sigma_th) ** 2)


HEADING_PRIOR = Prior(sigma_xy=float("inf"), sigma_th=math.radians(1.0), weight=0.005)


def _objective(field, pts, pose, prior=None, center=None):
    """Mean field value under the points, bilinear (so it sees sub-cell moves), minus the prior's cost."""
    c, s = math.cos(pose[2]), math.sin(pose[2])
    m, _, _ = _bilinear(field, pose[0] + c * pts[:, 0] - s * pts[:, 1], pose[1] + s * pts[:, 0] + c * pts[:, 1])
    value = float(m.mean())
    if prior is not None and center is not None:
        value -= prior.cost(pose[0] - center[0], pose[1] - center[1], wrap(pose[2] - center[2]))
    return value


def _gauss_newton(field, pts, pose, iters=10, prior=None, center=None):
    """Polish a pose: minimise sum (1 - field)^2 over the points (+ the prior's pull toward center), steps capped at
    one cell and 1 deg."""
    x, y, th = pose
    px, py = pts[:, 0], pts[:, 1]
    cap = np.array([field.res, field.res, math.radians(1.0)])
    pull = None
    if prior is not None and center is not None:
        pull = len(pts) * prior.weight * np.array([1 / prior.sigma_xy ** 2, 1 / prior.sigma_xy ** 2, 1 / prior.sigma_th ** 2])
    for _ in range(iters):
        c, s = math.cos(th), math.sin(th)
        m, gx, gy = _bilinear(field, x + c * px - s * py, y + s * px + c * py)
        J = np.column_stack((gx, gy, gx * (-s * px - c * py) + gy * (c * px - s * py)))
        H = J.T @ J
        g = J.T @ (1.0 - m)
        if pull is not None:
            H = H + np.diag(pull)
            g = g - pull * np.array([x - center[0], y - center[1], wrap(th - center[2])])
        try:
            d = np.linalg.solve(H + np.eye(3) * (1e-6 * max(float(np.trace(H)), 1e-9)), g)
        except np.linalg.LinAlgError:
            break
        if not np.isfinite(d).all():
            break
        d = np.clip(d, -cap, cap)
        x, y, th = x + d[0], y + d[1], th + d[2]
        if np.all(np.abs(d) < 1e-4):
            break
    return (float(x), float(y), float(th))


def changed_mask(field, points, pose, far=0.05):
    """True for the points that land, at this pose, on cells the map knows to be free and away from any wall
    (field < far): people, and things moved in since that floor was seen empty. Needs field.free."""
    points = np.asarray(points, dtype=float)
    new = np.zeros(len(points), bool)
    if field.free is None or not len(points):
        return new
    c, s = math.cos(pose[2]), math.sin(pose[2])
    u = np.floor((pose[0] + c * points[:, 0] - s * points[:, 1] - field.ox) / field.res).astype(np.int64)
    v = np.floor((pose[1] + s * points[:, 0] + c * points[:, 1] - field.oy) / field.res).astype(np.int64)
    h, w = field.data.shape
    ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    new[ok] = field.free[v[ok], u[ok]] & (field.data[v[ok], u[ok]] < far)
    return new


def split_changes(field, points, pose, far=0.05):
    """-> (the points that are not changes, how many were). See changed_mask."""
    points = np.asarray(points, dtype=float)
    new = changed_mask(field, points, pose, far)
    return points[~new], int(new.sum())


def match(field, points, guess, lin=0.3, ang=math.radians(8), max_points=400, prior=None):
    """Best pose for the scan within +-lin m and +-ang rad of guess -> Match. With a Prior, guess is the odometry's
    prediction and moving away from it costs a little."""
    pts = sample(points, max_points)
    if len(pts) < 10:
        return Match(tuple(float(v) for v in guess), 0.0, 0.0)
    center = (float(guess[0]), float(guess[1]), float(guess[2]))
    best = center
    for step, half_lin, ang_step, half_ang in ((2, lin, math.radians(2.0), ang),
                                               (1, 2 * field.res, math.radians(0.5), math.radians(2.0))):
        n = max(1, int(round(half_lin / (step * field.res))))
        k = max(0, int(round(half_ang / ang_step)))
        yaws = best[2] + np.arange(-k, k + 1) * ang_step
        sc = _grid_scores(field, pts, best[0], best[1], yaws, n, step)
        if prior is not None:
            offs = np.arange(-n, n + 1) * step * field.res
            dx, dy = best[0] + offs - center[0], best[1] + offs - center[1]
            dth = (yaws - center[2] + math.pi) % (2 * math.pi) - math.pi
            sc = sc - prior.weight * ((dx[None, :, None] / prior.sigma_xy) ** 2 + (dy[None, None, :] / prior.sigma_xy) ** 2
                                      + (dth[:, None, None] / prior.sigma_th) ** 2)
        a, i, j = np.unravel_index(int(np.argmax(sc)), sc.shape)
        best = (best[0] + (int(i) - n) * step * field.res, best[1] + (int(j) - n) * step * field.res, float(yaws[a]))
    polished = _gauss_newton(field, pts, best, prior=prior, center=center)
    if _objective(field, pts, polished, prior, center) >= _objective(field, pts, best, prior, center):
        best = polished                                   # judged on the smooth field: sub-cell moves count
    score, inl = evaluate(field, pts, best)
    return Match((best[0], best[1], wrap(best[2])), score, inl, covariance(field, pts, best))


def global_search(field, points, step=0.25, ang_step=math.radians(5), keep=10, max_points=120):
    """Candidates for a scan anywhere on the map's free space: Match list, best first (empty if none)."""
    if field.free is None:
        raise ValueError("global_search needs a field with its free-space mask")
    pts = sample(points, max_points)
    if len(pts) < 20:
        return []
    k = max(1, int(round(step / field.res)))
    h, w = field.data.shape
    hc, wc = h // k, w // k
    if hc == 0 or wc == 0:
        return []
    coarse = field.data[:hc * k, :wc * k].reshape(hc, k, wc, k).max(axis=(1, 3))   # walls stay visible when shrunk
    free = field.free[:hc * k, :wc * k].reshape(hc, k, wc, k).any(axis=(1, 3))
    rows, cols = np.nonzero(free)
    if not len(rows):
        return []
    cell = k * field.res
    cx, cy = field.ox + (cols + 0.5) * cell, field.oy + (rows + 0.5) * cell
    flat = coarse.reshape(-1)
    found = []
    for yaw in np.arange(0.0, 2 * math.pi, ang_step):
        c, s = math.cos(yaw), math.sin(yaw)
        px, py = c * pts[:, 0] - s * pts[:, 1], s * pts[:, 0] + c * pts[:, 1]
        for a in range(0, len(cx), 4096):
            U = np.floor((cx[a:a + 4096, None] + px[None, :] - field.ox) / cell).astype(np.int64)
            V = np.floor((cy[a:a + 4096, None] + py[None, :] - field.oy) / cell).astype(np.int64)
            ok = (U >= 0) & (U < wc) & (V >= 0) & (V < hc)
            sc = np.where(ok, flat[np.where(ok, V * wc + U, 0)], 0.0).mean(axis=1)
            for i in np.argsort(sc)[-8:]:
                found.append((float(sc[i]), float(cx[a + i]), float(cy[a + i]), float(yaw)))
    found.sort(reverse=True)
    picked = []
    for sc, x, y, yaw in found:                     # the best few, not all at one spot
        if all(math.hypot(x - p[1], y - p[2]) > 0.75 or abs(wrap(yaw - p[3])) > math.radians(25) for p in picked):
            picked.append((sc, x, y, yaw))
            if len(picked) >= keep:
                break
    out = [match(field, points, (x, y, yaw), lin=step * 1.5, ang=ang_step * 1.5) for _, x, y, yaw in picked]
    out.sort(key=lambda m: m.score, reverse=True)
    return out
