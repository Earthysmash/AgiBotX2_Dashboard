"""The robot's SLAM in 3D (Dashboard): AgiBot's own 3D map and the LiDAR now, drawn where the robot's SLAM says they are.

Read-only - it only uses what bridge.py receives:
- AgiBot's 3D map: /reloc/map_cloud (sensor_msgs/PointCloud2) from the robot's SLAM node (aimrt_slam_node). The SLAM
  relocalizes by matching the LiDAR against a 3D "global map" with NDT (robot log 2026-12-09: "NDT loaded 55489 point
  clouds from the global map") and offers that map on this topic, latched (TRANSIENT_LOCAL, BEST_EFFORT - topic list of
  2026-11-20). It was seen advertised but no message has been received yet: it is probably sent when a map is loaded for
  localization. bridge.py subscribes to it only while the 3D view asks (MAP3D_HOLD) and keeps the last one.
  A robot whose SLAM licence is refused runs no SLAM: no 3D map and no SLAM pose - the view then shows the LiDAR alone.
- The LiDAR now: the chest LiDAR sweep bridge.py keeps (one a second, at most 6000 points), through the LiDAR mounting
  (torso_link -> lidar_chest_front) and the robot's SLAM pose when the sweep arrived, into the map frame. Without a
  SLAM pose it is drawn around the robot instead (torso frame, x forward, y left, z up).
Heights are served as they are; "floor" says where the floor is, for colouring and the floor grid.
"""
import math
import time
from collections import deque

from .bridge import MAP3D_HOLD, TORSO_LIDAR

MAP_MAX_POINTS = 300_000     # far more than a room map (55,489 on 2026-12-09); a bigger cloud is thinned evenly
SWEEP_MAX_AGE = 10.0         # an older LiDAR sweep is not shown
POSE_MAX_AGE = 5.0           # an older SLAM pose is not used: the robot may have walked since
FLOOR_SAMPLES = 15           # the floor height is the median of the last sweeps' estimates
TORSO_H = 0.78               # torso_link above the floor when standing: the LiDAR at 0.96 m (X2 On-Prem, 2026-12-18)
                             # minus its 0.182 m mounting height - used only when no sweep or map shows the floor


def _empty():
    import numpy as np
    return np.zeros((0, 3), np.float32)


def cloud_array(msg, max_points=MAP_MAX_POINTS):
    """sensor_msgs/PointCloud2 as the bridge decodes it -> float32 array (n, 3) of its finite x y z, thinned evenly to
    at most max_points. Any layout: float32 or float64 fields, either byte order, padded rows, extra fields."""
    import numpy as np
    fields = {f.get("name"): f for f in msg.get("fields") or []}
    kinds = {7: "f4", 8: "f8"}                                   # sensor_msgs/PointField FLOAT32, FLOAT64
    if not all(k in fields and fields[k].get("datatype") in kinds for k in "xyz"):
        return _empty()
    step, width, height = int(msg.get("point_step") or 0), int(msg.get("width") or 0), max(1, int(msg.get("height") or 1))
    row = int(msg.get("row_step") or width * step)
    data = msg.get("data") or b""
    if step <= 0 or width <= 0:
        return _empty()
    e = ">" if msg.get("is_bigendian") else "<"
    try:
        dt = np.dtype({"names": list("xyz"), "formats": [e + kinds[fields[k]["datatype"]] for k in "xyz"],
                       "offsets": [int(fields[k]["offset"]) for k in "xyz"], "itemsize": step})
        rows = []
        for r in range(height):
            n = min(width, max(0, (len(data) - r * row) // step))
            if n <= 0:
                break
            rows.append(np.frombuffer(data, dtype=dt, count=n, offset=r * row))
    except (ValueError, TypeError):                             # a field outside the point, a broken message
        return _empty()
    if not rows:
        return _empty()
    a = rows[0] if len(rows) == 1 else np.concatenate(rows)
    xyz = np.column_stack((a["x"], a["y"], a["z"])).astype(np.float32)
    xyz = xyz[np.isfinite(xyz).all(axis=1) & (np.abs(xyz) < 1e4).all(axis=1)]
    if max_points and len(xyz) > max_points:
        xyz = xyz[np.linspace(0, len(xyz) - 1, max_points).astype(np.int64)]
    return np.ascontiguousarray(xyz)


def rot_matrix(q):
    """Quaternion (x, y, z, w) -> 3x3 rotation matrix (the same rotation as bridge._rot)."""
    import numpy as np
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def sweep_points(points, pose=None):
    """Chest LiDAR points [(x, y, z)] -> float32 (n, 3): in the map frame when `pose` (the robot's SLAM pose: x, y, z
    and its orientation q) is given, else in the torso frame."""
    import numpy as np
    p = np.asarray(points, np.float64).reshape(-1, 3)
    t, q = TORSO_LIDAR
    body = p @ rot_matrix(q).T + np.asarray(t)
    if pose:
        body = body @ rot_matrix(pose["q"]).T + np.array([pose["x"], pose["y"], pose.get("z", 0.0)])
    return body.astype(np.float32)


def floor_of(z, pct=3.0):
    """Floor height under a sweep: a low percentile of its point heights (the chest LiDAR sees the floor ahead, as in
    bridge.level_scan). None for too few points."""
    import numpy as np
    return float(np.percentile(z, pct)) if len(z) >= 20 else None


class Slam3D:
    """What the 3D view shows now, from the bridge state. One per app: it remembers the floor of the last sweeps."""

    def __init__(self, bridge):
        self.b = bridge
        self.floors, self.floor_frame = deque(maxlen=FLOOR_SAMPLES), None
        self._key, self._sweep = None, (None, None, None)

    def sweep(self, now):
        """The newest LiDAR sweep -> (float32 (n, 3), "map" | "robot", the SLAM pose it was placed at), or Nones."""
        lid = self.b.lidar
        if not lid or now - lid[1] > SWEEP_MAX_AGE:
            return None, None, None
        sp = getattr(self.b, "lidar_pose", None)
        sp = sp if sp and "q" in sp and abs(sp["at"] - lid[1]) < POSE_MAX_AGE else None
        key = (lid[1], sp["at"] if sp else None)
        if key != self._key:
            pts = sweep_points(lid[0], sp)
            frame = "map" if sp else "robot"
            if frame != self.floor_frame:
                self.floors.clear()
                self.floor_frame = frame
            f = floor_of(pts[:, 2])
            if f is not None:
                self.floors.append(f)
            self._key, self._sweep = key, (pts, frame, sp)
        return self._sweep

    def state(self, now):
        b = self.b
        b.map3d_wanted_until = now + MAP3D_HOLD               # the 3D map stays subscribed while the view asks
        pts, sweep_frame, _ = self.sweep(now)
        mc = b.map_cloud
        cur = b.slam_pose if b.slam_pose and now - b.slam_pose["at"] < POSE_MAX_AGE else None
        frame = "map" if (mc or cur) else "robot"
        show_sweep = pts is not None and sweep_frame == frame
        if self.floors and self.floor_frame == frame:
            floor = sorted(self.floors)[len(self.floors) // 2]
        elif mc is not None:
            floor = floor_of(mc["points"][:, 2], 2.0)
        elif cur:
            floor = cur.get("z", 0.0) - TORSO_H
        else:
            floor = None
        if frame == "robot":
            pose = {"x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}
        else:
            pose = {k: round(float(cur.get(k, 0.0)), 3) for k in ("x", "y", "z", "yaw")} if cur else None
        return {
            "bridge": b.status,
            "frame": frame,                                     # map: the robot's map frame; robot: around the robot
            "pose": pose,                                       # where to draw the robot (None: not known on the map)
            "floor": None if floor is None else round(floor, 3),
            "slam": bool(cur),                                  # a fresh SLAM pose: the robot's SLAM is localizing
            "pose_frame": (cur or {}).get("frame") or None,
            "map": {"key": mc["key"], "points": int(len(mc["points"])), "frame": mc["frame"],
                    "age": round(now - mc["at"], 1)} if mc else None,
            "map_offered": bool(getattr(b, "map_offered", False)),   # the robot's SLAM offers its 3D map topic
            "sweep": {"key": f"{b.lidar[1]:.3f}", "points": int(len(pts)), "age": round(now - b.lidar[1], 1)}
            if show_sweep else None,
        }


def add_routes(app, robot):
    """GET /api/slam3d (what to show; asking keeps the 3D map subscribed), /api/slam3d/map.bin and
    /api/slam3d/scan.bin (float32 x y z triples, little-endian)."""
    from fastapi.responses import Response
    view = Slam3D(robot.bridge)

    def points(arr, **headers):
        return Response(arr.astype("<f4").tobytes(), media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Count": str(len(arr)), **headers})

    @app.get("/api/slam3d")
    def slam3d_state():
        view.b = robot.bridge
        return view.state(time.time())

    @app.get("/api/slam3d/map.bin")
    def slam3d_map():
        mc = robot.bridge.map_cloud
        if not mc:
            return Response(status_code=404)
        return points(mc["points"], **{"X-Key": mc["key"], "X-Frame": mc["frame"] or "map"})

    @app.get("/api/slam3d/scan.bin")
    def slam3d_scan():
        view.b = robot.bridge
        pts, frame, _ = view.sweep(time.time())
        if pts is None:
            return Response(status_code=404)
        return points(pts, **{"X-Key": f"{robot.bridge.lidar[1]:.3f}", "X-Frame": frame})

    return view
