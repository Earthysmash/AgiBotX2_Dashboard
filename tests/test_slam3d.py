"""Offline test of the Dashboard's 3D view (slam3d.py and its part of bridge.py) - no robot:
- PointCloud2 decoding (any layout), the LiDAR -> torso -> map transform, the floor estimate;
- what the view shows with no data, the LiDAR alone, a SLAM pose, the SLAM's 3D map;
- the routes on the real app (not hidden by the web UI's catch-all);
- the bridge subscribes to the SLAM's 3D map (/reloc/map_cloud) only while the view asks, decodes the latched
  message a fake Foxglove server sends on subscribe, and lets go after MAP3D_HOLD.
Run: .venv\\Scripts\\python.exe tests\\test_slam3d.py"""
import asyncio
import json
import math
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402
import uvicorn  # noqa: E402
import websockets  # noqa: E402

from x2console import cdr, config, rooms  # noqa: E402
from x2console.aimdk import ActivityLog, AimDK  # noqa: E402
from x2console.bridge import MAP_CLOUD, TORSO_LIDAR, BridgeState, _rot, run_bridge  # noqa: E402
from x2console.live import LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402
from x2console.slam3d import TORSO_H, Slam3D, cloud_array, floor_of, sweep_points  # noqa: E402

RESULTS = []
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def cloud_msg(pts, *, dtype="<f4", step=16, extra=b"", height=1, row_pad=0, frame="map", stamp=(5, 7)):
    """A PointCloud2 as the bridge decodes it: x y z (+ zero padding / other fields) per point."""
    size = np.dtype(dtype).itemsize
    width = len(pts) // height
    rows = []
    for r in range(height):
        row = bytearray()
        for p in pts[r * width:(r + 1) * width]:
            rec = np.asarray(p, dtype=dtype).tobytes()
            row += rec + bytes(step - len(rec))
        rows.append(bytes(row) + bytes(row_pad))
    return {"header": {"stamp": {"sec": stamp[0], "nanosec": stamp[1]}, "frame_id": frame},
            "height": height, "width": width, "is_bigendian": dtype.startswith(">"), "point_step": step,
            "row_step": width * step + row_pad, "data": b"".join(rows) + extra, "is_dense": True,
            "fields": [{"name": k, "offset": i * size, "datatype": 7 if size == 4 else 8, "count": 1} for i, k in enumerate("xyz")]
            + [{"name": "intensity", "offset": 3 * size, "datatype": 7, "count": 1}] * (step >= 4 * size)}


# ------------------------------------------------------------------ decoding
pts = [(1.0, 2.0, 3.0), (-4.5, 0.25, 1.5), (10.0, -3.0, 0.0), (0.5, 0.5, 2.4)]
a = cloud_array(cloud_msg(pts))
check("PointCloud2 float32 (with an intensity field) decodes exactly", a.shape == (4, 3) and np.allclose(a, pts), str(a.tolist()))
b = cloud_array(cloud_msg(pts, dtype=">f8", step=32))
check("float64, big-endian decodes too", b.shape == (4, 3) and np.allclose(b, pts), str(b.dtype))
c = cloud_array(cloud_msg(pts, height=2, row_pad=8))
check("padded rows (organized cloud) decode", c.shape == (4, 3) and np.allclose(c, pts), str(c.tolist()))
bad = cloud_msg(pts[:2] + [(float("nan"), 1.0, 1.0), (math.inf, 0.0, 0.0)])
check("NaN / inf points are dropped", len(cloud_array(bad)) == 2)
nz = cloud_msg(pts)
nz["fields"] = [f for f in nz["fields"] if f["name"] != "z"]
check("a cloud without z gives no points (no crash)", len(cloud_array(nz)) == 0)
cut = cloud_msg(pts)
cut["data"] = cut["data"][:-5]
check("a cut-off message keeps the whole points it has", len(cloud_array(cut)) == 3)
big = cloud_array(cloud_msg([(i * 0.01, 0.0, 1.0) for i in range(1000)]), max_points=100)
check("a big cloud is thinned evenly, ends kept", len(big) == 100 and big[0, 0] == 0.0 and abs(big[-1, 0] - 9.99) < 1e-5)

# ------------------------------------------------------------------ LiDAR -> torso -> map
rng = np.random.default_rng(1)
raw = rng.uniform(-5, 5, (50, 3))
t, q = TORSO_LIDAR
ref = np.array([[a + b for a, b in zip(_rot(q, p), t)] for p in raw])
check("LiDAR -> torso matches the bridge's 2D path (bridge._rot)", np.allclose(sweep_points(raw), ref, atol=1e-5))
check("a point 2 m ahead of the LiDAR is 2.1 m ahead of the torso, 0.18 m up",
      np.allclose(sweep_points([(2.0, 0.0, 0.0)])[0], (2.103, 0.0, 0.182), atol=1e-4), str(sweep_points([(2.0, 0.0, 0.0)])[0]))
yaw = math.pi / 2
pose = {"x": 1.0, "y": 2.0, "z": 0.78, "q": (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2)), "at": 0.0}
m = sweep_points([(2.0, 0.0, 0.0)], pose)[0]
check("with the SLAM pose (facing +y) it lands at the right map point", np.allclose(m, (1.0, 4.103, 0.962), atol=1e-4), str(m))

# A chest-LiDAR sweep in its own frame: floor 0.96 m below the LiDAR ahead, a wall 4 m ahead (the LiDAR is rolled -90°:
# LiDAR (x, y, z) = torso (x, -z, y) before the mounting offset)
floor_t = [(x, y, -TORSO_H) for x in np.linspace(1.0, 4.0, 40) for y in np.linspace(-1.0, 1.0, 8)]
wall_t = [(4.0, y, z) for y in np.linspace(-2, 2, 30) for z in np.linspace(-0.6, 1.4, 20)]


def to_lidar(torso_pts):
    p = np.asarray(torso_pts) - np.asarray(t)
    return np.column_stack((p[:, 0], -p[:, 2], p[:, 1]))     # inverse of the -90° roll


sweep = to_lidar(floor_t + wall_t)
check("the made-up sweep goes back to where it was made", np.allclose(sweep_points(sweep), floor_t + wall_t, atol=1e-5))
f = floor_of(sweep_points(sweep)[:, 2])
check("floor found 0.78 m below the torso", abs(f + TORSO_H) < 0.01, f"{f:.3f}")

# ------------------------------------------------------------------ what the view shows
bs = BridgeState()
v = Slam3D(bs)
now = time.time()
s0 = v.state(now)
check("nothing yet: around the robot, no map, no sweep", s0["frame"] == "robot" and s0["map"] is None and s0["sweep"] is None
      and s0["floor"] is None and s0["slam"] is False, str(s0))
check("asking keeps the 3D map subscribed for 30 s", abs(bs.map3d_wanted_until - (now + 30)) < 1e-6)
bs.lidar = ([tuple(p) for p in sweep], now, "lidar_chest_front")
s1 = v.state(now)
pts1, fr1, _ = v.sweep(now)
check("LiDAR only (no SLAM: licence refused): the sweep around the robot", s1["frame"] == "robot" and fr1 == "robot"
      and s1["sweep"]["points"] == len(sweep) and s1["pose"] == {"x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}, str(s1))
check("... with the floor under it", abs(s1["floor"] + TORSO_H) < 0.01, str(s1["floor"]))
sp = dict(pose, yaw=yaw, frame="map", at=now)
bs.slam_pose, bs.lidar_pose = sp, sp
bs.lidar = (bs.lidar[0], now + 0.5, "lidar_chest_front")
s2 = v.state(now + 0.5)
pts2, fr2, _ = v.sweep(now + 0.5)
check("with the SLAM pose: the sweep is in the map frame", s2["frame"] == "map" and fr2 == "map" and s2["slam"]
      and s2["pose"]["x"] == 1.0 and abs(s2["pose"]["yaw"] - yaw) < 1e-3, str(s2["pose"]))
check("... the floor is in the map frame too (pose z - torso height)", abs(s2["floor"] - (0.78 - TORSO_H)) < 0.01, str(s2["floor"]))
check("... and the wall 4 m ahead of the torso is at map y = 2 + 4", abs(float(np.median(pts2[pts2[:, 2] > 0.3][:, 1])) - 6.0) < 0.01)
box = np.array([(x, y, z) for x in np.linspace(-3, 8, 45) for y in (-1.0, 8.0) for z in np.linspace(0, 2.4, 9)], np.float32)
bs.map_cloud, bs.map_offered = {"points": box, "frame": "map", "key": "5.000000007:810:1", "at": now}, True
s3 = v.state(now + 1.0)
check("the SLAM's 3D map is announced with its size and frame", s3["map"] and s3["map"]["points"] == len(box)
      and s3["map"]["frame"] == "map" and s3["map_offered"], str(s3["map"]))
bs.slam_pose = dict(sp, at=now - 60)                                   # the SLAM stopped localizing
bs.lidar_pose = None
bs.lidar = (bs.lidar[0], now + 2.0, "lidar_chest_front")
s4 = v.state(now + 2.0)
check("map but no SLAM pose: the map stays, the robot and the unplaced sweep are not drawn on it",
      s4["frame"] == "map" and s4["pose"] is None and s4["sweep"] is None and s4["map"] is not None, str(s4))
check("... the floor then comes from the map itself", s4["floor"] is not None and abs(s4["floor"]) < 0.05, str(s4["floor"]))

# ------------------------------------------------------------------ routes on the real app
tmp = Path(tempfile.mkdtemp())
cfg = dict(config.DEFAULTS, api_host="127.0.0.1", map_port=9, pnc_port=9, loc_state="127.0.0.1:9",
           mqtt="127.0.0.1:9", bridge_url="", read_only=False)
config.DATA_DIR, config.CONFIG_PATH = tmp, tmp / "config.json"
log = ActivityLog(tmp / "activity.log")
api = AimDK(cfg, log)
robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(tmp / "rooms.json"))


class NoAsr:
    def info(self):
        return {"installed": False, "model": "", "downloaded": False, "loaded": False, "state": "off", "error": "", "device": ""}


from x2console.server import create_app  # noqa: E402

app = create_app(cfg, api, robot, log, background=False, asr=NoAsr())
with socket.socket() as sk:
    sk.bind(("127.0.0.1", 0))
    port = sk.getsockname()[1]
srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=srv.run, daemon=True).start()
for _ in range(100):
    if srv.started:
        break
    time.sleep(0.05)


def get(path):
    try:
        with NO_PROXY.open(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


code, _, body = get("/api/slam3d")
st = json.loads(body) if code == 200 else {}
check("GET /api/slam3d answers (not the web UI's catch-all)", code == 200 and st.get("frame") == "robot", f"{code} {body[:80]!r}")
check("no 3D map yet: map.bin is 404", get("/api/slam3d/map.bin")[0] == 404)
robot.bridge.map_cloud = {"points": box, "frame": "map", "key": "k1", "at": time.time()}
code, hdr, body = get("/api/slam3d/map.bin")
got = np.frombuffer(body, "<f4").reshape(-1, 3) if code == 200 else None
check("map.bin: the 3D map as float32 x y z", code == 200 and got is not None and np.array_equal(got, box)
      and hdr.get("x-key", hdr.get("X-Key")) == "k1", f"{code} {len(body)} bytes")
robot.bridge.lidar = ([tuple(p) for p in sweep], time.time(), "lidar_chest_front")
code, hdr, body = get("/api/slam3d/scan.bin")
check("scan.bin: the newest sweep (around the robot without a SLAM pose)", code == 200 and len(body) == 12 * len(sweep)
      and hdr.get("x-frame", hdr.get("X-Frame")) == "robot", f"{code} {hdr.get('x-frame')}")
check("asking the route keeps the 3D map wanted", robot.bridge.map3d_wanted_until > time.time() + 25)
srv.should_exit = True

# ------------------------------------------------------------------ the bridge: subscribe while wanted, decode, let go
PC2 = """std_msgs/Header header
uint32 height
uint32 width
PointField[] fields
bool    is_bigendian
uint32  point_step
uint32  row_step
uint8[] data
bool is_dense

================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id

================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec

================================================================================
MSG: sensor_msgs/PointField
uint8 INT8    = 1
uint8 UINT8   = 2
uint8 INT16   = 3
uint8 UINT16  = 4
uint8 INT32   = 5
uint8 UINT32  = 6
uint8 FLOAT32 = 7
uint8 FLOAT64 = 8
string name
uint32 offset
uint8  datatype
uint32 count"""
payload = cdr.compile_encoder("sensor_msgs/msg/PointCloud2", PC2)(cloud_msg([tuple(p) for p in box], frame="map", stamp=(1797, 42)))
log_ops = {"subscribe": [], "unsubscribe": [], "sent": 0}


async def fake_bridge(ws):
    """Offers the SLAM's 3D map; like a latched topic, sends it once to each new subscription."""
    await ws.send(json.dumps({"op": "serverInfo", "name": "fake", "capabilities": []}))
    await ws.send(json.dumps({"op": "advertise", "channels": [
        {"id": 7, "topic": MAP_CLOUD, "encoding": "cdr", "schemaName": "sensor_msgs/msg/PointCloud2", "schema": PC2,
         "schemaEncoding": "ros2msg"}]}))
    try:
        async for msg in ws:
            d = json.loads(msg)
            if d["op"] == "subscribe":
                for s in d["subscriptions"]:
                    log_ops["subscribe"].append(s["channelId"])
                    await ws.send(bytes([1]) + struct.pack("<IQ", s["id"], time.time_ns()) + payload)
                    log_ops["sent"] += 1
            elif d["op"] == "unsubscribe":
                log_ops["unsubscribe"] += d["subscriptionIds"]
    except websockets.ConnectionClosed:
        pass


async def bridge_main():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        bport = sk.getsockname()[1]
    state = BridgeState()
    async with websockets.serve(fake_bridge, "127.0.0.1", bport, subprotocols=["foxglove.websocket.v1"], max_size=None):
        client = asyncio.create_task(run_bridge(state, lambda: f"ws://127.0.0.1:{bport}"))
        await asyncio.sleep(1.5)
        check("the bridge sees the 3D map offered, but nobody asked: not subscribed", state.map_offered
              and not log_ops["subscribe"] and state.map_cloud is None, str(log_ops))
        state.map3d_wanted_until = time.time() + 1.5                    # the 3D view is open (short hold for the test)
        end = time.time() + 3
        while state.map_cloud is None and time.time() < end:
            await asyncio.sleep(0.05)
        mc = state.map_cloud
        check("the view asks: subscribed once, the latched 3D map arrives and decodes",
              log_ops["subscribe"] == [7] and mc is not None and np.allclose(mc["points"], box) and mc["frame"] == "map",
              f"{log_ops} {None if mc is None else mc['points'].shape}")
        check("... with a key from its stamp and size", mc is not None and mc["key"].startswith(f"1797.000000042:{len(box)}:"),
              None if mc is None else mc["key"])
        await asyncio.sleep(2.5)
        check("the view closed: unsubscribed once (no churn), the map is kept", len(log_ops["unsubscribe"]) == 1
              and state.map_cloud is mc and log_ops["subscribe"] == [7], str(log_ops))
        client.cancel()
        try:
            await client
        except asyncio.CancelledError:
            pass


asyncio.run(bridge_main())

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
