"""The X2 Ultra as this program sees it: the topics it reads and where the chest LiDAR sits.

Measured on the robot on 2026-12-18 (read-only):
- the down-sampled LiDAR topic carries ~3.5 sweeps/s of ~25,900 points (x, y, z, intensity, ring, timestamp), ~2.8 MB/s;
  the full topic is 10 sweeps/s (~8 MB/s: use a LAN cable);
- the leg odometry is ~160 messages/s, the pose of lidar_imu_chest_front in leg_odom - a gravity-aligned frame whose
  z = 0 is about floor level (the IMU sat at z = 0.909 m while the robot stood);
- neither needs the robot's map / SLAM modules (they run even when those are refused a license).

The mounting below was read from the robot's /tf_static the same day. The program reads /tf_static again at every
connection and uses the robot's own values; these are the fallback.
"""
LIDAR = "/aima/hal/sensor/lidar_chest_front/lidar_pointcloud_down_sampling"
LIDAR_FULL = "/aima/hal/sensor/lidar_chest_front/lidar_pointcloud"
LEG_ODOM = "/aima/mc/leg_odometry"
LIDAR_IMU = "/aima/hal/sensor/lidar_chest_front/imu"   # 200 Hz: recorded for later (deskewing, gyro fusion)
TF_STATIC = "/tf_static"

LIDAR_FRAME = "lidar_chest_front"
IMU_FRAME = "lidar_imu_chest_front"     # the leg odometry gives this frame's pose
TORSO_FRAME = "torso_link"              # the robot's position and heading on a map are this frame's

# (parent, child) -> (translation xyz in m, rotation quaternion xyzw): the child's pose in the parent
STATIC = {
    (LIDAR_FRAME, IMU_FRAME): ((-0.0112, 0.0045, 0.0157), (0.49707, -0.50439, -0.49729, 0.50122)),
    (TORSO_FRAME, LIDAR_FRAME): ((0.1026, 0.0, 0.1816), (-0.70711, 0.0, 0.0, 0.70711)),
}
