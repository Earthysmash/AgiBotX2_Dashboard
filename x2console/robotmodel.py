"""The X2's robot model (URDF copied from the robot into data/robot_model) for the console's joint view: the joint
tree and forward kinematics - where every joint is for the robot's current joint angles. Pure Python, no robot access.

URDF conventions: joint origin = xyz + rpy (R = Rz(yaw) Ry(pitch) Rx(roll)) in the parent link frame; a revolute or
continuous joint turns about its axis by q, a prismatic one slides along it.
"""
import math
import xml.etree.ElementTree as ET
from pathlib import Path

SENSOR_WORDS = ("imu", "camera", "lidar", "laser", "rgbd", "stereo", "depth", "sensor", "_optical")
I3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def _vec(text, default=(0.0, 0.0, 0.0)):
    vals = [float(v) for v in (text or "").split()]
    return tuple(vals) if len(vals) == 3 else default


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _apply(r, v):
    return tuple(sum(r[i][k] * v[k] for k in range(3)) for i in range(3))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _rpy(r, p, y):
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    return ((cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
            (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
            (-sp, cp * sr, cp * cr))


def _axis_angle(axis, q):
    x, y, z = axis
    n = math.sqrt(x * x + y * y + z * z) or 1.0
    x, y, z = x / n, y / n, z / n
    c, s, t = math.cos(q), math.sin(q), 1 - math.cos(q)
    return ((t * x * x + c, t * x * y - s * z, t * x * z + s * y),
            (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
            (t * x * z - s * y, t * y * z + s * x, t * z * z + c))


class Model:
    def __init__(self, urdf_text):
        root = ET.fromstring(urdf_text)
        self.name = root.get("name") or "robot"
        links = [l.get("name") for l in root.findall("link")]
        self.joints = []
        for j in root.findall("joint"):
            o, a, lim = j.find("origin"), j.find("axis"), j.find("limit")
            self.joints.append({
                "name": j.get("name"), "type": j.get("type", "fixed"),
                "parent": j.find("parent").get("link"), "child": j.find("child").get("link"),
                "xyz": _vec(o.get("xyz") if o is not None else None),
                "rpy": _vec(o.get("rpy") if o is not None else None),
                "axis": _vec(a.get("xyz") if a is not None else None, (1.0, 0.0, 0.0)),
                "lower": float(lim.get("lower", "nan")) if lim is not None else None,
                "upper": float(lim.get("upper", "nan")) if lim is not None else None,
            })
        children = {j["child"] for j in self.joints}
        roots = [l for l in links if l not in children]
        if not roots:
            raise ValueError("The URDF has no root link")
        self.root = roots[0]
        self.by_parent = {}
        for j in self.joints:
            self.by_parent.setdefault(j["parent"], []).append(j)
        self.moving = [j["name"] for j in self.joints if j["type"] in ("revolute", "continuous", "prismatic")]

    def pose(self, q):
        """Positions (metres, root link frame) for joint values q {joint name: rad or m}.
        Returns {"joints": {name: {"xyz", "parent", "child", "type", "moving"}}, "links": {name: xyz},
        "bones": [(from xyz, to xyz, joint name)]} - sensor frames left out of the bones."""
        frames = {self.root: (I3, (0.0, 0.0, 0.0))}
        joints, bones, stack = {}, [], [self.root]
        while stack:
            link = stack.pop()
            r, t = frames[link]
            for j in self.by_parent.get(link, []):
                rj, tj = _mul(r, _rpy(*j["rpy"])), _add(t, _apply(r, j["xyz"]))
                v = float(q.get(j["name"], 0.0) or 0.0)
                if j["type"] in ("revolute", "continuous"):
                    rc, tc = _mul(rj, _axis_angle(j["axis"], v)), tj
                elif j["type"] == "prismatic":
                    rc, tc = rj, _add(tj, _apply(rj, tuple(a * v for a in j["axis"])))
                else:
                    rc, tc = rj, tj
                frames[j["child"]] = (rc, tc)
                moving = j["name"] in self.moving
                joints[j["name"]] = {"xyz": tj, "parent": j["parent"], "child": j["child"], "type": j["type"], "moving": moving}
                if not any(w in j["child"].lower() for w in SENSOR_WORDS):
                    bones.append((t, tj, j["name"]))
                stack.append(j["child"])
        return {"joints": joints, "links": {k: v[1] for k, v in frames.items()}, "bones": bones}


_cache = {}


def load(folder: Path, preferred=("x2_ultra.urdf",)):
    """The first URDF found in data/robot_model (x2_ultra.urdf preferred), parsed once per file change; None if none."""
    folder = Path(folder)
    files = sorted(folder.rglob("*.urdf")) if folder.exists() else []
    if not files:
        return None
    pick = next((f for name in preferred for f in files if f.name == name), files[0])
    key = (str(pick), pick.stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        _cache[key] = (pick, Model(pick.read_text(encoding="utf-8", errors="replace")))
    return _cache[key]
