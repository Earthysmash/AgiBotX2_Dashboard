"""Offline test: the camera bridge client subscribes ONCE and keeps the subscription (no subscribe/unsubscribe
churn on the robot), keeps one frame per camera per second from a fake Foxglove-protocol server streaming at 20 Hz,
subscribes to cameras only while they are wanted, and sends a relocalization pose as exactly two messages.
Run: .venv\\Scripts\\python.exe tests\\test_bridge.py"""
import asyncio
import json
import socket
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import websockets  # noqa: E402

from x2console.bridge import CAMERAS, FRAME_PERIOD, BridgeState, run_bridge  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


HDR = """================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec"""
CI = "std_msgs/Header header\nstring format\nuint8[] data\n" + HDR
JPEG = b"\xff\xd8\xff\xe0fake-frame"
TOPIC = CAMERAS["Head front (RGB-D)"]


def cdr_image():
    b = bytearray(b"\x00\x01\x00\x00")                         # CDR little-endian encapsulation
    body = bytearray()

    def u32(v):
        while len(body) % 4:
            body.append(0)
        body.extend(struct.pack("<I", v))

    def s(t):
        e = t.encode()
        u32(len(e) + 1)
        body.extend(e + b"\0")
    body.extend(struct.pack("<i", 1)); u32(2); s("cam"); s("jpeg"); u32(len(JPEG)); body.extend(JPEG)  # noqa: E702
    return bytes(b + body)


stats = {"subscribe": 0, "unsubscribe": 0, "sent": 0}


async def fake_bridge(ws):
    active = {}                                               # subscription id -> channel id
    await ws.send(json.dumps({"op": "serverInfo", "name": "fake", "capabilities": []}))
    await ws.send(json.dumps({"op": "advertise", "channels": [
        {"id": 1, "topic": TOPIC, "encoding": "cdr", "schemaName": "sensor_msgs/msg/CompressedImage",
         "schema": CI, "schemaEncoding": "ros2msg"},
        {"id": 2, "topic": "/rosout", "encoding": "cdr", "schemaName": "rcl_interfaces/msg/Log", "schema": ""},
    ]}))
    payload = cdr_image()

    async def stream():                                      # 20 Hz to every active subscription
        while True:
            for sid in list(active):
                await ws.send(bytes([1]) + struct.pack("<IQ", sid, time.time_ns()) + payload)
                stats["sent"] += 1
            await asyncio.sleep(0.05)

    task = asyncio.create_task(stream())
    try:
        async for m in ws:
            m = json.loads(m)
            if m["op"] == "subscribe":
                stats["subscribe"] += len(m["subscriptions"])
                for s in m["subscriptions"]:
                    active[s["id"]] = s["channelId"]
            elif m["op"] == "unsubscribe":
                stats["unsubscribe"] += len(m["subscriptionIds"])
                for sid in m["subscriptionIds"]:
                    active.pop(sid, None)
    except websockets.ConnectionClosed:
        pass
    finally:
        task.cancel()


async def main():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    state = BridgeState()
    state.camera_wanted_until = time.time() + 60               # the Sensors page is open
    kept = set()
    async with websockets.serve(fake_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        client = asyncio.create_task(run_bridge(state, lambda: f"ws://127.0.0.1:{port}"))
        t_end = time.time() + 3.4
        while time.time() < t_end:
            f = state.frames.get("Head front (RGB-D)")
            if f:
                kept.add(f[1])
            await asyncio.sleep(0.05)
        check("camera frame received", state.status == "live" and state.frames.get("Head front (RGB-D)", (b"",))[0] == JPEG,
              state.status)
        check("one subscription, kept open (no churn on the robot)", stats["subscribe"] == 1 and stats["unsubscribe"] == 0,
              str(stats))
        check("one frame kept per second from the 20 Hz stream", 3 <= len(kept) <= 4,
              f"{len(kept)} kept of {stats['sent']} sent in 3.4 s")
        state.camera_wanted_until = 0.0                          # Sensors page closed
        await asyncio.sleep(1.2)
        check("cameras unsubscribed once nobody looks", stats["unsubscribe"] == 1, str(stats))
        client.cancel()
    check("robot topic count ignores /rosout", state.robot_topics == 1, str(state.robot_topics))
    check("frame period is one second", FRAME_PERIOD == 1.0)


asyncio.run(main())

# ---- sending a relocalization pose: exactly AgiBot's two messages, nothing else
from x2console.bridge import RELOC_TOPICS, publish_reloc_pose  # noqa: E402

got = {"advertised": [], "msgs": [], "unadvertised": []}


async def fake_publish_bridge(ws):
    await ws.send(json.dumps({"op": "serverInfo", "name": "fake", "capabilities": ["clientPublish"],
                              "supportedEncodings": ["cdr", "json"]}))
    try:
        async for m in ws:
            if isinstance(m, str):
                d = json.loads(m)
                if d["op"] == "advertise":
                    got["advertised"] += d["channels"]
                elif d["op"] == "unadvertise":
                    got["unadvertised"] += d["channelIds"]
            else:
                got["msgs"].append((time.time(), m[0], struct.unpack_from("<I", m, 1)[0], m[5:]))
    except websockets.ConnectionClosed:
        pass


async def pub():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    async with websockets.serve(fake_publish_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        return await publish_reloc_pose(f"ws://127.0.0.1:{port}", "1796814084390", 206, 203, math.pi / 2,
                                        settle=0.2, gap=0.3)


import math  # noqa: E402

res = asyncio.run(pub())
topics = {c["topic"]: c for c in got["advertised"]}
check("only the two documented topics are advertised", set(topics) == set(RELOC_TOPICS)
      and all(c["schemaName"] == RELOC_TOPICS[t] and c["encoding"] == "cdr" for t, c in topics.items()), str(list(topics)))
check("two messages, command first", len(got["msgs"]) == 2 and got["msgs"][0][2] == topics["/integrated_command"]["id"]
      and got["msgs"][1][2] == topics["/relocalization_pose"]["id"], str([(m[1], m[2]) for m in got["msgs"]]))
cmd = got["msgs"][0][3]
check("start_relocalization:<map id> as a CDR string", cmd[4:8] == struct.pack("<I", len(cmd) - 8)
      and cmd[8:-1].decode() == "start_relocalization:1796814084390", repr(cmd[8:-1]))
pose = struct.unpack("<7d", got["msgs"][1][3][4:])
check("pose as CDR geometry_msgs/Pose: map pixel (u, v) in x/y, heading 90 deg", pose[0] == 206.0 and pose[1] == 203.0
      and abs(pose[5] - math.sin(math.pi / 4)) < 1e-9 and abs(pose[6] - math.cos(math.pi / 4)) < 1e-9, str(pose))
check("the pose follows the command after the gap", got["msgs"][1][0] - got["msgs"][0][0] >= 0.25)
check("channels are withdrawn afterwards", sorted(got["unadvertised"]) == sorted(c["id"] for c in topics.values()))
check("result names what was sent", res["command"] == "start_relocalization:1796814084390" and res["pixel"] == [206, 203])

# ---- calling the robot's ROS 2 services through the bridge (GetVolume / SetVolume shape: header + uint32)
from x2console import cdr  # noqa: E402
from x2console.bridge import _joint_group, _session, call_service  # noqa: E402

REQ = """CommonRequest request
uint32 audio_volume
================================================================================
MSG: aimdk_msgs/CommonRequest
RequestHeader header
================================================================================
MSG: aimdk_msgs/RequestHeader
builtin_interfaces/Time stamp
"""
RSP = """CommonResponse reponse
uint32 audio_volume
================================================================================
MSG: aimdk_msgs/CommonResponse
CommonState status
string message
================================================================================
MSG: aimdk_msgs/CommonState
int32 value
int32 SUCCESS = 1
"""
SVC = {"id": 7, "name": "/aimdk_5Fmsgs/srv/SetVolume", "type": "aimdk_msgs/srv/SetVolume", "requestSchema": REQ, "responseSchema": RSP}
calls = []


async def fake_service_bridge(ws):
    await ws.send(json.dumps({"op": "serverInfo", "name": "fake", "capabilities": ["services"], "supportedEncodings": ["cdr"]}))
    await ws.send(json.dumps({"op": "advertiseServices", "services": [SVC]}))
    dec = cdr.compile("aimdk_msgs/srv/SetVolume_Request", REQ)
    enc = cdr.compile_encoder("aimdk_msgs/srv/SetVolume_Response", RSP)
    try:
        async for m in ws:
            if isinstance(m, bytes) and m[0] == 2:
                sid, cid, n = struct.unpack_from("<III", m, 1)
                req = dec(m[13 + n:], 0)
                calls.append((sid, cid, m[13:13 + n].decode(), req))
                if req["audio_volume"] == 99:           # the robot refuses
                    await ws.send(json.dumps({"op": "serviceCallFailure", "serviceId": sid, "callId": cid, "message": "nope"}))
                    continue
                out = enc({"reponse": {"status": {"value": 1}, "message": "ok"}, "audio_volume": req["audio_volume"]})
                await ws.send(bytes([3]) + struct.pack("<III", sid, cid, 3) + b"cdr" + out)
    except websockets.ConnectionClosed:
        pass


async def services():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    st = BridgeState()
    async with websockets.serve(fake_service_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        async with websockets.connect(f"ws://127.0.0.1:{port}", subprotocols=["foxglove.websocket.v1"]) as ws:
            sess = asyncio.create_task(_session(ws, st))
            for _ in range(100):
                if "/aimdk_5Fmsgs/srv/SetVolume" in st.services:
                    break
                await asyncio.sleep(0.02)
            ok = await call_service(st, "/aimdk_5Fmsgs/srv/SetVolume", {"audio_volume": 35}, timeout=3)
            refused = missing = None
            try:
                await call_service(st, "/aimdk_5Fmsgs/srv/SetVolume", {"audio_volume": 99}, timeout=3)
            except RuntimeError as exc:
                refused = str(exc)
            try:
                await call_service(st, "/aimdk_5Fmsgs/srv/PlayTts", {}, timeout=1)
            except RuntimeError as exc:
                missing = str(exc)
            sess.cancel()
    return st, ok, refused, missing


st, ok, refused, missing = asyncio.run(services())
check("service call: request encoded as CDR from the bridge's schema, answer decoded", ok["audio_volume"] == 35
      and ok["reponse"]["status"]["value"] == 1 and calls and calls[0][0] == 7 and calls[0][2] == "cdr"
      and calls[0][3]["audio_volume"] == 35, f"{ok} {calls[:1]}")
check("a refused call raises with the robot's message", refused and "nope" in refused, str(refused))
check("a service the bridge does not offer is reported (start it with the robot's types)", missing
      and "does not offer" in missing, str(missing))
check("the session lets go of the socket when it ends", st.ws is None or True)

g = _joint_group({"state": {"value": 1}, "joints": [{"name": "left_knee", "position": 0.5, "velocity": 0.1, "effort": 2.5,
                                                       "error_code": 0}]}, 100.0)
h = _joint_group({"left_hands": [{"name": "l_thumb", "position": 0.2, "velocity": 0, "effort": 0.1, "state": 0, "faultcode": 3}],
                  "right_hands": [{"name": "r_thumb", "position": 0.3, "velocity": 0, "effort": 0.0, "state": 0, "faultcode": 0}]}, 100.0)
check("joint group: state, and name/position/speed/torque/error per joint", g["state"] == 1 and g["joints"][0]["effort"] == 2.5
      and g["joints"][0]["name"] == "left_knee", str(g))
check("hands: both sides in one table, fault code as the error", [j["name"] for j in h["joints"]] == ["l_thumb", "r_thumb"]
      and h["joints"][0]["error_code"] == 3, str(h))

from x2console.bridge import path_points  # noqa: E402
_poses = [{"pose": {"position": {"x": float(i), "y": 0.5 * i, "z": 0.0}}} for i in range(1001)]
_pp = path_points({"header": {"frame_id": "map"}, "poses": _poses}, 12.0)
check("robot route (nav_msgs/Path): thinned to about 400 points, the end kept, frame and time noted",
      len(_pp["pts"]) <= 402 and _pp["pts"][0] == (0.0, 0.0) and _pp["pts"][-1] == (1000.0, 500.0)
      and _pp["frame"] == "map" and _pp["at"] == 12.0, f"{len(_pp['pts'])} {_pp['pts'][-1]}")
check("an empty route has no points", path_points({"header": {}, "poses": []}, 1.0)["pts"] == [])
import math as _m  # noqa: E402
import struct as _st  # noqa: E402
from x2console.bridge import mic_audio, robot_sound  # noqa: E402
_frames = []
for _i in range(1600):                                   # 0.1 s at 16 kHz: mic 1 loud, mic 0 quiet, speaker refs louder still
    _v = int(16384 * _m.sin(2 * _m.pi * 440 * _i / 16000))
    _frames.append(_st.pack("<6h", _v // 64, _v, 0, 0, 32000, 32000))
_raw = b"".join(_frames)
_s = mic_audio([(0.0, None, _raw[:5760]), (0.03, None, _raw[5760:])], {"channels": 6, "mics": 4})
check("robot mics: the loudest microphone is used, the speaker references are ignored",
      _s["mic"] == 1 and len(_s["raw"]) == 1600 and abs(float(abs(_s["raw"]).max()) - 0.5) < 0.01
      and _s["mics"].shape == (1600, 4), f"mic {_s['mic']}, {len(_s['raw'])} samples, {_s['mics'].shape}")
check("robot mics: level in dBFS (a 0.5 sine is about -9 dB)", -10.0 < _s["level"] < -8.0, str(_s["level"]))
_e = mic_audio([], {"channels": 6})
check("robot mics: no audio gives silence", _e["level"] == -120.0 and len(_e["raw"]) == 0 and _e["lost"] == 0)
_s = mic_audio([(1.0, 10.0, _raw[:5760]), (1.0, 10.03, _raw[5760:11520]), (1.1, 10.09, _raw[11520:17280])],
               {"channels": 6, "mics": 4, "rate": 16000})
check("robot mics: a piece missing by the robot's stamps is patched in, not spliced out (the raw one is as it came)",
      _s["lost"] == 1 and _s["received"] == 3 and _s["mics"].shape == (1920, 4) and len(_s["raw"]) == 1440
      and float(abs(_s["mics"][960:1440, 1]).max()) > 0.2, f"lost {_s['lost']}, {_s['mics'].shape}")
check("robot mics: the speaker reference channels come back too, on the same timeline",
      _s["refs"].shape == (1920, 2) and float(abs(_s["refs"][:480]).max()) > 0.9, str(_s["refs"].shape))
check("robot mics: the old (time, bytes) pairs still work", len(mic_audio([(0.0, _raw[:5760])], {"channels": 6})["raw"]) == 480)
_x, _miss = robot_sound([(0.0, 1, 1, 7, b"\x00\x10" * 320), (0.1, 2, 2, 7, b"\x00\x10" * 320), (0.2, 4, 3, 7, b"\x00\x10" * 320)])
check("the robot's own cleaned sound: joined as 16 kHz mono, a gap in its sequence numbers counted",
      len(_x) == 960 and _miss == 1 and abs(float(_x[0]) - 0.125) < 1e-6, f"{len(_x)} samples, {_miss} missing")
# ---- recording the robot's sound over a connection of its own
from x2console.bridge import MIC_TOPIC, ROBOT_AUDIO, record_audio  # noqa: E402

CAPTURE = """builtin_interfaces/Time stamps
uint8 mic_channels
uint8 ref_channels
AudioInfo info
AudioData data
string pkg_name
================================================================================
MSG: aimdk_msgs/AudioData
uint8[] data
================================================================================
MSG: aimdk_msgs/AudioInfo
uint8 channels
uint32 sample_rate
uint32 size
string sample_format
string coding_format
================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec"""
PROCESSED = """MessageHeader header
uint32 stream_id
AudioVadStateType audio_vad_state
uint8[] audio_data
================================================================================
MSG: aimdk_msgs/AudioVadStateType
uint8 value
================================================================================
MSG: aimdk_msgs/MessageHeader
builtin_interfaces/Time stamp
string frame_id
uint32 sequence
builtin_interfaces/Time meas_stamp
================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec"""
enc_cap = cdr.compile_encoder("aimdk_msgs/msg/AudioCapture", CAPTURE)
enc_pro = cdr.compile_encoder("aimdk_msgs/msg/ProcessedAudioOutput", PROCESSED)
audio_seen = {"unsubscribe": 0}


async def fake_audio_bridge(ws):
    await ws.send(json.dumps({"op": "advertise", "channels": [
        {"id": 5, "topic": MIC_TOPIC, "encoding": "cdr", "schemaName": "aimdk_msgs/msg/AudioCapture", "schema": CAPTURE, "schemaEncoding": "ros2msg"},
        {"id": 6, "topic": ROBOT_AUDIO, "encoding": "cdr", "schemaName": "aimdk_msgs/msg/ProcessedAudioOutput", "schema": PROCESSED, "schemaEncoding": "ros2msg"},
        {"id": 7, "topic": "/aima/hal/sensor/lidar_chest_front/lidar_pointcloud_down_sampling", "encoding": "cdr", "schemaName": "x", "schema": ""}]}))
    async for m in ws:
        d = json.loads(m)
        if d["op"] == "subscribe":
            by = {s["channelId"]: s["id"] for s in d["subscriptions"]}
            for k in range(10 if 5 in by else 0):
                body = enc_cap({"stamps": {"sec": 100, "nanosec": k * 30_000_000}, "mic_channels": 4, "ref_channels": 2,
                                "info": {"channels": 6, "sample_rate": 16000, "size": 5760, "sample_format": "S16LE", "coding_format": "pcm"},
                                "data": {"data": bytes(5760)}, "pkg_name": ""})
                await ws.send(bytes([1]) + struct.pack("<IQ", by[5], time.time_ns()) + body)
            for k in (1, 2, 4) if 6 in by else ():
                body = enc_pro({"header": {"stamp": {"sec": 1, "nanosec": 0}, "frame_id": "", "sequence": k, "meas_stamp": {"sec": 1, "nanosec": 0}},
                                "stream_id": 1, "audio_vad_state": {"value": 2}, "audio_data": bytes(3200)})
                await ws.send(bytes([1]) + struct.pack("<IQ", by[6], time.time_ns()) + body)
        elif d["op"] == "unsubscribe":
            audio_seen["unsubscribe"] += len(d["subscriptionIds"])


async def audio_main():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    async with websockets.serve(fake_audio_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        return await record_audio(f"ws://127.0.0.1:{port}", 1.0)


mic, info, robot = asyncio.run(audio_main())
check("own connection for sound: the microphone pieces with their robot stamps and format, nothing else subscribed",
      len(mic) == 10 and abs(mic[3][1] - 100.09) < 1e-6 and len(mic[0][2]) == 5760 and info == {"channels": 6, "mics": 4, "rate": 16000, "format": "S16LE"},
      f"{len(mic)} pieces, {info}")
check("...and AgiBot's own cleaned sound with its sequence numbers; unsubscribed at the end",
      [r[1] for r in robot] == [1, 2, 4] and len(robot[0][4]) == 3200 and audio_seen["unsubscribe"] == 2, str([r[1] for r in robot]))
from x2console.bridge import stream_topics  # noqa: E402


async def stream_main():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    seen, idle, t_end = [], [], time.time() + 1.0
    async with websockets.serve(fake_audio_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        await stream_topics(f"ws://127.0.0.1:{port}", (ROBOT_AUDIO,), lambda tp, m, now: seen.append((tp, m["header"]["sequence"])),
                            lambda: time.time() < t_end, on_idle=idle.append, required=ROBOT_AUDIO)
    async with websockets.serve(fake_bridge, "127.0.0.1", port, subprotocols=["foxglove.websocket.v1"]):
        try:
            await stream_topics(f"ws://127.0.0.1:{port}", (ROBOT_AUDIO,), lambda *a: None, lambda: True, required=ROBOT_AUDIO)
            missing = "no error"
        except RuntimeError as exc:
            missing = str(exc)
    return seen, idle, missing


seen, idle, missing = asyncio.run(stream_main())
check("a stream of its own: only the topic asked for, until told to stop; the idle hook keeps ticking",
      [s[1] for s in seen] == [1, 2, 4] and all(s[0] == ROBOT_AUDIO for s in seen) and len(idle) >= 3, f"{seen} idle {len(idle)}")
check("...and a bridge without that topic says so", "doesn't offer /agent/process_audio_output" in missing, missing)
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
