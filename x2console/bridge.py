"""The robot's ROS 2 side through a Foxglove-protocol WebSocket bridge (foxglove_bridge on soc0: 10.0.1.40 on the LAN,
192.168.88.88 on the robot's Wi-Fi). Optional: without it the console shows how to start it (Sensors and Joints pages)
and everything that needs it waits.

What goes over it:
- The background session (run_bridge / _session) subscribes, and keeps only what the console uses:
  always the chest LiDAR (2 Hz down-sampled), the robot's SLAM pose (/slam/localization/odometry), its navigation task
  replies and its speaker volume; while something asks for them, the 5 head cameras (Sensors page, face greeting
  check), the joint and motor states (Joints page), the robot's planned routes (a trip on a map with virtual walls),
  its speech status (after the console made it speak), the microphones (the listening test) and the SLAM's own 3D
  map (Dashboard 3D view, slam3d.py). Subscriptions stay open while wanted (no subscribe/unsubscribe churn on the
  robot's ROS).
- stream_topics() / record_audio() open a connection of their own: the microphones and the robot's speech status
  (voice commands, listening test) and the head-centre camera (face greeting).
- call_service() calls the robot's ROS 2 services, only those in SERVICES: GetVolume / SetVolume (speaker volume),
  PlayTts (the robot speaks), SetMcPresetMotion (the optional greeting bow or wave - the server sends it only in
  Stable Stand and at most every 10 min), and SetMcInputSource / GetCurrentInputSource for teleop.py - for the
  console's own input source TELEOP_SOURCE only. Any other service is refused.
- publish_reloc_pose(): AgiBot's documented relocalization from a pose - one string on /integrated_command and one
  pose on /relocalization_pose, after the operator confirmed it in the console.
- teleop.py (a connection of its own): the walking velocity on /aima/mc/locomotion/velocity, only after the operator
  enabled teleop and only while they hold a drive key. Nothing else is published.
Joint and kinematics commands are never sent.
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
# The robot SLAM's own 3D map (sensor_msgs/PointCloud2, latched: TRANSIENT_LOCAL / BEST_EFFORT, from aimrt_slam_node;
# topic list 2026-11-20). Its relocalization matches the LiDAR against this "global map" with NDT. Subscribed only
# while the Dashboard's 3D view asks (MAP3D_HOLD); the last one is kept. Not offered when the SLAM doesn't run.
MAP_CLOUD = "/reloc/map_cloud"
MAP3D_HOLD, MAP3D_PERIOD = 30.0, 2.0
# Voice test (Assistant page): what the robot is saying, and its raw microphones while a listening test records.
TTS_STATUS = "/interaction/tts_status"   # aimdk_msgs/TtsStatus: text, trace_id, status (1 begin, 2 playing, 3 end, 4 stop, 5 error)
MIC_TOPIC = "/aima/hal/audio/capture"    # aimdk_msgs/AudioCapture: 16 kHz S16LE, 4 mics + 2 speaker refs, 30 ms chunks (12-14)
# - with an external mic 1 mic + 1 reference channel (AimDK docs, Voice Control: mic_channels / ref_channels)
MIC_SOURCE = "/aima/hal/audio/mic_source"  # aimdk_msgs/MicSourceChange: the robot switched microphones
MIC_MAX_S = 20.0
# AgiBot's own cleaned sound for its speech recognition (aimdk_msgs/ProcessedAudioOutput: header.sequence, stream_id,
# audio_vad_state 1 begin / 2 processing / 3 end, audio_data). It only flows while the robot's own assistant listens.
ROBOT_AUDIO = "/agent/process_audio_output"
# The only robot services call_service() may call
SET_INPUT_SOURCE = "/aimdk_5Fmsgs/srv/SetMcInputSource"
SERVICES = {"/aimdk_5Fmsgs/srv/GetVolume", "/aimdk_5Fmsgs/srv/SetVolume", "/aimdk_5Fmsgs/srv/PlayTts",
            "/aimdk_5Fmsgs/srv/SetMcPresetMotion",
            "/aimdk_5Fmsgs/srv/GetMicSourceRequest",   # read only: which mic the robot uses (0 built-in, else external)
            SET_INPUT_SOURCE,                          # teleop: register / enable / disable TELEOP_SOURCE only
            "/aimdk_5Fmsgs/srv/GetCurrentInputSource"} # read only: which input source drives the robot now
TELEOP_SOURCE = "sdk_x2_console"   # the console's walking input source (never the robot's own: rc, app_proxy, pnc ...)
RETRY_S = 15.0                 # reconnect this long after the bridge went away (at once when Settings changes the URL)
KICKED_WAIT_S = 60.0           # after another viewer took the bridge over: leave it to them this long


class BridgeState:
    def __init__(self):
        self.status, self.detail = "off", ""
        self.frames = {}          # camera name -> (jpeg bytes, time)
        self.lidar = None         # (list of (x, y, z), time, frame_id) - last LiDAR frame that had points
        self.scan2d = None        # (list of (x, y) in the level body frame, time, the robot's SLAM pose then or None)
        self.lidar_pose = None    # the robot's SLAM pose (as slam_pose) when that LiDAR frame arrived, or None
        self.slam_pose = None     # {"x", "y", "z", "yaw", "q", "frame", "at"}: the robot's own estimate on its working map
        self.map_cloud = None     # {"points": float32 (n, 3), "frame", "key", "at"}: the SLAM's 3D map (MAP_CLOUD)
        self.map_offered = False  # the bridge offers MAP_CLOUD (the robot's SLAM runs)
        self.map3d_wanted_until = 0.0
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
        self.tts_status = []      # [{"text", "trace_id", "status", "error", "at"}] what the robot said, newest last
        self.tts_wanted_until = 0.0
        self.mic_chunks = []      # [(time, robot stamp s or None, raw S16LE interleaved bytes)] while a listening test records
        self.mic_info = None      # {"channels", "mics", "rate", "format"} of the last chunk
        self.mic_wanted_until = 0.0
        self.robot_audio = []     # [(time, sequence, vad state, stream id, bytes)] of ROBOT_AUDIO in the same window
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


def mic_audio(chunks, info):
    """Raw robot mic chunks [(receive time, robot stamp or None, S16LE bytes)], channels interleaved (mics first,
    then the speaker references) -> dict. Needs numpy (installed with faster-whisper).
      raw    mono float32 from the loudest mic, chunks joined as they came (how the test sounded before 12-14)
      mics   float32 (samples, mics): every chunk at its robot stamp, the missing ones patched (voicefx.join_chunks)
      refs   float32 (samples, 2): the speaker reference channels, same timeline (what the robot itself plays)
      mic    index of the loudest mic; level its dBFS; received / lost chunks; rate"""
    import numpy as np

    from . import voicefx
    ch, mics = max(1, int(info.get("channels") or 6)), max(1, int(info.get("mics") or 4))
    m, rate = min(mics, ch), int(info.get("rate") or 16000)
    data = [(c[1] if len(c) > 2 else None, c[-1]) for c in chunks]
    raw = b"".join(r for _, r in data)
    n = len(raw) // (2 * ch)
    if n == 0:
        return {"raw": np.zeros(0, np.float32), "mics": np.zeros((0, m), np.float32), "refs": np.zeros((0, ch - m), np.float32),
                "mic": 0, "level": -120.0, "received": 0, "lost": 0, "rate": rate}
    a = np.frombuffer(raw[: n * 2 * ch], dtype="<i2").reshape(n, ch)[:, :m].astype(np.float32) / 32768.0
    rms = np.sqrt((a * a).mean(axis=0))
    k = int(rms.argmax())
    joined, received, lost = voicefx.join_chunks(data, ch, rate, mics=m)
    return {"raw": np.ascontiguousarray(a[:, k]), "mics": np.ascontiguousarray(joined[:, :m]),
            "refs": np.ascontiguousarray(joined[:, m:]), "mic": k,
            "level": round(20 * math.log10(max(float(rms[k]), 1e-6)), 1), "received": received, "lost": lost, "rate": rate}


def mic_piece(msg, now):
    """One AudioCapture message -> ((time, robot stamp or None, bytes), format info). The built-in array sends 4 mics +
    2 speaker reference channels, an external mic 1 + 1 (AimDK docs): mic_channels / ref_channels say which."""
    info = msg.get("info") or {}
    st = msg.get("stamps") or {}
    stamp = st.get("sec", 0) + st.get("nanosec", 0) / 1e9 if st.get("sec") else None
    mics = int(msg.get("mic_channels") or 0)
    refs = int(msg.get("ref_channels") or 0)
    channels = int(info.get("channels") or 0) or (mics + refs) or 6
    mics = mics or (4 if channels == 6 else 1)
    return ((now, stamp, bytes((msg.get("data") or {}).get("data", b""))),
            {"channels": channels, "mics": min(mics, channels), "rate": int(info.get("sample_rate") or 16000),
             "format": str(info.get("sample_format") or "S16LE")})


def robot_audio_piece(msg, now):
    """One ProcessedAudioOutput message -> (time, sequence, vad state, stream id, bytes)."""
    return (now, (msg.get("header") or {}).get("sequence"), int((msg.get("audio_vad_state") or {}).get("value", 0)),
            msg.get("stream_id"), bytes(msg.get("audio_data") or b""))


async def _subscribe(ws, topics, required):
    """Wait (up to 3 s) for the bridge to list `topics`, subscribe to those it has -> ({id: channel}, {id: decoder})."""
    chans, end = {}, time.time() + 3.0
    while time.time() < end and not all(t in chans for t in topics):
        try:
            m = await asyncio.wait_for(ws.recv(), timeout=max(0.05, end - time.time()))
        except asyncio.TimeoutError:
            break
        if isinstance(m, str):
            d = json.loads(m)
            if d.get("op") == "advertise":
                chans.update({c["topic"]: c for c in d["channels"] if c["topic"] in topics})
                if required in chans:           # the bridge lists what it has at once; don't wait the 3 s for the rest
                    end = min(end, time.time() + 0.3)
    if required not in chans:
        raise RuntimeError(f"the bridge doesn't offer {required}"
                           + (" (start it with the robot's message types)" if required == MIC_TOPIC else ""))
    subs = {i + 1: c for i, c in enumerate(chans.values())}
    dec = {sid: cdr.compile(c["schemaName"], c.get("schema", ""), c.get("schemaEncoding", "ros2msg")) for sid, c in subs.items()}
    await ws.send(json.dumps({"op": "subscribe", "subscriptions": [{"id": sid, "channelId": c["id"]} for sid, c in subs.items()]}))
    return subs, dec


async def stream_topics(url, topics, on_message, keep_running, on_idle=None, required=None):
    """`topics` over a websocket of its own: on_message(topic, message, time) for each message while keep_running()
    (checked right after subscribing, then at least every 0.2 s); on_idle(time) about every 0.2 s. The main connection
    also decodes the LiDAR and the joints and fell behind: 8-9 % of the microphone pieces seemed lost on it - though
    most of that was voicefx miscounting them (2026-12-16). Raises when the bridge doesn't offer `required`."""
    import websockets
    async with websockets.connect(url, subprotocols=["foxglove.websocket.v1"], max_size=None, open_timeout=5,
                                  ping_interval=10, ping_timeout=10) as ws:
        subs, dec = await _subscribe(ws, topics, required or topics[0])
        idle_at = time.time()
        try:
            while keep_running():
                try:
                    m = await asyncio.wait_for(ws.recv(), timeout=0.2)
                except asyncio.TimeoutError:
                    m = None
                now = time.time()
                if isinstance(m, bytes) and len(m) >= 13 and m[0] == 1:
                    sid = struct.unpack_from("<I", m, 1)[0]
                    if sid in subs:
                        on_message(subs[sid]["topic"], dec[sid](m, 13), now)
                if on_idle and now - idle_at >= 0.2:
                    idle_at = now
                    on_idle(now)
        finally:
            try:
                await ws.send(json.dumps({"op": "unsubscribe", "subscriptionIds": list(subs)}))
            except Exception:  # noqa: BLE001 - closing anyway
                pass


async def record_audio(url, seconds, topics=(MIC_TOPIC, ROBOT_AUDIO)):
    """The robot's sound over a connection of its own, for `seconds`: microphone pieces [(time, stamp, bytes)], their
    format, and AgiBot's own cleaned sound [(time, sequence, vad, stream, bytes)] when its assistant listens."""
    mic, robot, info, end = [], [], {}, []

    def on_message(topic, msg, now):
        if topic == MIC_TOPIC:
            piece, fmt = mic_piece(msg, now)
            mic.append(piece)
            info.update(fmt)
        else:
            robot.append(robot_audio_piece(msg, now))

    def keep():
        if not end:                                     # the first check comes right after subscribing
            end.append(time.time() + seconds)
        return time.time() < end[0]

    await stream_topics(url, topics, on_message, keep, required=MIC_TOPIC)
    return mic, info, robot


def robot_sound(msgs):
    """ROBOT_AUDIO messages [(time, sequence, vad state, stream id, bytes)] -> (mono float32, messages missing by
    their sequence numbers). The message doesn't say its format: taken as 16 kHz mono S16LE, like the mics."""
    import numpy as np
    raw = b"".join(m[-1] for m in msgs)
    x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    seqs = [m[1] for m in msgs if m[1] is not None]
    return x, sum(b - a - 1 for a, b in zip(seqs, seqs[1:]) if 1 < b - a < 1000)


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
    """Reconnect loop; call as a background task. url_getter() returns the current URL ('' = off).
    After a session: retry in RETRY_S, or in KICKED_WAIT_S when another viewer took the bridge over - at once when
    Settings changes the URL."""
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
        if state.status not in ("kicked", "offline"):   # the session ended without an error: never left 'live'
            state.status, state.detail = "offline", f"{url}: the bridge closed the connection"
        end = time.time() + (KICKED_WAIT_S if state.status == "kicked" else RETRY_S)
        while time.time() < end and url_getter() == url:
            await asyncio.sleep(0.5)


async def _session(ws, state: BridgeState, still_current=lambda: True):
    channels = {}            # channel id -> channel (everything the bridge advertises, for the topic count)
    wanted_ch = {}           # topic -> channel, for the cameras, the LiDAR and the robot's pose
    active = {}              # topic -> subscription id: kept open while wanted
    by_sid = {}              # subscription id -> channel
    last = {}                # topic -> when the last kept message arrived
    decoders, next_id = {}, 1
    wanted = (set(CAMERAS.values()) | {LIDAR, SLAM_POSE, PNC_REPLY, VOLUME_TOPIC, TTS_STATUS, MIC_TOPIC, ROBOT_AUDIO, MAP_CLOUD}
              | set(JOINT_TOPICS.values()) | set(MOTOR_TOPICS) | set(PATH_TOPICS))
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
        from websockets.exceptions import ConnectionClosed
        try:
            while True:
                if not still_current():                        # Settings switched LAN <-> robot Wi-Fi
                    await ws.close()
                    return
                want = ({LIDAR, SLAM_POSE, PNC_REPLY, VOLUME_TOPIC}
                        | (set(CAMERAS.values()) if time.time() < state.camera_wanted_until else set())
                        | (set(JOINT_TOPICS.values()) | set(MOTOR_TOPICS) if time.time() < state.joints_wanted_until else set())
                        | (set(PATH_TOPICS) if time.time() < state.paths_wanted_until else set())
                        | ({TTS_STATUS} if time.time() < state.tts_wanted_until else set())
                        | ({MIC_TOPIC, ROBOT_AUDIO} if time.time() < state.mic_wanted_until else set())
                        | ({MAP_CLOUD} if time.time() < state.map3d_wanted_until else set()))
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
        except ConnectionClosed:                               # the reader sees it too and ends the session
            return

    tick = asyncio.create_task(ticker())
    try:
        async for message in ws:
            if isinstance(message, str):
                m = json.loads(message)
                op = m.get("op")
                if op == "login":                               # cobridge asks clients to identify (no credentials)
                    await send({"op": "login", "userId": "x2-console", "username": "X2 Console"})
                elif op == "kicked":                            # another viewer took over: let go (run_bridge waits)
                    state.status, state.detail = "kicked", "another viewer took over the bridge"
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
                state.map_offered = MAP_CLOUD in wanted_ch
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
            period = (0.0 if topic in (PNC_REPLY, VOLUME_TOPIC, TTS_STATUS, MIC_TOPIC, ROBOT_AUDIO) else SLAM_PERIOD if topic == SLAM_POSE
                      else JOINT_PERIOD if topic in group_of else MOTOR_PERIOD if topic in MOTOR_TOPICS
                      else PATH_PERIOD if topic in PATH_TOPICS else MAP3D_PERIOD if topic == MAP_CLOUD else FRAME_PERIOD)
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
                pts = cloud_points(msg) if stamp else []        # the robot sends empty frames when its LiDAR has no data
                if pts:
                    state.lidar = (pts, now, msg.get("header", {}).get("frame_id", ""))
                    sp = state.slam_pose if state.slam_pose and now - state.slam_pose["at"] < 5 else None
                    state.lidar_pose = sp
                    # the robot's pose of this moment goes with the sweep: one sweep a second is kept, and placed at
                    # the newest pose a walking, turning robot's sweep landed in open space (robot test 2026-12-16)
                    state.scan2d = (level_scan(pts, sp["q"] if sp else None), now,
                                    {k: sp[k] for k in ("x", "y", "yaw", "at")} if sp else None)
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
            elif topic == TTS_STATUS:
                state.tts_status = (state.tts_status + [{
                    "text": str(msg.get("text", ""))[:300], "trace_id": str(msg.get("trace_id", "")),
                    "status": int((msg.get("tts_status") or {}).get("value", 0)), "error": str(msg.get("error_message", "")),
                    "at": now}])[-50:]
            elif topic == MIC_TOPIC:
                if now < state.mic_wanted_until and len(state.mic_chunks) < int(MIC_MAX_S / 0.03):
                    piece, state.mic_info = mic_piece(msg, now)
                    state.mic_chunks.append(piece)
            elif topic == ROBOT_AUDIO:
                if now < state.mic_wanted_until and len(state.robot_audio) < 5000:
                    state.robot_audio.append(robot_audio_piece(msg, now))
            elif topic == SLAM_POSE:
                pp, o = msg["pose"]["pose"]["position"], msg["pose"]["pose"]["orientation"]
                q = (o["x"], o["y"], o["z"], o["w"])
                state.slam_pose = {"x": pp["x"], "y": pp["y"], "z": pp.get("z", 0.0), "yaw": yaw_of(q), "q": q,
                                   "frame": (msg.get("header") or {}).get("frame_id", ""), "at": now}
            elif topic == MAP_CLOUD:
                from .slam3d import cloud_array                 # numpy: loaded when a 3D map first arrives
                pts3 = cloud_array(msg)
                if len(pts3):
                    hdr = msg.get("header") or {}
                    st = hdr.get("stamp") or {}
                    state.map_cloud = {"points": pts3, "frame": hdr.get("frame_id", ""), "at": now,
                                       "key": f"{st.get('sec', 0)}.{st.get('nanosec', 0):09d}:{len(pts3)}:{now:.0f}"}
            state.status = "live"
    finally:
        tick.cancel()
        state.ws, state.map_offered = None, False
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
    """Call one of the robot's ROS 2 services in SERVICES through the bridge session (its schemas come from the bridge)
    and return the decoded response. Raises RuntimeError when the service isn't allowed, the bridge is off or lacks
    the service, the connection fails, or the robot refuses or doesn't answer."""
    if name not in SERVICES:
        raise RuntimeError(f"{name} is not allowed by this console")
    if name == SET_INPUT_SOURCE and ((request or {}).get("input_source") or {}).get("name") != TELEOP_SOURCE:
        raise RuntimeError(f"this console only registers its own input source ({TELEOP_SOURCE})")
    ws, svc = state.ws, state.services.get(name)
    if ws is None:
        raise RuntimeError("the camera bridge is not connected")
    if svc is None:
        raise RuntimeError(f"the bridge does not offer {name} - start it with the robot's message types "
                           "(the Sensors or Joints page shows the command)")
    key = (name, svc.get("id"))
    if key not in state.codecs:
        state.codecs[key] = (cdr.compile_encoder(svc["type"] + "_Request", svc["requestSchema"]),
                             cdr.compile(svc["type"] + "_Response", svc["responseSchema"]))
    encode, decode = state.codecs[key]
    msg_body = encode(request)
    call_id, state.next_call = state.next_call, state.next_call + 1
    fut = asyncio.get_running_loop().create_future()
    state.pending[call_id] = fut
    try:
        msg = bytes([2]) + struct.pack("<III", int(svc["id"]), call_id, 3) + b"cdr" + msg_body
        async with state.send_lock:
            await ws.send(msg)
        raw = await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"{name}: the robot did not answer within {timeout:.0f} s") from exc
    except RuntimeError:                              # the robot refused, or the session ended while waiting
        raise
    except Exception as exc:                          # the connection closed under us (websockets.ConnectionClosed ...)
        raise RuntimeError(f"{name}: connection closed - the camera bridge went away "
                           f"({exc.__class__.__name__})") from exc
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
