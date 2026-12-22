"""Recordings: what a mapping run saw, so its map can be rebuilt later without the robot (other settings, better
algorithms).

data/sessions/<name>/meta.json plus part-0000.npz, part-0001.npz, ... (100 sweeps each). Per sweep: the robot time,
the planar odometry pose, where the LiDAR sits on the robot, the LiDAR height used, and the robot-frame points with
their height above the floor in centimetres (int16, one per 5 cm) - roughly 20-60 kB a sweep, not the raw cloud.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .sensors import Band, Scan, band_points

PART = 100


class SessionWriter:
    def __init__(self, folder, info=None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=False)
        self.meta = {"format": "x2-onprem-session/1", "started": time.strftime("%Y-%m-%d %H:%M:%S"), "sweeps": 0}
        self.meta.update(info or {})
        self.sweeps, self._buf, self._part = 0, [], 0
        self._imu = []                  # (t, gyro xyz, accel xyz) of the LiDAR's IMU since the last part
        self._write_meta()

    def add_imu(self, t, gyro, accel):
        self._imu.append((t, *gyro, *accel))

    def add(self, scan):
        if scan.cloud is None:
            return
        self._buf.append(scan)
        self.sweeps += 1
        if len(self._buf) >= PART:
            self._flush()

    def _flush(self):
        if not self._buf:
            return
        buf, self._buf = self._buf, []
        counts = np.array([len(s.cloud) for s in buf], np.int32)
        cloud = np.concatenate([s.cloud for s in buf]) if counts.sum() else np.zeros((0, 3), np.int16)
        imu, self._imu = np.array(self._imu, dtype=np.float64).reshape(-1, 7), []
        np.savez_compressed(self.folder / f"part-{self._part:04d}.npz",
                            t=np.array([s.t for s in buf]), odom=np.array([s.odom for s in buf]),
                            sensor=np.array([s.sensor for s in buf]), sensor_h=np.array([s.sensor_h for s in buf]),
                            counts=counts, cloud=cloud, imu=imu)
        self._part += 1
        self._write_meta()

    def _write_meta(self):
        self.meta["sweeps"] = self.sweeps
        (self.folder / "meta.json").write_text(json.dumps(self.meta, indent=2, ensure_ascii=False), encoding="utf-8")

    def close(self):
        self._flush()
        self.meta["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write_meta()


def read_session(folder, band=None):
    """Yield the recorded sweeps as Scans (their 2D points re-cut from the recorded points with this height band)."""
    band = band or Band()
    for part in sorted(Path(folder).glob("part-*.npz")):
        with np.load(part) as z:
            t, odom, sensor, sensor_h = z["t"], z["odom"], z["sensor"], z["sensor_h"]
            offs = np.concatenate(([0], np.cumsum(z["counts"])))
            cloud = z["cloud"]
        for i in range(len(t)):
            c = cloud[offs[i]:offs[i + 1]]
            s = (float(sensor[i][0]), float(sensor[i][1]))
            yield Scan(float(t[i]), tuple(float(v) for v in odom[i]), band_points(c, s, band), s, c,
                       float(sensor_h[i]), int(len(c)))


def session_info(folder):
    try:
        meta = json.loads((Path(folder) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    meta["name"] = Path(folder).name
    return meta


def read_imu(folder):
    """The recorded LiDAR IMU samples: (N, 7) = t, gyro x y z (rad/s), accel x y z (m/s2); empty if none."""
    parts = []
    for part in sorted(Path(folder).glob("part-*.npz")):
        with np.load(part) as z:
            if "imu" in z.files:
                parts.append(z["imu"])
    return np.concatenate(parts) if parts else np.zeros((0, 7))
