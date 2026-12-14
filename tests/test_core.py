"""Offline tests for the console core (no robot needed). Run: .venv\\Scripts\\python.exe tests\\test_core.py"""
import io
import math
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import aimdk, cdr, live, mapview, rooms  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


# ---------------------------------------------------------------- CDR decoder
class W:
    def __init__(self): self.b = bytearray()
    def align(self, n):
        while len(self.b) % n: self.b.append(0)
    def u8(self, v): self.b.append(v & 255)
    def u32(self, v): self.align(4); self.b += struct.pack("<I", v)
    def i32(self, v): self.align(4); self.b += struct.pack("<i", v)
    def f32(self, v): self.align(4); self.b += struct.pack("<f", v)
    def f64(self, v): self.align(8); self.b += struct.pack("<d", v)
    def s(self, t): e = t.encode(); self.u32(len(e) + 1); self.b += e + b"\0"
    def frame(self): return bytes([1, 7, 0, 0, 0] + [0] * 8 + [0, 1, 0, 0]) + bytes(self.b)


HDR = """================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec"""
PC = """std_msgs/Header header
uint32 height
uint32 width
PointField[] fields
bool is_bigendian
uint32 point_step
uint32 row_step
uint8[] data
bool is_dense
""" + HDR + """
================================================================================
MSG: sensor_msgs/PointField
uint8 FLOAT32 = 7
string name
uint32 offset
uint8  datatype
uint32 count"""
w = W(); w.i32(17); w.u32(5); w.s("lidar_chest_front"); w.u32(1); w.u32(2); w.u32(3)
for n, o in (("x", 0), ("y", 4), ("z", 8)):
    w.s(n); w.u32(o); w.u8(7); w.u32(1)
w.u8(0); w.u32(12); w.u32(24)
pts = struct.pack("<6f", 1.5, -2, 0.25, 3, 4, -1); w.u32(len(pts)); w.b += pts; w.u8(1)
m = cdr.compile("sensor_msgs/msg/PointCloud2", PC)(w.frame(), 13)
check("cdr pointcloud header", m["header"]["frame_id"] == "lidar_chest_front" and m["header"]["stamp"]["sec"] == 17)
check("cdr pointcloud fields", [f["name"] for f in m["fields"]] == ["x", "y", "z"] and m["point_step"] == 12)
from x2console.bridge import cloud_points  # noqa: E402
check("cdr pointcloud points", cloud_points(m) == [(1.5, -2.0, 0.25), (3.0, 4.0, -1.0)])

CI = "std_msgs/Header header\nstring format\nuint8[] data\n" + HDR
w = W(); w.i32(1); w.u32(2); w.s("cam"); w.s("jpeg"); jpg = b"\xff\xd8\xff\xe0fakejpeg"; w.u32(len(jpg)); w.b += jpg
m = cdr.compile("sensor_msgs/msg/CompressedImage", CI)(w.frame(), 13)
check("cdr compressed image", m["format"] == "jpeg" and m["data"] == jpg)

ODOM = """std_msgs/Header header
string child_frame_id
geometry_msgs/PoseWithCovariance pose
""" + HDR + """
================================================================================
MSG: geometry_msgs/PoseWithCovariance
Pose pose
float64[36] covariance
================================================================================
MSG: geometry_msgs/Pose
Point position
Quaternion orientation
================================================================================
MSG: geometry_msgs/Point
float64 x
float64 y
float64 z
================================================================================
MSG: geometry_msgs/Quaternion
float64 x 0
float64 y 0
float64 z 0
float64 w 1"""
w = W(); w.i32(1); w.u32(2); w.s("map"); w.s("torso_link")
for v in (1.25, -3.5, 0.75, 0, 0, 0.7071, 0.7071): w.f64(v)
for i in range(36): w.f64(9.5 if i == 35 else 0)
m = cdr.compile("nav_msgs/msg/Odometry", ODOM)(w.frame(), 13)
check("cdr float64 alignment + fixed array", m["pose"]["pose"]["position"]["x"] == 1.25 and m["pose"]["covariance"][35] == 9.5)
for bad, enc in (("Unknown thing", "ros2msg"), ("int32 a", "ros2idl")):
    try:
        cdr.compile("x/msg/Y", bad, enc); check(f"cdr rejects {enc} '{bad}'", False)
    except ValueError:
        check(f"cdr rejects {enc} '{bad}'", True)

# ------------------------------------------------- MQTT decoding (real samples)
samples = []   # in capture order: the mode sample comes first, then a 5G-status sample on the same channel
for path in (ROOT.parent / "inspect" / "mqtt-samples.txt", ROOT.parent / "inspect" / "mqtt-mapping-capture.txt"):
    if path.exists():
        for block in path.read_text(encoding="utf-8").split("## ")[1:]:
            topic, hx = block.strip().split("\n", 1)
            samples.append((topic, bytes.fromhex(hx.strip())))
st = live.LiveState()
for topic, payload in samples:
    st.apply(*live.decode_message(topic, payload))
snap = st.snapshot()
if samples:
    check("mqtt robot mode", snap["mode"] == "STAND_DEFAULT", snap["mode"])
    check("mqtt battery", snap["battery"] is not None and 0 <= snap["battery"] <= 100, str(snap["battery"]))
    check("mqtt task state", "slam_state" in snap["task"] and "loc_map_id" in snap["task"])
    rt = snap["realtime"]
    if rt:
        check("realtime map png", rt["png"][:8] == b"\x89PNG\r\n\x1a\n")
        check("realtime map info", rt["res"] == 20 and rt["w"] > 0 and rt["h"] > 0, f"{rt['w']}x{rt['h']} origin {rt['ox']},{rt['oy']}")
        check("realtime robot pose", rt["robot"] is not None and len(rt["path"]) > 1, f"robot {rt['robot']} path {len(rt['path'])}")
        img = mapview.recolor(rt["png"])
        colors = {c for _, c in img.getcolors(10)} if img.getcolors(10) else set()
        check("recolor uses the 3-colour palette", colors <= {mapview.UNKNOWN, mapview.FREE, mapview.WALL}, str(colors))
        svg = mapview.overlay({"w": rt["w"], "h": rt["h"], "res": rt["res"], "ox": rt["ox"], "oy": rt["oy"]},
                              robot=rt["robot"], path=rt["path"], points=rt["points"],
                              rooms=[{"name": "Lobby <1>", "x": 1, "y": 2, "yaw": 0}])
        check("overlay svg escapes names", "Lobby &lt;1>" in svg and svg.count("<circle") >= 3)
else:
    print("SKIP mqtt samples (inspect/ captures not found)")

# ------------------------------------------------------------ coordinates
meta = {"res": 20.0, "ox": 200.0, "oy": 732.0, "w": 649, "h": 1091}
u, v = mapview.m_to_px(5.35, 6.65, meta)
x, y = mapview.px_to_m(u, v, meta)
check("pixel <-> metre round trip", math.isclose(x, 5.35) and math.isclose(y, 6.65), f"({u}, {v})")
check("origin maps to 0,0", mapview.px_to_m(200, 732, meta) == (0.0, 0.0))
check("lidar image renders", mapview.lidar_image([(1, 0, 0), (0, 1, 1)]).size == (420, 420))

# ----------------------------------------------------------------- rooms
with tempfile.TemporaryDirectory() as tmp:
    r = rooms.Rooms(Path(tmp) / "rooms.json")
    r.add("123", "Meeting A", 1.234567, -2, 0.5)
    try:
        r.add("123", "Meeting A", 0, 0); check("rooms reject duplicate", False)
    except ValueError:
        check("rooms reject duplicate", True)
    r2 = rooms.Rooms(Path(tmp) / "rooms.json")
    check("rooms persist", r2.list("123") == [{"name": "Meeting A", "x": 1.235, "y": -2.0, "yaw": 0.5}])
    r2.remove("123", "Meeting A")
    check("rooms remove", rooms.Rooms(Path(tmp) / "rooms.json").list("123") == [])

# ---------------------------------------------------- API safety (no network)
cfg = {"api_host": "127.0.0.1", "map_port": 9, "pnc_port": 9, "loc_state": "127.0.0.1:9", "read_only": False}
api = aimdk.AimDK(cfg, aimdk.ActivityLog())
for desc, fn in (("unknown method refused", lambda: api.call("MappingService", "DeleteMap")),
                 ("motion refused", lambda: api.call("McMotionService", "JointMove")),
                 ("control needs confirmation", lambda: api.call("PncService", "PlanningNaviToPose2D", {}))):
    try:
        fn(); check(desc, False)
    except aimdk.RpcError as exc:
        check(desc, "not allowed" in str(exc) or "confirmation" in str(exc), str(exc))
cfg["read_only"] = True
try:
    api.start_mapping(confirmed=True); check("read-only blocks control", False)
except aimdk.RpcError as exc:
    check("read-only blocks control", "Read-only" in str(exc))

# the MQTT client follows Settings (LAN cable <-> robot Wi-Fi) without a restart
addr = {"mqtt": "10.0.1.40:1883"}
lc = live.LiveClient(live.LiveState(), lambda: addr["mqtt"])
check("MQTT client reads the LAN address", lc._hostport() == ("10.0.1.40", 1883))
addr["mqtt"] = "192.168.88.88:1883"
check("MQTT client follows a changed address", lc._hostport() == ("192.168.88.88", 1883))
check("a fixed address still works", live.LiveClient(live.LiveState(), "10.0.1.40:1883")._hostport() == ("10.0.1.40", 1883))

# ---------------------------------------------------- the robot's pose and localization heartbeat over MQTT (real samples
# captured 2026-12-14 while the robot stood at (-0.21, 0.40) facing 60 deg, per its navigation log)
HDR = "02706201180061696d72742d73657269616c697a6174696f6e5f747970650200706"
POSE = bytes.fromhex(HDR + "20a071892f48b98a73412430a1b09223d7e374c59c6bf1116985c1d638bda3f19b0e17de7fce18cbf122409c71b3996b5"
                     "d294bf113de88ea2e44d9c3f196b71dced19efdf3f217ede8fb1c8b5eb3f1a110a0608c40110bf0111fe90fe0759baf03f2"
                     "0a6b2dcd3a534")
LOCST = bytes.fromhex(HDR + "20802")
ls = live.LiveState()
for topic, payload in (("/channel/%2Floc_tele%2Fcurrent_pose/pb%3Aaimdk.protocol.PubCurrentPose", POSE),
                       ("/channel/%2Fheartbeat%2Floc_state/pb%3Aaimdk.protocol.LocStatusHeartBeat", LOCST)):
    ls.apply(*live.decode_message(topic, payload))
rp = ls.snapshot()["robot_pose"]
check("robot pose decoded from /loc_tele/current_pose", rp and abs(rp["x"] + 0.175) < 0.01 and abs(rp["y"] - 0.415) < 0.01
      and abs(math.degrees(rp["yaw"]) - 59.9) < 0.5, str(rp))
check("localization heartbeat decoded (2 while localized)", ls.snapshot()["loc_state"] == 2, str(ls.snapshot()["loc_state"]))
check("a pose message without a usable orientation is ignored", live.parse_current_pose({"2": {"1": {"1": 1.0}}}) is None)

# ---------------------------------------------------- CDR encoder (service requests) mirrors the decoder
SCHEMA = """MessageHeader header
string text
uint8 mode
float64[] values
int16[3] fixed
Item[] items
uint8 MODE_ONCE=1
================================================================================
MSG: pkg/MessageHeader
builtin_interfaces/Time stamp
================================================================================
MSG: pkg/Item
string name
bool on
"""
value = {"header": {"stamp": {"sec": 5, "nanosec": 7}}, "text": "สวัสดี", "mode": 2, "values": [1.5, -2.0],
         "fixed": [1, 2, 3], "items": [{"name": "a", "on": True}, {"name": "bc", "on": False}]}
blob = cdr.compile_encoder("pkg/Thing", SCHEMA)(value)
check("CDR encoder round-trips through the decoder (strings, arrays, nested, constants skipped)",
      cdr.compile("pkg/Thing", SCHEMA)(blob) == value, str(cdr.compile("pkg/Thing", SCHEMA)(blob)))
check("missing fields are sent as zero / empty", cdr.compile("pkg/Thing", SCHEMA)(cdr.compile_encoder("pkg/Thing", SCHEMA)({}))
      == {"header": {"stamp": {"sec": 0, "nanosec": 0}}, "text": "", "mode": 0, "values": [], "fixed": [0, 0, 0], "items": []})

# ---------------------------------------------------- robot model (URDF) forward kinematics for the joint figure
from x2console import robotmodel  # noqa: E402

TURDF = """<robot name="t">
  <link name="base"/><link name="a"/><link name="b"/><link name="imu_link"/>
  <joint name="j1" type="revolute"><parent link="base"/><child link="a"/><origin xyz="0 0 1" rpy="0 0 0"/>
    <axis xyz="0 0 1"/><limit lower="-1" upper="1" effort="1" velocity="1"/></joint>
  <joint name="j2" type="revolute"><parent link="a"/><child link="b"/><origin xyz="1 0 0" rpy="0 0 0"/><axis xyz="0 1 0"/></joint>
  <joint name="imu" type="fixed"><parent link="base"/><child link="imu_link"/><origin xyz="0 0 0.5"/></joint>
</robot>"""
mdl = robotmodel.Model(TURDF)
pz = mdl.pose({})
p90 = mdl.pose({"j1": math.pi / 2})
near = lambda a, b: all(abs(x - y) < 1e-9 for x, y in zip(a, b))  # noqa: E731
check("URDF: root link and the moving joints found", mdl.root == "base" and mdl.moving == ["j1", "j2"], f"{mdl.root} {mdl.moving}")
check("forward kinematics at zero", near(pz["joints"]["j1"]["xyz"], (0, 0, 1)) and near(pz["joints"]["j2"]["xyz"], (1, 0, 1)),
      str(pz["joints"]))
check("turning j1 by 90 deg about z moves j2 from +x to +y", near(p90["joints"]["j2"]["xyz"], (0, 1, 1)), str(p90["joints"]["j2"]))
check("sensor frames are left out of the drawn bones", [n for _, _, n in pz["bones"]] == ["j1", "j2"] or
      sorted(n for _, _, n in pz["bones"]) == ["j1", "j2"], str([n for _, _, n in pz["bones"]]))

# ---------------------------------------------------- map views are cropped to the explored area (+ margin)
from PIL import Image, ImageDraw  # noqa: E402

cimg = Image.new("L", (100, 80), 255)                         # unknown everywhere ...
ImageDraw.Draw(cimg).rectangle([30, 20, 50, 40], fill=229)    # ... but a small explored room
cbuf = io.BytesIO()
cimg.save(cbuf, format="PNG")
box = mapview.content_box(cbuf.getvalue(), 5)
check("content box = explored area + margin", box == (25, 15, 56, 46), str(box))
check("an unexplored map is shown whole", mapview.content_box(
    (lambda b: (Image.new("L", (40, 30), 255).save(b, format="PNG"), b.getvalue())[1])(io.BytesIO()), 5) == (0, 0, 40, 30))
fmeta = {"w": 100, "h": 80, "res": 20.0, "ox": 40.0, "oy": 30.0}
cm = mapview.fit_meta(fmeta, box)
u, v = mapview.m_to_px(0.5, -0.25, fmeta)
cu, cv = mapview.m_to_px(0.5, -0.25, cm)
check("the cropped view keeps every point's metres (pixels shift by the crop corner)",
      (cu, cv) == (u - 25, v - 15) and cm["w"] == 31 and cm["h"] == 31 and cm["crop"] == [25, 15, 56, 46], f"{(u, v)} {(cu, cv)} {cm}")

# ---------------------------------------------------- goals: the X2's navigation takes them without answering
# (robot log 2026-12-09 20:19:27: "disable rpc, send pnc task response msg directly"), so the console names the task
import http.server  # noqa: E402
import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402


class FakePnc(http.server.BaseHTTPRequestHandler):
    got, reply = [], None

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        FakePnc.got.append((self.path, body))
        if FakePnc.reply is None:
            time.sleep(2)                                   # the X2: no answer at all
            return
        out = json.dumps(FakePnc.reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePnc)
threading.Thread(target=srv.serve_forever, daemon=True).start()
log = aimdk.ActivityLog()
napi = aimdk.AimDK({"api_host": "127.0.0.1", "map_port": 9, "pnc_port": srv.server_address[1], "loc_state": "127.0.0.1:9",
                    "read_only": False}, log)
aimdk.NAV_SEND_TIMEOUT, saved_timeout = 0.4, aimdk.NAV_SEND_TIMEOUT
t0 = time.time()
tid = napi.navigate_to("1796814084390", -1.42, 2.75, 0.0, confirmed=True)
sent = FakePnc.got[-1][1] if FakePnc.got else {}
check("no reply: the goal counts as sent, under the console's own task id",
      tid != "0" and sent.get("task_id") == int(tid) and time.time() - t0 < 1.5, f"{tid} {sent}")
check("the goal itself is unchanged (map, pose, heading)", sent.get("map_id") == 1796814084390
      and sent.get("pose") == {"position": {"x": -1.42, "y": 2.75}, "angle": 0.0}, str(sent))
check("the activity log says it was sent without a reply", any("without a reply" in line for line in log.lines()), str(log.lines()[-2:]))
tid2 = napi.navigate_to("1796814084390", 0.5, 0.5, 0.0, confirmed=True)
check("each goal gets a new task id", tid2 != tid, f"{tid} {tid2}")
FakePnc.reply = {"task_id": "424242", "state": "CommonState_SUCCESS"}
check("a robot that does answer: its task id wins", napi.navigate_to("1796814084390", 1, 1, 0, confirmed=True) == "424242")
with socket.socket() as sk:                                   # a port nobody listens on
    sk.bind(("127.0.0.1", 0))
    dead = sk.getsockname()[1]
dapi = aimdk.AimDK({"api_host": "127.0.0.1", "map_port": 9, "pnc_port": dead, "loc_state": "127.0.0.1:9", "read_only": False},
                   aimdk.ActivityLog())
try:
    dapi.navigate_to("1", 0, 0, 0, confirmed=True)
    check("a refused connection is not 'sent'", False)
except aimdk.RpcError as exc:
    check("a refused connection is not 'sent'", "unreachable" in str(exc), str(exc))
aimdk.NAV_SEND_TIMEOUT = saved_timeout
srv.shutdown()

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
