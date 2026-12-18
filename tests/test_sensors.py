"""Geometry, point clouds, the odometry history, and a 3D sweep -> level 2D scan through the robot's real frame chain."""
import math

import numpy as np

from harness import check, done
from onprem import robot_model as rm
from onprem.geometry import Rigid, between, compose, inverse, matrix_quat, quat_matrix, to_world, wrap
from onprem.sensors import Band, OdomHistory, ScanBuilder, band_points, cloud_xyz, stamp_of, thin


def rot_z(a):
    return np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])


def rot_y(a):
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


# ---- geometry
rng = np.random.default_rng(0)
ok = True
for _ in range(200):
    q = rng.normal(size=4)
    R = quat_matrix(q)
    ok &= np.allclose(quat_matrix(matrix_quat(R)), R, atol=1e-9) and np.allclose(R @ R.T, np.eye(3), atol=1e-9)
check("quaternion <-> rotation matrix round trip (all branches)", ok)
a, b = (1.0, 2.0, 0.5), (-0.3, 0.7, -1.2)
check("compose(a, between(a, b)) == b", np.allclose(compose(a, between(a, b)), b))
check("compose(a, inverse(a)) == identity", np.allclose(compose(a, inverse(a)), (0, 0, 0), atol=1e-12))
check("to_world places points by the pose", np.allclose(to_world((1, 2, math.pi / 2), [[1, 0]]), [[1, 3]]))
check("wrap keeps angles in -pi..pi", abs(wrap(3 * math.pi) - math.pi) < 1e-9 or abs(wrap(3 * math.pi) + math.pi) < 1e-9)
T = Rigid.from_tq((0.1, 0.2, 0.3), (0.2, -0.1, 0.4, 0.9))
P = rng.normal(size=(10, 3))
check("Rigid inverse undoes the transform", np.allclose(T.inverse().apply(T.apply(P)), P))

# ---- PointCloud2
dt = np.dtype({"names": ["x", "y", "z", "intensity", "ring", "timestamp"],
               "formats": ["<f4", "<f4", "<f4", "<f4", "<u2", "<f8"], "offsets": [0, 4, 8, 12, 16, 24], "itemsize": 32})
arr = np.zeros(5, dt)
arr["x"], arr["y"], arr["z"] = [1, 2, np.nan, 0, 3], [0.5, 0, 0, 0, -1], [0.1, 0.2, 0.3, 0, 0.4]
FIELDS = [{"name": n, "offset": o, "datatype": d, "count": 1} for n, o, d in
          (("x", 0, 7), ("y", 4, 7), ("z", 8, 7), ("intensity", 12, 7), ("ring", 16, 4), ("timestamp", 24, 8))]
msg = {"header": {"stamp": {"sec": 1797573427, "nanosec": 500000000}}, "fields": FIELDS, "width": 5, "height": 1,
       "point_step": 32, "row_step": 160, "is_bigendian": False, "data": arr.tobytes()}
pts = cloud_xyz(msg)
check("the robot's LiDAR layout decodes (NaN and (0,0,0) points dropped)",
      pts.shape == (3, 3) and np.allclose(pts[:, 0], [1, 2, 3]) and np.allclose(pts[:, 2], [0.1, 0.2, 0.4]))
check("message time", abs(stamp_of(msg) - 1797573427.5) < 1e-6)
rows = np.zeros(4, dt)
rows["x"], rows["y"], rows["z"] = [1, 2, 3, 4], [1, 1, 1, 1], [1, 1, 1, 1]
padded = rows[:2].tobytes() + b"\0" * 16 + rows[2:].tobytes() + b"\0" * 16
org = dict(msg, width=2, height=2, row_step=80, data=padded)
check("an organised cloud with padded rows decodes", np.allclose(cloud_xyz(org)[:, 0], [1, 2, 3, 4]))
check("a truncated sweep gives the points that are there", len(cloud_xyz(dict(msg, data=arr.tobytes()[:100]))) == 2)
check("a cloud without x/y/z gives nothing", len(cloud_xyz(dict(msg, fields=FIELDS[3:]))) == 0)
check("a big-endian cloud decodes", np.allclose(cloud_xyz(dict(msg, is_bigendian=True, data=arr.astype(
    dt.newbyteorder(">")).tobytes()))[:, 0], [1, 2, 3]))

# ---- odometry history
yaw90 = matrix_quat(rot_z(math.pi / 2))
h = OdomHistory()
h.add(10.0, (0, 0, 0), (0, 0, 0, 1))
h.add(10.1, (1, 0, 0), yaw90)
p, q = h.pose_at(10.05)
R = quat_matrix(q)
check("interpolates the position", np.allclose(p, (0.5, 0, 0)))
check("and the heading (slerp)", abs(math.degrees(math.atan2(R[1, 0], R[0, 0])) - 45) < 1e-6)
check("before the history: no pose", h.pose_at(9.0) is None)
check("a little after the newest: the newest", np.allclose(h.pose_at(10.3)[0], (1, 0, 0)))
check("long after the newest: no pose", h.pose_at(11.0) is None)
h.add(10.05, (5, 5, 5), (0, 0, 0, 1))
check("out-of-order messages are ignored", len(h) == 2)
h.add(3.0, (0, 0, 0), (0, 0, 0, 1))
check("the robot's clock going back starts the history over", len(h) == 1 and h.newest() == 3.0)
h2 = OdomHistory(keep_s=1.0)
for i in range(2000):
    h2.add(i * 0.01, (i, 0, 0), (0, 0, 0, 1))
check("old odometry is trimmed", len(h2) < 700 and h2.pose_at(19.95) is not None)

# ---- 3D sweep -> level 2D scan, through the robot's real mounting
T_LI = Rigid.from_tq(*rm.STATIC[(rm.LIDAR_FRAME, rm.IMU_FRAME)])
T_TL = Rigid.from_tq(*rm.STATIC[(rm.TORSO_FRAME, rm.LIDAR_FRAME)])
yaw0, pitch = math.radians(30), math.radians(3)
T_OT = Rigid(rot_z(yaw0) @ rot_y(pitch), (2.0, 1.0, 0.74))        # torso: 30 deg heading, leaning 3 deg forward
T_OL, T_OI = T_OT @ T_TL, T_OT @ T_TL @ T_LI
fwd, left = np.array([math.cos(yaw0), math.sin(yaw0)]), np.array([-math.sin(yaw0), math.cos(yaw0)])
base = np.array([2.0, 1.0])
wall = [np.r_[base + 3.0 * fwd + w * left, z] for w in np.arange(-1.5, 1.51, 0.05) for z in np.arange(0.0, 2.01, 0.1)]
floor = [np.r_[base + a * fwd + w * left, 0.0] for a in np.arange(0.6, 4.0, 0.1) for w in np.arange(-1.5, 1.51, 0.1)]
arm = [np.r_[base + 0.25 * fwd + 0.3 * left, z] for z in (0.8, 0.9, 1.0)]
P_O = np.array(wall + floor + arm)
P_L = T_OL.inverse().apply(P_O).astype(np.float32)
builder = ScanBuilder()
scan = builder.build(5.0, P_L, T_OI.t, matrix_quat(T_OI.R), keep_cloud=True)
check("the robot's pose in the odometry frame is the torso's",
      np.allclose(scan.odom[:2], (2.0, 1.0), atol=1e-6) and abs(math.degrees(scan.odom[2]) - 30) < 0.01,
      f"{scan.odom}")
check("the floor is found: LiDAR height above it", abs(scan.sensor_h - T_OL.t[2]) < 0.02,
      f"{scan.sensor_h:.3f} vs {T_OL.t[2]:.3f}")
check("the wall lands 3 m ahead in the level robot frame, whatever the lean",
      len(scan.points) > 40 and np.all(np.abs(scan.points[:, 0] - 3.0) < 0.03), f"{len(scan.points)} points")
check("the floor and the robot's own arm are left out", not np.any(scan.points[:, 0] < 2.5))
e = T_OL.t[:2] - T_OT.t[:2]
lx, ly = math.cos(yaw0) * e[0] + math.sin(yaw0) * e[1], -math.sin(yaw0) * e[0] + math.cos(yaw0) * e[1]
check("the LiDAR's place on the robot", np.allclose(scan.sensor, (lx, ly), atol=1e-6) and 0.09 < scan.sensor[0] < 0.12,
      f"{scan.sensor}")
z_cm = scan.cloud[:, 2]
check("recordings keep heights above the floor (cm)", z_cm.min() >= -30 and z_cm.max() <= 250 and np.any(z_cm > 150))
again = band_points(scan.cloud, scan.sensor)
gap1 = max(float(np.linalg.norm(scan.points - p, axis=1).min()) for p in again)
gap2 = max(float(np.linalg.norm(again - p, axis=1).min()) for p in scan.points)
# (the recording keeps centimetres: at the wall's ends the lone-point and nearest-point steps may pick a neighbour)
check("a recording re-cut gives the same wall", len(again) > 0 and np.all(np.abs(again[:, 0] - 3.0) < 0.06)
      and abs(len(again) - len(scan.points)) <= 0.15 * len(scan.points) and gap2 <= 0.071
      and abs(again[:, 1].min() - scan.points[:, 1].min()) <= 0.11 and abs(again[:, 1].max() - scan.points[:, 1].max()) <= 0.11,
      f"{len(again)} vs {len(scan.points)} points, gaps {gap1:.3f} / {gap2:.3f} m")
low = band_points(scan.cloud, scan.sensor, Band(min_h=1.95, max_h=2.0))
check("another height band can be cut from a recording", 0 < len(low) < len(scan.points))
check("thin keeps one point per cell", len(thin(np.array([[0.01, 0.01], [0.02, 0.03], [0.07, 0.01]]), 0.05)) == 2)
check("an empty sweep gives no scan", builder.build(6.0, np.zeros((0, 3), np.float32), T_OI.t, (0, 0, 0, 1)) is None)

# like a 2D laser scanner: only the nearest point in each direction (what stands behind it is not drawn)
from onprem.sensors import nearest_per_direction  # noqa: E402
pts = np.array([[2.0, 0.0], [3.0, 0.0], [5.0, 0.01], [2.0, 1.0], [4.0, 2.5]], np.float32)   # (4, 2.5): its own direction
near = nearest_per_direction(pts, (0.0, 0.0), 0.5)
check("nearest point per direction: what is behind it is dropped", len(near) == 3
      and [2.0, 0.0] in near.tolist() and [3.0, 0.0] not in near.tolist() and [5.0, 0.01] not in near.tolist(), f"{near.tolist()}")
check("nearest per direction off (0 deg) keeps everything", len(nearest_per_direction(pts, (0.0, 0.0), 0)) == 5)

# lone points: LiDAR noise and stray echoes are dropped, walls and furniture edges kept
from onprem.sensors import drop_lonely  # noqa: E402
wall_line = np.array([[3.0, y] for y in np.arange(-1.0, 1.0, 0.05)])
stray = np.array([[1.2, 0.4], [5.0, -2.0]])
kept = drop_lonely(np.vstack((wall_line, stray)), reach=3, min_neighbours=2)
check("lone points are dropped, a wall line is kept", len(kept) == len(wall_line) and not any((kept == s_).all(1).any() for s_ in stray),
      f"{len(kept)} kept of {len(wall_line) + len(stray)}")
check("a small cluster (chair-leg sized, 3 points) survives the first, gentler pass",
      len(drop_lonely(np.array([[1.0, 1.0], [1.05, 1.0], [1.0, 1.05]]), reach=2, min_neighbours=1)) == 3)

done()
