"""Optional live cameras / LiDAR through a Foxglove-protocol WebSocket bridge (foxglove_bridge on the robot;
on soc0 it is reachable over the LAN as 10.0.1.40 and over the robot's Wi-Fi as 192.168.88.88).

The background session only subscribes (cameras, LiDAR, the robot's own pose estimate) and never calls services.
The one thing it can send is publish_reloc_pose(): AgiBot's documented relocalization-from-a-pose - two messages on
/integrated_command and /relocalization_pose, after the operator confirmed it in the console. Joint topics are never
used. If no bridge is running the console simply shows how to start one; nothing else depends on it.
"""
import asyncio
import json
import math
import struct
import time

from . import cdr

CAMERAS = {
    "Head front (RGB-D)": "/aima/hal/sensor/rgbd_head_front/rgb_image/compressed",
    "Head centre": "/aima/hal/sensor/rgb_head_front_center/rgb_image/compressed",
    "Head rear": "/aima/hal/sensor/rgb_head_rear/rgb_image/compressed",
    "Stereo left": "/aima/hal/sensor/stereo_head_front_left/rgb_image/compressed",
    "Stereo right": "/aima/hal/sensor/stereo_head_front_right/rgb_image/compressed",
}
LIDAR = "/aima/hal/sensor/lidar_chest_front/lidar_pointcloud_down_sampling"   # same points, 2 Hz: less bandwidth
# Joint telemetry (AgiBot aimdk_msgs: the bridge must be started with the robot's message types). Subscribed only
# while the Joints page asks for it (JOINT_HOLD), kept twice a second; the motor temperatures every 2 s.
JOINT_TOPICS = {g: f"/aima/hal/joint/{g}/state" for g in ("leg", "waist", "arm", "head", "hand")}
MOTOR_TOPICS = ("/aima/hal/joint/norealtime/ddcu_joint/state", "/aima/hal/joint/norealtime/udcu_joint/state")
VOLUME_TOPIC = "/aima/hal/audio/volume"        # aimdk_msgs/VolumeChange: the speaker / mic volume when it changes
JOINT_PERIOD, MOTOR_PERIOD, JOINT_HOLD = 0.5, 2.0, 10.0
# Subscriptions stay open (each subscribe/unsubscribe makes the robot's ROS create or remove a reader, which every
# publisher has to process - never do that every second). The console keeps one still frame per camera and one LiDAR
# sweep per second, and at most 5 robot poses per second; the rest is dropped unread. Cameras are subscribed only
# while the Sensors page asks for them.
FRAME_PERIOD = 1.0
SLAM_PERIOD = 0.2
CAMERA_HOLD = 10.0             # keep the camera subscriptions this long after the last frame request
PNC_REPLY = "/aima/pnc/pnc_task_response_mock"  # std_msgs/String: the navigation's task replies (it answers goals here)
SLAM_POSE = "/slam/localization/odometry"      # the robot's own pose estimate on its working map (map -> torso_link)
# Chest LiDAR mounting on the X2 Ultra: /tf_static torso_link -> lidar_chest_front (read 2026-12-09)
TORSO_LIDAR = ((0.103, 0.0, 0.182), (-0.70710678, 0.0, 0.0, 0.70710678))
SCAN_MIN_H, SCAN_MAX_H = 0.25, 1.8             # keep points this high above the floor: walls and furniture
SCAN_CELL = 0.05                               # thin the 2D scan to one point per 5 cm cell
# the only topics publish_reloc_pose() may send to (AgiBot X2 docs, SLAM page)
RELOC_TOPICS = {"/integrated_command": "std_msgs/msg/String", "/relocalization_pose": "geometry_msgs/msg/Pose"}
# The robot's own planned routes (nav_msgs/Path), followed only while a trip runs on a map with virtual walls, so the
# console can stop the robot before its route goes through one (navigator.py). Seen on the bridge 2026-12-14.
PATH_TOPICS = ("/path", "/path_local", "/hybrid_astar_path",
               "/root/ros2_bridge_node/planner_server_ros_node/GridBasedAstar/path",
               "/root/ros2_bridge_node/planner_server_ros_node/GridBased/path")
PATH_PERIOD = 0.5


class BridgeState:
    def __init__(self):
        self.status, self.detail = "off", ""
        self.frames = {}          # camera name -> (jpeg bytes, time)
        self.lidar = None         # (list of (x, y, z), time, frame_id) - last LiDAR frame that had points
        self.lidar_empty_at = 0.0  # last time the LiDAR sent a frame with no points (or no timestamp)
        self.scan2d = None        # (list of (x, y) in the level body frame, time) from the last good LiDAR frame
        self.slam_pose = None     # {"x", "y", "yaw", "q", "at"}: the robot's own estimate on its working map
        self.connected_at = 0.0   # when the current bridge session started
        self.camera_wanted_until = 0.0  # the Sensors page asked for camera frames until then
        self.robot_topics = 0
        self.pnc_replies = []     # [(time, text)] last navigation task replies (PNC_REPLY), newest last
        self.joints = {}          # group -> {"state", "joints": [{name, position, velocity, effort, error_code}], "at"}
        self.motors = {}          # joint name -> {motor_temp, board_temp, mcu_temp, ..., "at"}
        self.joints_wanted_until = 0.0
        self.volume = None        # {"value": 0..100, "at"} of the built-in speaker
        self.paths = {}           # route topic -> {"frame", "pts": [(x, y)], "at"}: the robot's own planned routes
        self.paths_wanted_until = 0.0
        self.services = {}        # service name -> what the bridge advertised (id, type, request/response schema)
        self.ws, self.send_lock, self.pending, self.next_call, self.codecs = None, None, {}, 1, {}


def _rot(q, v):
    """Rotate vector v by quaternion q = (x, y, z, w)."""
    x, y, z, w = q
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx))


def yaw_of(q):
    x, y, z, w = q
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def level_scan(points, slam_q=None):
    """Chest LiDAR points -> 2D points (x forward, y left) in the robot's level body frame: mounting transform,
    then the torso's tilt from the robot's own pose (heading removed), then a height band above the floor."""
    (tx, ty, tz), q_tl = TORSO_LIDAR
    body = []
    yaw = yaw_of(slam_q) if slam_q else 0.0
    cy, sy = math.cos(-yaw), math.sin(-yaw)
    for p in points:
        a = _rot(q_tl, p)
        a = (a[0] + tx, a[1] + ty, a[2] + tz)
        if slam_q:                                    # level it: rotate like the torso, then take the heading off
            b = _rot(slam_q, a)
            a = (cy * b[0] - sy * b[1], sy * b[0] + cy * b[1], b[2])
        body.append(a)
    if len(body) < 20:
        return []
    zs = sorted(z for _, _, z in body)
    floor = zs[int(len(zs) * 0.03)]
    seen, out = set(), []
    for x, y, z in body:
        if floor + SCAN_MIN_H <= z <= floor + SCAN_MAX_H and 0.2 < math.hypot(x, y) < 25:
            key = (round(x / SCAN_CELL), round(y / SCAN_CELL))
            if key not in seen:
                seen.add(key)
                out.append((round(x, 3), round(y, 3)))
    return out


def path_points(msg, now, max_points=400):
    """nav_msgs/Path -> {"frame", "pts": [(x, y)] (at most max_points, the last pose kept), "at"}."""
    poses = msg.get("poses") or []
    step = max(1, -(-len(poses) // max_points))         # ceil: at most max_points (+ the last pose)
    xy = [(p["pose"]["position"]["x"], p["pose"]["position"]["y"]) for p in poses[::step]]
    if poses and (len(poses) - 1) % step:
        last = poses[-1]["pose"]["position"]
        xy.append((last["x"], last["y"]))
    return {"frame": (msg.get("header") or {}).get("frame_id", ""), "pts": xy, "at": now}


def cloud_points(msg, max_points=6000):
    fields = {f["name"]: f for f in msg["fields"]}
    if not all(k in fields for k in "xyz"):
        return []
    data, step, row = msg["data"], msg["point_step"], msg["row_step"]
    e = ">" if msg["is_bigendian"] else "<"
    fmt = {7: "f", 8: "d"}
    n = msg["width"] * msg["height"]
    stride = max(1, n // max_points)
    out = []
    for i in range(0, n, stride):
        o = (i // msg["width"]) * row + (i % msg["width"]) * step if msg["width"] else 0
        try:
            p = tuple(struct.unpack_from(e + fmt.get(fields[k]["datatype"], "f"), data, o + fields[k]["offset"])[0] for k in "xyz")
        except struct.error:
            break
        if all(abs(v) < 1e6 for v in p):
            out.append(p)
    return out


async def run_bridge(state: BridgeState, url_getter):
    """Reconnect loop; call as a background task. url_getter() returns the current URL ('' = off)."""
    import websockets
    while True:
        url = url_getter()
        if not url:
            state.status, state.detail = "off", ""
            await asyncio.sleep(5)
            continue
        try:
            state.status, state.detail = "connecting", url
            async with websockets.connect(url, subprotocols=["foxglove.websocket.v1"], max_size=None,
                                          open_timeout=5, ping_interval=20) as ws:
                await _session(ws, state, lambda: url_getter() == url)
        except Exception as exc:
            state.status, state.detail = "offline", f"{url}: {exc.__class__.__name__}"
        for _ in range(30):                     # retry in 15 s - at once when Settings changes the URL
            if url_getter() != url:
                break
            await asyncio.sleep(0.5)


async def _session(ws, state: BridgeState, still_current=lambda: True):
    channels = {}            # channel id -> channel (everything the bridge advertises, for the topic count)
    wanted_ch = {}           # topic -> channel, for the cameras, the LiDAR and the robot's pose
    active = {}              # topic -> subscription id: kept open while wanted
    by_sid = {}              # subscription id -> channel
    last = {}                # topic -> when the last kept message arrived
    decoders, next_id = {}, 1
    wanted = (set(CAMERAS.values()) | {LIDAR, SLAM_POSE, PNC_REPLY, VOLUME_TOPIC} | set(JOINT_TOPICS.values())
              | set(MOTOR_TOPICS) | set(PATH_TOPICS))
    group_of = {v: k for k, v in JOINT_TOPICS.items()}
    by_topic = {v: k for k, v in CAMERAS.items()}
    connected_at = time.time()
    state.status, state.robot_topics, state.connected_at = "connected", 0, connected_at
    lock = asyncio.Lock()

    async def send(obj):
        async with lock:                                        # the reader and the ticker both send
            await ws.send(json.dumps(obj))

    state.ws, state.send_lock, state.services, state.pending = ws, lock, {}, {}

    async def ticker():
        nonlocal next_id
        while True:
            if not still_current():                            # Settings switched LAN <-> robot Wi-Fi
                await ws.close()
                return
            want = ({LIDAR, SLAM_POSE, PNC_REPLY, VOLUME_TOPIC}
                    | (set(CAMERAS.values()) if time.time() < state.camera_wanted_until else set())
                    | (set(JOINT_TOPICS.values()) | set(MOTOR_TOPICS) if time.time() < state.joints_wanted_until else set())
                    | (set(PATH_TOPICS) if time.time() < state.paths_wanted_until else set()))
            new, gone = [], []
            for topic, c in list(wanted_ch.items()):
                if topic in want and topic not in active:
                    active[topic], by_sid[next_id] = next_id, c
                    new.append({"id": next_id, "channelId": c["id"]})
                    next_id += 1
            for topic, sid in list(active.items()):
                if topic not in want:
                    gone.append(sid)
                    del active[topic]
                    by_sid.pop(sid, None)
            if new:
                await send({"op": "subscribe", "subscriptions": new})
            if gone:
                await send({"op": "unsubscribe", "subscriptionIds": gone})
            await asyncio.sleep(0.5)

    tick = asyncio.create_task(ticker())
    try:
        async for message in ws:
            if isinstance(message, str):
                m = json.loads(message)
                op = m.get("op")
                if op == "login":                               # cobridge asks clients to identify (no credentials)
                    await send({"op": "login", "userId": "x2-console", "username": "X2 Console"})
                elif op == "kicked":
                    state.status, state.detail = "kicked", "another viewer took over the bridge"
                    await asyncio.sleep(3600)
                    return
                elif op == "advertiseServices":
                    for s in m.get("services", []):
                        state.services[s["name"]] = s
                elif op == "unadvertiseServices":
                    gone_ids = set(m.get("serviceIds", []))
                    state.services = {n: s for n, s in state.services.items() if s.get("id") not in gone_ids}
                elif op == "serviceCallFailure":
                    fut = state.pending.get(m.get("callId"))
                    if fut and not fut.done():
                        fut.set_exception(RuntimeError(m.get("message") or "the robot refused the call"))
                elif op == "advertise":
                    for c in m.get("channels", []):
                        if c.get("encoding") != "cdr":
                            continue
                        channels[c["id"]] = c
                        if c["topic"] in wanted:
                            wanted_ch[c["topic"]] = c
                    state.robot_topics = sum(1 for c in channels.values() if c["topic"] not in ("/rosout", "/parameter_events"))
                elif op == "unadvertise":
                    for cid in m.get("channelIds", []):
                        c = channels.pop(cid, None)
                        if c and wanted_ch.get(c["topic"]) is c:
                            del wanted_ch[c["topic"]]
                            if c["topic"] in active:            # the bridge dropped it: nothing to unsubscribe
                                by_sid.pop(active.pop(c["topic"]), None)
                if state.status == "connected" and time.time() - connected_at > 6 and state.robot_topics == 0:
                    state.status = "no robot topics"
                continue
            if len(message) >= 13 and message[0] == 3:              # service call response
                call_id, n = struct.unpack_from("<II", message, 5)
                fut = state.pending.get(call_id)
                if fut and not fut.done():
                    fut.set_result(bytes(message[13 + n:]))
                continue
            if len(message) < 13 or message[0] != 1:
                continue
            c = by_sid.get(struct.unpack_from("<I", message, 1)[0])
            if not c:                                           # a message still in flight after we unsubscribed
                continue
            topic, now = c["topic"], time.time()
            period = (0.0 if topic in (PNC_REPLY, VOLUME_TOPIC) else SLAM_PERIOD if topic == SLAM_POSE
                      else JOINT_PERIOD if topic in group_of else MOTOR_PERIOD if topic in MOTOR_TOPICS
                      else PATH_PERIOD if topic in PATH_TOPICS else FRAME_PERIOD)
            if now - last.get(topic, 0.0) < period:
                continue                                        # keep one per period, drop the rest unread
            last[topic] = now
            try:
                if c["id"] not in decoders:
                    decoders[c["id"]] = cdr.compile(c["schemaName"], c.get("schema", ""), c.get("schemaEncoding", "ros2msg"))
                msg = decoders[c["id"]](message, 13)
            except Exception as exc:
                state.detail = f"decode {topic}: {exc}"
                continue
            if topic in by_topic:
                state.frames[by_topic[topic]] = (msg.get("data", b""), now)
            elif topic == LIDAR:
                stamp = msg.get("header", {}).get("stamp", {}).get("sec", 0)
                pts = cloud_points(msg) if stamp else []
                if pts:
                    state.lidar = (pts, now, msg.get("header", {}).get("frame_id", ""))
                    sp = state.slam_pose if state.slam_pose and now - state.slam_pose["at"] < 5 else None
                    state.scan2d = (level_scan(pts, sp["q"] if sp else None), now)
                else:                                           # the robot sends empty frames when its LiDAR has no data
                    state.lidar_empty_at = now
            elif topic == PNC_REPLY:
                state.pnc_replies = (state.pnc_replies + [(now, str(msg.get("data", ""))[:2000])])[-20:]
            elif topic in group_of:
                state.joints[group_of[topic]] = _joint_group(msg, now)
            elif topic in MOTOR_TOPICS:
                for j in msg.get("joints") or []:
                    state.motors[str(j.get("name", ""))] = {k: v for k, v in j.items() if k != "name"} | {"at": now}
            elif topic == VOLUME_TOPIC:
                if int((msg.get("type") or {}).get("value", 0)) == 0:      # 0 = built-in speaker (0x10 = microphone)
                    state.volume = {"value": int(msg.get("audio_volume", 0)), "at": now}
            elif topic in PATH_TOPICS:
                state.paths[topic] = path_points(msg, now)
            elif topic == SLAM_POSE:
                pp, o = msg["pose"]["pose"]["position"], msg["pose"]["pose"]["orientation"]
                q = (o["x"], o["y"], o["z"], o["w"])
                state.slam_pose = {"x": pp["x"], "y": pp["y"], "yaw": yaw_of(q), "q": q, "at": now}
            state.status = "live"
    finally:
        tick.cancel()
        state.ws = None
        for fut in state.pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("the camera bridge disconnected"))
        state.pending = {}


def _joint_group(msg, now):
    """JointStateArray (state + joints) or HandStateArray (left_hands / right_hands) -> one table."""
    if "joints" in msg:
        joints = [{k: j.get(k) for k in ("name", "position", "velocity", "effort", "error_code")} for j in msg["joints"]]
        return {"state": int((msg.get("state") or {}).get("value", 0)), "joints": joints, "at": now}
    joints = [{"name": j.get("name"), "position": j.get("position"), "velocity": j.get("velocity"),
               "effort": j.get("effort"), "error_code": j.get("faultcode")}
              for side in ("left_hands", "right_hands") for j in msg.get(side) or []]
    return {"state": 0, "joints": joints, "at": now}


async def call_service(state: BridgeState, name, request, timeout=6.0):
    """Call one of the robot's ROS 2 services through the bridge session (its schemas come from the bridge) and
    return the decoded response. Raises RuntimeError when the bridge is off, lacks the service, or the call fails."""
    ws, svc = state.ws, state.services.get(name)
    if ws is None:
        raise RuntimeError("the camera bridge is not connected")
    if svc is None:
        raise RuntimeError(f"the bridge does not offer {name} - start it with the robot's message types (Settings)")
    key = (name, svc.get("id"))
    if key not in state.codecs:
        state.codecs[key] = (cdr.compile_encoder(svc["type"] + "_Request", svc["requestSchema"]),
                             cdr.compile(svc["type"] + "_Response", svc["responseSchema"]))
    encode, decode = state.codecs[key]
    call_id, state.next_call = state.next_call, state.next_call + 1
    fut = asyncio.get_running_loop().create_future()
    state.pending[call_id] = fut
    try:
        msg = bytes([2]) + struct.pack("<III", int(svc["id"]), call_id, 3) + b"cdr" + encode(request)
        async with state.send_lock:
            await ws.send(msg)
        raw = await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"{name}: the robot did not answer within {timeout:.0f} s") from exc
    finally:
        state.pending.pop(call_id, None)
    return decode(raw, 0)


def _cdr_string(text):
    b = text.encode("utf-8")
    return b"\x00\x01\x00\x00" + struct.pack("<I", len(b) + 1) + b + b"\x00"


def _cdr_pose(x, y, yaw):
    return b"\x00\x01\x00\x00" + struct.pack("<7d", x, y, 0.0, 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))


async def publish_reloc_pose(url, map_id, u, v, yaw, settle=1.5, gap=1.0):
    """Relocalize from the operator's pose through the robot's own integrated path: "start_relocalization:<map_id>" on
    /integrated_command, then about a second later the pose on /relocalization_pose.
    The robot (auto_integrated -> map_manager) reads position.x / position.y as MAP PIXELS (u right, v down, whole
    pixels) and the orientation as the heading in the map frame. Robot logs 2026-12-09: metres x=0.275 y=-0.175 became
    pixel (0, 0) = (-10, 10) m on the 400 px map and the SLAM rejected it ("bbs search result too far from the initial
    point", result 4201). The caller converts with mapview.reloc_pixel.
    Sends exactly these two messages through the bridge; the caller has the operator's confirmation."""
    import websockets
    async with websockets.connect(url, subprotocols=["foxglove.websocket.v1"], max_size=None, open_timeout=5) as ws:
        info = None
        end = time.time() + 5
        while info is None and time.time() < end:
            m = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
            if isinstance(m, str) and json.loads(m).get("op") == "serverInfo":
                info = json.loads(m)
        if info is None:
            raise RuntimeError("the bridge did not introduce itself")
        if "clientPublish" not in (info.get("capabilities") or []):
            raise RuntimeError("the bridge does not allow sending (clientPublish is off)")
        chans = [{"id": i + 1, "topic": t, "encoding": "cdr", "schemaName": sn} for i, (t, sn) in enumerate(RELOC_TOPICS.items())]
        await ws.send(json.dumps({"op": "advertise", "channels": chans}))
        await asyncio.sleep(settle)                 # let the robot's subscribers find the new publishers
        await ws.send(bytes([1]) + struct.pack("<I", 1) + _cdr_string(f"start_relocalization:{map_id}"))
        await asyncio.sleep(gap)
        await ws.send(bytes([1]) + struct.pack("<I", 2) + _cdr_pose(float(u), float(v), yaw))
        await asyncio.sleep(0.3)
        await ws.send(json.dumps({"op": "unadvertise", "channelIds": [c["id"] for c in chans]}))
    return {"command": f"start_relocalization:{map_id}", "pixel": [int(u), int(v)], "yaw": round(yaw, 4)}
