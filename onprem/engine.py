"""The engine: robot messages in (read-only), mapping / localization / recording in a worker thread, state out for the
web page."""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from . import __version__
from . import robot_model as rm
from .bridge import ReadOnlyBridge, TopicStats
from .geometry import to_world
from .grid import OccupancyGrid
from .localizer import Localizer
from .mapper import Mapper
from .matcher import sample
from .recorder import SessionWriter, read_session, session_info
from .sensors import OdomHistory, ScanBuilder, cloud_xyz, stamp_of

_BAD_CHARS = set('\\/:*?"<>|')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
VIEW_POINTS, VIEW_PATH = 1500, 1500
REPLAY_S = 1.0        # a sweep this much later than the stream's usual delay is a replayed old one
CLOCK_SAMPLES = 20    # messages per stream before the two boards' clocks are compared
CLOCK_SKEW_S = 0.5    # a larger difference between them is corrected


def clean_name(name):
    """A map / recording name that is safe as a folder name ('' when empty); ValueError when it is not."""
    name = " ".join(str(name or "").split())
    if not name:
        return ""
    if (len(name) > 40 or name.endswith(".") or name.startswith(".") or name.upper() in _RESERVED
            or any(ch in _BAD_CHARS or ord(ch) < 32 for ch in name)):
        raise ValueError('Use a name of up to 40 characters without \\ / : * ? " < > | and not starting or ending '
                         'with a dot')
    return name


def _thin_path(path, n):
    if len(path) <= n:
        return [p[1:4] for p in path]
    step = len(path) / n
    return [path[int(i * step)][1:4] for i in range(n)] + [path[-1][1:4]]


class Engine:
    def __init__(self, data_dir, bridge_url="ws://10.0.1.40:8765", lidar_topic=rm.LIDAR, start_worker=True):
        self.data = Path(data_dir)
        self.maps_dir, self.sessions_dir = self.data / "maps", self.data / "sessions"
        self.maps_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.lidar_topic = lidar_topic
        self.odom = OdomHistory()
        self.builder = ScanBuilder()
        self.lock = threading.RLock()
        self.mode, self.run_name = "idle", None
        self.mapper = self.localizer = self.writer = None
        self.scan, self.scan_pose, self.last_sweep_at = None, None, None
        self.pending_pose, self.pending_locate, self.locate_result = None, False, None
        self.jobs = {}
        self.counters = {"sweeps": 0, "no_odometry": 0, "replayed": 0, "dropped": 0, "ms": 0.0, "last_error": ""}
        self.static_from_robot = False
        self.static_found = {}                           # mounting transforms received from the robot so far
        # (PC receive time - robot stamp) of the latest messages per stream: the smallest is the stream's own delay
        # plus its board's clock offset; replayed old messages only add larger values
        self.delays = {"odom": deque(maxlen=200), "lidar": deque(maxlen=200)}
        self.no_odom_at = deque(maxlen=200)              # when sweeps had no odometry (the page warns about recent ones)
        self.live_sweeps = TopicStats()                  # sweeps as they come live (not the replayed ones): the real rate
        self.clock_note = ""
        self._lists, self._lists_at = None, 0.0
        self._png_cache = (None, None)
        self._q = queue.Queue(maxsize=1)
        self.bridge = ReadOnlyBridge(bridge_url, {lidar_topic: self.on_cloud, rm.LEG_ODOM: self.on_odom,
                                                  rm.TF_STATIC: self.on_tf_static})
        if start_worker:
            threading.Thread(target=self._work, name="onprem-worker", daemon=True).start()

    # ---- robot messages (called on the bridge's event loop: keep them light)

    def skew(self):
        """How far the LiDAR board's clock is ahead of the legs' board (s), once both streams have run a little."""
        lid, odo = self.delays["lidar"], self.delays["odom"]
        if len(lid) < CLOCK_SAMPLES or len(odo) < CLOCK_SAMPLES:
            return None
        return min(odo) - min(lid)

    def on_odom(self, msg, now):
        t = stamp_of(msg)
        pose = msg["pose"]["pose"]
        p, q = pose["position"], pose["orientation"]
        self.delays["odom"].append(now - t)
        self.odom.add(t, (p["x"], p["y"], p["z"]), (q["x"], q["y"], q["z"], q["w"]))

    def on_tf_static(self, msg, now):
        """The robot's own mounting values; each of its boards sends its transforms in a message of its own, so they are
        collected across messages (2026-12-18: the two needed came in different ones)."""
        found = {}
        for tr in msg.get("transforms", []):
            key = (tr["header"]["frame_id"], tr["child_frame_id"])
            if key in rm.STATIC:
                t, q = tr["transform"]["translation"], tr["transform"]["rotation"]
                found[key] = ((t["x"], t["y"], t["z"]), (q["x"], q["y"], q["z"], q["w"]))
        if found:
            with self.lock:
                self.static_found.update(found)
                self.builder.set_static({**rm.STATIC, **self.static_found})
                self.static_from_robot = len(self.static_found) == len(rm.STATIC)

    def on_cloud(self, msg, now):
        t = stamp_of(msg)
        delays = self.delays["lidar"]
        delays.append(now - t)
        if now - t > min(delays) + REPLAY_S:
            # the LiDAR topic keeps a history: on (re)subscribing the bridge first replays older sweeps
            self.counters["replayed"] += 1
            return
        skew = self.skew()
        if skew is not None and abs(skew) > CLOCK_SKEW_S:   # the two boards keep different clocks: line them up
            t -= skew
            self.clock_note = (f"The LiDAR's clock is {skew:+.1f} s from the leg odometry's: sweeps are paired with "
                               "the odometry by arrival time.")
        pose = self.odom.pose_at(t)
        if pose is None:
            oldest = self.odom.oldest()
            if oldest is None or t < oldest:        # from before the odometry started coming in (the replay)
                self.counters["replayed"] += 1
            else:
                self.counters["no_odometry"] += 1
                self.no_odom_at.append(now)
            return
        self.live_sweeps.add(now, 0)
        item = (t, cloud_xyz(msg), pose)
        try:
            self._q.put_nowait(item)
        except queue.Full:                          # still busy with an older sweep: the newest wins
            try:
                self._q.get_nowait()
                self.counters["dropped"] += 1
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(item)
            except queue.Full:
                pass

    # ---- processing (worker thread)

    def _work(self):
        while True:
            t, pts, (p, q) = self._q.get()
            try:
                self.process_sweep(t, pts, p, q)
            except Exception as exc:                # keep going; the page shows the last problem
                self.counters["last_error"] = f"{exc.__class__.__name__}: {exc}"[:200]

    def process_sweep(self, t, pts, p, q):
        t0 = time.perf_counter()
        with self.lock:
            scan = self.builder.build(t, pts, p, q, keep_cloud=self.writer is not None)
        if scan is not None:
            self.process_scan(scan)
        self.counters["ms"] = round((time.perf_counter() - t0) * 1000, 1)

    def process_scan(self, scan):
        """Run one level Scan through whatever is running (the tests feed scans here too)."""
        loc, locate = None, False
        with self.lock:
            self.counters["sweeps"] += 1
            self.last_sweep_at = time.time()
            pose = None
            if self.mode == "mapping" and self.mapper is not None:
                pose = self.mapper.add(scan)
                if self.writer is not None:
                    self.writer.add(scan)
            elif self.mode == "localizing" and self.localizer is not None:
                loc = self.localizer
                if self.pending_pose is not None:
                    loc.set_pose(self.pending_pose, scan.odom)
                    self.pending_pose = None
                locate, self.pending_locate = self.pending_locate, False
                if not locate:
                    pose = loc.add(scan)
            self.scan, self.scan_pose = scan, pose
        if locate:                                  # the whole-map search reads the map only: run it unlocked
            self.locate_result = {"state": "searching"}
            t0 = time.perf_counter()
            result = loc.locate(scan)
            result["seconds"] = round(time.perf_counter() - t0, 2)
            with self.lock:
                if self.localizer is loc:
                    if result.get("confident"):
                        loc.set_pose(result["pose"], scan.odom)
                    self.locate_result = dict(result, state="done")
                    self.scan, self.scan_pose = scan, loc.add(scan) if loc.pose is not None else None

    # ---- actions (web API)

    def start_mapping(self, name=""):
        name = clean_name(name) or time.strftime("map-%Y%m%d-%H%M%S")
        with self.lock:
            if self.mode != "idle":
                raise ValueError("Stop the current " + self.mode + " first")
            if (self.maps_dir / name).exists() or (self.sessions_dir / name).exists():
                raise ValueError(f'A map or recording called "{name}" already exists')
            self.writer = SessionWriter(self.sessions_dir / name,
                                        {"lidar_topic": self.lidar_topic, "band": vars(self.builder.band),
                                         "software": f"x2-onprem {__version__}"})
            self.mapper = Mapper()
            self.mode, self.run_name = "mapping", name
            self._lists = None
            return {"name": name}

    def stop_mapping(self, save=True):
        with self.lock:
            if self.mode != "mapping":
                raise ValueError("Mapping is not running")
            mapper, writer, name = self.mapper, self.writer, self.run_name
            self.mode, self.mapper, self.writer, self.run_name = "idle", None, None, None
            self.scan_pose, self._lists = None, None
        writer.close()
        if not save or writer.sweeps == 0:
            shutil.rmtree(writer.folder, ignore_errors=True)
        if not save:
            return {"saved": False, "name": name}
        if mapper.inserted == 0:
            return {"saved": False, "name": name, "reason": "No LiDAR sweep arrived while mapping - nothing to save"}
        info = mapper.summary()
        info.update(name=name, session=name, built="live")
        return {"saved": True, "name": name, "map": mapper.grid.save(self.maps_dir / name, info)}

    def start_localizing(self, name):
        name = clean_name(name)
        folder = self.maps_dir / name
        if not name or not (folder / "grid.npz").exists():
            raise ValueError(f'No saved map called "{name}"')
        loc = Localizer(OccupancyGrid.load(folder), name)
        with self.lock:
            if self.mode == "mapping":
                raise ValueError("Stop mapping first")
            self.localizer, self.mode = loc, "localizing"
            self.pending_pose, self.pending_locate, self.locate_result, self.scan_pose = None, False, None, None
        return {"map": name}

    def set_pose(self, x, y, yaw):
        with self.lock:
            if self.mode != "localizing":
                raise ValueError("Choose a map first")
            self.pending_pose = (float(x), float(y), float(yaw))
        return {"pending": True}

    def locate(self):
        with self.lock:
            if self.mode != "localizing":
                raise ValueError("Choose a map first")
            self.pending_locate, self.locate_result = True, {"state": "waiting for a sweep"}
        return {"pending": True}

    def stop_localizing(self):
        with self.lock:
            if self.mode != "localizing":
                raise ValueError("Not following the robot on a map")
            self.mode, self.localizer, self.scan_pose = "idle", None, None
            self.pending_pose, self.pending_locate, self.locate_result = None, False, None
        return {"stopped": True}

    def rebuild(self, session, map_name):
        session, map_name = clean_name(session), clean_name(map_name)
        folder = self.sessions_dir / session
        meta = session_info(folder) if session else None
        if meta is None:
            raise ValueError(f'No recording called "{session}"')
        if not map_name:
            raise ValueError("Give the new map a name")
        with self.lock:
            if (self.maps_dir / map_name).exists() or (map_name in self.jobs and self.jobs[map_name]["state"] == "running"):
                raise ValueError(f'A map called "{map_name}" already exists')
            if self.mode == "mapping" and self.run_name == session:
                raise ValueError("That recording is still being made")
            job = {"session": session, "map": map_name, "state": "running", "done": 0, "total": meta.get("sweeps", 0)}
            self.jobs[map_name] = job
        threading.Thread(target=self._rebuild, args=(folder, map_name, job), daemon=True).start()
        return dict(job)

    def _rebuild(self, folder, name, job):
        try:
            mapper = Mapper()
            for scan in read_session(folder, self.builder.band):
                mapper.add(scan)
                job["done"] += 1
            if mapper.inserted == 0:
                raise ValueError("the recording has no sweeps")
            info = mapper.summary()
            info.update(name=name, session=folder.name, built="from the recording")
            mapper.grid.save(self.maps_dir / name, info)
            job["state"] = "done"
        except Exception as exc:
            job["state"], job["error"] = "failed", str(exc)[:200]
        self._lists = None

    def close(self):
        """Program exit: a mapping run in progress keeps its recording (its map is not saved)."""
        with self.lock:
            writer, self.writer = self.writer, None
        if writer is not None:
            writer.close()

    # ---- what the page shows

    def lists(self):
        """Saved maps and recordings (re-read at most every 2 s)."""
        if self._lists is None or time.time() - self._lists_at > 2.0:
            maps = []
            for f in sorted(self.maps_dir.iterdir()) if self.maps_dir.exists() else []:
                if (f / "grid.npz").exists():
                    meta = {}
                    try:
                        meta = json.loads((f / "map.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                    maps.append({"name": f.name, "saved": meta.get("saved"), "size_m": meta.get("size_m"),
                                 "built": meta.get("built")})
            sessions = [s for s in (session_info(f) for f in sorted(self.sessions_dir.iterdir()) if f.is_dir()) if s]
            self._lists, self._lists_at = {"maps": maps, "sessions": sessions}, time.time()
        return self._lists

    def _map_grid(self):
        if self.mode == "mapping" and self.mapper is not None:
            return self.mapper.grid
        if self.mode == "localizing" and self.localizer is not None:
            return self.localizer.grid
        return None

    def map_key(self):
        g = self._map_grid()
        return f"{id(g)}:{g.version}" if g is not None else None

    def map_png(self):
        with self.lock:
            g = self._map_grid()
            if g is None:
                return None
            key = f"{id(g)}:{g.version}"
            if self._png_cache[0] == key:
                return self._png_cache[1]
            png, meta = g.png()
            meta["key"] = key
            self._png_cache = (key, (png, meta))
            return png, meta

    def state(self):
        b, now = self.bridge, time.time()
        with self.lock:
            st = {
                "version": __version__,
                "bridge": {"url": b.url, "status": b.status, "detail": b.detail, "topics": b.topics_seen,
                           "lidar_topic": self.lidar_topic, "lidar_hz": round(self.live_sweeps.rate(), 2),
                           "odom_hz": b.rate(rm.LEG_ODOM), "errors": dict(b.errors), "connects": b.connects,
                           "last_drop": b.last_drop},
                "frames": "read from the robot" if self.static_from_robot else "built-in values",
                "sensor_h": self.builder.sensor_h,
                "mode": self.mode, "name": self.run_name,
                "counters": dict(self.counters, no_odometry_recent=sum(1 for t in self.no_odom_at if now - t < 10.0)),
                "sweep_age": round(now - self.last_sweep_at, 1) if self.last_sweep_at else None,
                "clock_note": self.clock_note,
                "map_key": self.map_key(),
                "jobs": [dict(j) for j in self.jobs.values()],
            }
            if self.mapper is not None:
                m = self.mapper
                st["mapping"] = dict(m.summary(), name=self.run_name, score=m.score, inliers=m.inliers, changed=m.changed,
                                     recorded=self.writer.sweeps if self.writer else 0)
            if self.localizer is not None:
                lc = self.localizer
                st["localizing"] = {"map": lc.name, "status": lc.status, "score": lc.score, "inliers": lc.inliers,
                                    "changed": lc.changed,
                                    "pose": lc.pose, "placing": self.pending_pose is not None,
                                    "locate": self.locate_result}
        st.update(self.lists())
        return st

    def view(self):
        """The robot, its path and the newest sweep - on the map, or around the robot when nothing is running."""
        with self.lock:
            scan, pose, path, status = self.scan, self.scan_pose, [], self.mode
            if self.mode == "mapping" and self.mapper is not None:
                path, status = self.mapper.path, "mapping"
            elif self.mode == "localizing" and self.localizer is not None:
                path, status = self.localizer.path, self.localizer.status
                pose = self.localizer.pose
            path = _thin_path(path, VIEW_PATH)
        live = scan is not None and self.last_sweep_at is not None and time.time() - self.last_sweep_at < 3.0
        frame = "map"
        if self.mode == "idle":
            pose, frame = (0.0, 0.0, 0.0), "robot"
        pts = []
        if live and pose is not None:
            pts = np.round(to_world(pose, sample(scan.points, VIEW_POINTS)), 3).tolist()
        return {"pose": list(pose) if pose is not None else None, "status": status, "frame": frame, "path": path,
                "scan": pts}
