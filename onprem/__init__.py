"""X2 On-Prem: maps and localization for the AgiBot X2 Ultra computed on this PC from the robot's own sensor streams
(chest LiDAR + leg odometry), without the robot's map / SLAM modules.

Read-only by design: it subscribes to topics and never sends the robot a command, a setting or a message.
"""
__version__ = "0.1.0"
