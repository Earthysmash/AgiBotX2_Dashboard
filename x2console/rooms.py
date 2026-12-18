"""Waypoints ("rooms"), tours and virtual walls, stored on the PC per map. Nothing is written to the robot."""
import json
import math
import threading
import time
from pathlib import Path


class _Store:
    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            self.data = {}                              # not there yet
        except ValueError:                              # damaged: kept aside, so the next save doesn't lose it
            self.data = {}
            try:
                path.replace(path.with_name(f"{path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"))
            except OSError:
                pass
        if not isinstance(self.data, dict):
            self.data = {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list(self, map_id):
        with self.lock:
            return json.loads(json.dumps(self.data.get(str(map_id), [])))


class Rooms(_Store):
    """Waypoints: {name, x, y, yaw} in map metres / radians. yaw = heading the robot takes on arrival."""

    def add(self, map_id, name, x, y, yaw=0.0):
        name = name.strip()
        if not name:
            raise ValueError("Waypoint name is empty")
        if len(name) > 40:
            raise ValueError("Waypoint name: at most 40 characters")
        with self.lock:
            rooms = self.data.setdefault(str(map_id), [])
            if any(r["name"] == name for r in rooms):
                raise ValueError(f"A waypoint named '{name}' already exists on this map")
            rooms.append({"name": name, "x": round(float(x), 3), "y": round(float(y), 3), "yaw": round(float(yaw), 4)})
            self._save()

    def update(self, map_id, old_name, name, x, y, yaw):
        name = name.strip()
        if not name:
            raise ValueError("Waypoint name is empty")
        with self.lock:
            rooms = self.data.get(str(map_id), [])
            if name != old_name and any(r["name"] == name for r in rooms):
                raise ValueError(f"A waypoint named '{name}' already exists on this map")
            for r in rooms:
                if r["name"] == old_name:
                    r.update(name=name, x=round(float(x), 3), y=round(float(y), 3), yaw=round(float(yaw), 4))
                    self._save()
                    return
        raise ValueError(f"No waypoint named '{old_name}'")

    def remove(self, map_id, name):
        with self.lock:
            rooms = self.data.get(str(map_id), [])
            self.data[str(map_id)] = [r for r in rooms if r["name"] != name]
            self._save()


class Routes(_Store):
    """Tours: {name, stops: [{waypoint, dwell}]} - the robot visits the waypoints in order, waiting `dwell` s at each."""

    def save(self, map_id, name, stops, old_name=None):
        name = name.strip()
        if not name:
            raise ValueError("Tour name is empty")
        clean = []
        for s in stops:
            wp = str(s.get("waypoint", "")).strip()
            if not wp:
                raise ValueError("Every stop needs a waypoint")
            clean.append({"waypoint": wp, "dwell": max(0.0, min(600.0, float(s.get("dwell") or 0)))})
        if not clean:
            raise ValueError("A tour needs at least one stop")
        with self.lock:
            routes = self.data.setdefault(str(map_id), [])
            if any(r["name"] == name and r["name"] != old_name for r in routes):
                raise ValueError(f"A tour named '{name}' already exists on this map")
            routes[:] = [r for r in routes if r["name"] != (old_name or name)]
            routes.append({"name": name, "stops": clean})
            self._save()

    def remove(self, map_id, name):
        with self.lock:
            self.data[str(map_id)] = [r for r in self.data.get(str(map_id), []) if r["name"] != name]
            self._save()

    def using(self, map_id, waypoint):
        """The tours of the map that stop at this waypoint."""
        with self.lock:
            return [r["name"] for r in self.data.get(str(map_id), []) if any(s["waypoint"] == waypoint for s in r["stops"])]

    def rename_waypoint(self, map_id, old, new):
        """A waypoint was renamed: its tours stop at the new name. -> how many stops changed."""
        n = 0
        with self.lock:
            for r in self.data.get(str(map_id), []):
                for s in r["stops"]:
                    if s["waypoint"] == old:
                        s["waypoint"], n = new, n + 1
            if n:
                self._save()
        return n


class Walls(_Store):
    """Virtual walls: {id, name, points: [[x, y], ...]} in map metres. Routes the console plans never cross them, a trip
    to a waypoint behind one is refused, and a trip is stopped when the robot's own route or position reaches one
    (navigator.py). Kept on this PC: the robot's navigation does not know them."""

    MAX_POINTS = 60

    @staticmethod
    def clean_points(points):
        try:
            pts = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in points]
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise ValueError("Virtual wall points must be [x, y] pairs in metres") from exc
        if not all(math.isfinite(v) and abs(v) < 10000 for p in pts for v in p):
            raise ValueError("Virtual wall points must be finite numbers")
        out = []
        for p in pts:                                   # drop repeated clicks on the same spot
            if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= 0.05:
                out.append(p)
        if len(out) < 2:
            raise ValueError("A virtual wall needs at least 2 points, 5 cm or more apart")
        if len(out) > Walls.MAX_POINTS:
            raise ValueError(f"A virtual wall can have at most {Walls.MAX_POINTS} corners")
        return out

    @staticmethod
    def _name(name, walls, skip_id=None):
        name = (name or "").strip()
        if len(name) > 40:
            raise ValueError("Virtual wall name: at most 40 characters")
        if not name:                                    # "Virtual wall 1", or the lowest number not in use
            used = {w["name"] for w in walls}
            n = 1
            while f"Virtual wall {n}" in used:
                n += 1
            name = f"Virtual wall {n}"
        if any(w["name"] == name and w["id"] != skip_id for w in walls):
            raise ValueError(f"A virtual wall named '{name}' already exists on this map")
        return name

    def add(self, map_id, points, name=""):
        pts = self.clean_points(points)
        with self.lock:
            walls = self.data.setdefault(str(map_id), [])
            wall = {"id": max((w["id"] for w in walls), default=0) + 1, "name": self._name(name, walls), "points": pts}
            walls.append(wall)
            self._save()
            return json.loads(json.dumps(wall))

    def rename(self, map_id, wall_id, name):
        with self.lock:
            walls = self.data.get(str(map_id), [])
            for w in walls:
                if w["id"] == int(wall_id):
                    if not (name or "").strip():
                        raise ValueError("Virtual wall name is empty")
                    w["name"] = self._name(name, walls, skip_id=w["id"])
                    self._save()
                    return w["name"]
        raise ValueError(f"No virtual wall {wall_id} on this map")

    def remove(self, map_id, wall_id):
        with self.lock:
            walls = self.data.get(str(map_id), [])
            keep = [w for w in walls if w["id"] != int(wall_id)]
            if len(keep) == len(walls):
                raise ValueError(f"No virtual wall {wall_id} on this map")
            self.data[str(map_id)] = keep
            self._save()
