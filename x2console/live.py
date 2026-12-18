"""Live robot state from the X2's MQTT broker (SOC0 :1883). SUBSCRIBE ONLY - never publishes.

The robot publishes the AimRT channels its own app uses. Payload:
    [u8 len]"pb" [u8 n] ([u16le klen] key [u16le vlen] value)*  protobuf
Protobuf is decoded generically (no .proto files). Hand/joint (kinematics) channels are ignored.
Field meanings below were inferred from live data on firmware v1.0.0.31.
"""
import json
import math
import socket
import struct
import threading
import time
import urllib.parse

SKIP = ("hand_state", "/joint/", "%2Fjoint%2F")
MAIN_STATES = {0: "IDLE", 1: "RELOCALIZATION", 2: "MAPPING", 3: "FIX_LINE_INTRO", 4: "RECORDING_PATH", 5: "PILOT"}
SLAM_STATES = {0: "IDLE", 1: "RELOCALIZATION", 2: "MAPPING", 3: "LOCALIZATION"}
# The MQTT connection: no first byte of a packet within IDLE_S = idle (time to check the address and the keep-alive).
# Once a packet has begun, the rest must come within PACKET_S, else the connection is broken (reading on would
# take the middle of that packet for the next one). Nothing at all for SILENT_S - not even the broker's answer to the
# keep-alive ping sent every PING_S - means a dead connection. Either way: offline, then reconnect.
IDLE_S, PACKET_S, PING_S, SILENT_S = 1.0, 10.0, 20.0, 45.0
MAX_PACKET = 16 * 1024 * 1024                 # a longer packet is not the robot's: the stream is out of step


# ------------------------------------------------------------------ decoding
def _varint(b, i):
    v = s = 0
    while True:
        c = b[i]; i += 1
        v |= (c & 0x7F) << s; s += 7
        if not c & 0x80:
            return v, i


def _bytes_value(x, depth):
    if x[:8] == b"\x89PNG\r\n\x1a\n":
        return {"$png": x}
    if x[:3] == b"\xff\xd8\xff":
        return {"$jpeg": x}
    try:
        t = x.decode("utf-8")
        if all(ch.isprintable() or ch in "\n\r\t" for ch in t):
            if t[:1] in "{[":
                try:
                    return json.loads(t)
                except ValueError:
                    pass
            return t
    except UnicodeDecodeError:
        pass
    if depth < 6:
        sub = pb_decode(x, depth + 1)
        if sub is not None:
            return sub
    return {"$bytes": len(x)}


def pb_decode(b, depth=0):
    """Generic protobuf -> {field_number: value}; repeated fields become lists. None if not protobuf."""
    out, i = {}, 0
    try:
        while i < len(b):
            key, i = _varint(b, i)
            fn, wt = key >> 3, key & 7
            if fn == 0:
                return None
            if wt == 0:
                v, i = _varint(b, i)
            elif wt == 1:
                v = struct.unpack_from("<d", b, i)[0]; i += 8
            elif wt == 5:
                v = struct.unpack_from("<f", b, i)[0]; i += 4
            elif wt == 2:
                n, i = _varint(b, i)
                if i + n > len(b):
                    return None
                v = _bytes_value(b[i:i + n], depth); i += n
            else:
                return None
            k = str(fn)
            if k in out:
                out[k] = out[k] + [v] if isinstance(out[k], list) else [out[k], v]
            else:
                out[k] = v
        return out if i == len(b) else None
    except (IndexError, struct.error):
        return None


def aimrt_split(b):
    i = 0
    n = b[i]; i += 1
    ser = b[i:i + n].decode(errors="replace"); i += n
    cnt = b[i]; i += 1
    for _ in range(cnt):
        kl = int.from_bytes(b[i:i + 2], "little"); i += 2 + kl
        vl = int.from_bytes(b[i:i + 2], "little"); i += 2 + vl
    return ser, b[i:]


def decode_message(topic, payload):
    parts = topic.split("/")
    channel = urllib.parse.unquote(parts[2]) if len(parts) > 2 else topic
    mtype = urllib.parse.unquote(parts[3]) if len(parts) > 3 else ""
    ser, msg = aimrt_split(payload)
    if ser == "json":
        data = json.loads(msg.decode("utf-8"))
    else:
        data = pb_decode(msg) or {}
        if isinstance(data.get("3"), (dict, list)) and isinstance(data.get("1"), str):   # RobotInfoHeartBeat
            data = {"source": data["1"], "type": data.get("2"), "data": data["3"]}
    return channel, mtype, data


def _pt(p):
    p = p if isinstance(p, dict) else {}
    return float(p.get("1", 0) or 0), float(p.get("2", 0) or 0)


def _as_list(v):
    return v if isinstance(v, list) else ([v] if v else [])


def parse_current_pose(d):
    """/loc_tele/current_pose (aimdk.protocol.PubCurrentPose, ~5 Hz): the robot's localized pose on its working map,
    sent to the AgiBot app. Fields seen 2026-12-14: 2 = pose {1 position {x, y, z}, 2 orientation {x, y, z, w}},
    3 = map pixel {1 {u, v}, 2 angle}. Zero values are left out by protobuf. Returns {x, y, yaw} or None."""
    pose = d.get("2") if isinstance(d, dict) else None
    if not isinstance(pose, dict):
        return None
    pos = pose.get("1") if isinstance(pose.get("1"), dict) else {}
    ori = pose.get("2") if isinstance(pose.get("2"), dict) else {}
    try:
        x, y = float(pos.get("1", 0.0)), float(pos.get("2", 0.0))
        qx, qy, qz, qw = (float(ori.get(k, 0.0)) for k in ("1", "2", "3", "4"))
    except (TypeError, ValueError):
        return None
    n = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if not (math.isfinite(x) and math.isfinite(y)) or not 0.5 < n < 1.5:
        return None
    yaw = math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz))
    return {"x": x, "y": y, "yaw": yaw}


def parse_realtime_map(d):
    """aimdk.protocol.Map2DRealtimeMapData -> dict (pixel coordinates of the PNG)."""
    info, pose = d.get("3") or {}, d.get("1") or {}
    origin = _pt((info.get("4") or {}).get("1"))
    robot = None
    if isinstance(pose, dict) and pose.get("1"):
        x, y = _pt(pose["1"])
        robot = (x, y, float(pose.get("2", 0) or 0))
    png = d.get("6", {}).get("$png") if isinstance(d.get("6"), dict) else None
    return {"png": png, "res": float(info.get("1", 20) or 20), "w": int(info.get("2", 0) or 0),
            "h": int(info.get("3", 0) or 0), "ox": origin[0], "oy": origin[1], "robot": robot,
            "points": [_pt(p) for p in _as_list(d.get("4"))], "path": [_pt(p) for p in _as_list(d.get("5"))]}


# -------------------------------------------------------------------- state
class LiveState:
    def __init__(self):
        self.lock = threading.Lock()
        self.status, self.error = "starting", ""
        self.mode = self.control = self.robot_state = ""
        self.battery = None
        self.task = {}
        self.build_progress = None
        self.realtime = None
        self.realtime_at = 0.0
        self.channels = {}
        self.last_at = 0.0
        self.robot_pose = None        # {x, y, yaw, at} from /loc_tele/current_pose

    def snapshot(self):
        with self.lock:
            return {"status": self.status, "error": self.error, "mode": self.mode, "control": self.control,
                    "robot_state": self.robot_state, "battery": self.battery, "task": dict(self.task),
                    "build_progress": self.build_progress, "realtime": self.realtime, "realtime_at": self.realtime_at,
                    "channels": dict(self.channels), "last_at": self.last_at,
                    "robot_pose": dict(self.robot_pose) if self.robot_pose else None}

    def apply(self, channel, mtype, data):
        now = time.time()
        with self.lock:
            self.channels[channel] = (mtype, now)
            self.last_at = now
            if channel == "robot_state" and isinstance(data.get("data"), dict):
                # robot_state multiplexes several sources (mc state, 5G status, ...); only McCommonState has the mode
                d = data["data"]
                if isinstance(d.get("action_info"), dict):
                    self.mode = d["action_info"].get("action_desc", "") or self.mode
                    self.control = (d.get("input_source") or {}).get("name", "") or self.control
            elif channel == "app_task_master_robot_info" and isinstance(data.get("1"), dict):
                b = data["1"].get("8")
                if isinstance(b, (int, float)) and 0 <= b <= 100:
                    self.battery = float(b)           # inferred: battery percent
                if isinstance(data["1"].get("7"), str):
                    self.robot_state = data["1"]["7"]
            elif channel == "app_task_master_state" and isinstance(data.get("data"), dict):
                self.task = data["data"]
            elif channel == "/loc_tele/current_pose":
                p = parse_current_pose(data)
                if p:
                    self.robot_pose = p | {"at": now}
            elif channel == "/aima/mm/building_process":
                self.build_progress = data.get("2", data.get("1"))
            elif "Map2DRealtimeMapData" in mtype:
                self.realtime = parse_realtime_map(data)
                self.realtime_at = now


# --------------------------------------------------------------- MQTT client
def _enc_str(s):
    b = s.encode()
    return struct.pack("!H", len(b)) + b


def _enc_len(n):
    out = bytearray()
    while True:
        d, n = n % 128, n // 128
        out.append(d | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _recv_exact(sock, n):
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("broker closed the connection")
        data += chunk
    return bytes(data)


def _read_packet(sock, first=None):
    """One MQTT packet -> (header byte, body). first: its header byte when the caller has read it already.
    Raises ConnectionError for a length MQTT can't have or one over MAX_PACKET (the stream is out of step)."""
    h = _recv_exact(sock, 1)[0] if first is None else first
    length, mult = 0, 1
    for _ in range(4):                                # MQTT: at most 4 length bytes
        d = _recv_exact(sock, 1)[0]
        length += (d & 127) * mult
        mult *= 128
        if not d & 128:
            break
    else:
        raise ConnectionError("the robot's MQTT broker sent a malformed packet - reconnecting")
    if length > MAX_PACKET:
        raise ConnectionError(f"the robot's MQTT broker sent a {length} byte packet - reconnecting")
    return h, _recv_exact(sock, length)


class LiveClient:
    """Background thread: anonymous MQTT subscribe to /channel/#, feeding LiveState. Never publishes.

    address is "IP:PORT" or a function returning it: then a changed address (Settings: LAN cable <-> robot Wi-Fi)
    is picked up within a second, without restarting the console."""

    def __init__(self, state: LiveState, address):
        self.state = state
        self.address = address if callable(address) else (lambda: address)
        self.stop_flag = threading.Event()
        self.connected = False        # the current session got past CONNECT (then a lost connection is retried soon)

    def _hostport(self):
        host, port = self.address().rsplit(":", 1)
        return host, int(port)

    def start(self):
        threading.Thread(target=self._run, name="x2-mqtt", daemon=True).start()

    def _set(self, status, error=""):
        with self.state.lock:
            self.state.status, self.state.error = status, error

    def _run(self):
        backoff = 2
        while not self.stop_flag.is_set():
            addr = self.address()
            self.connected = False
            try:
                self._session()
            except Exception as exc:
                self._set("offline", f"MQTT {addr}: {exc.__class__.__name__}: {exc}")
            if self.connected:                              # it was online: a dropped connection is retried soon
                backoff = 2
            end = time.time() + backoff                     # wait before retrying - at once if the address changed
            while time.time() < end and not self.stop_flag.is_set() and self.address() == addr:
                self.stop_flag.wait(0.5)
            backoff = 2 if self.address() != addr else min(backoff * 2, 30)

    def _session(self):
        addr = self.address()
        sock = socket.create_connection(self._hostport(), timeout=5)
        try:
            body = _enc_str("MQTT") + bytes([4, 0x02]) + struct.pack("!H", 30) + _enc_str(f"x2-console-ro-{int(time.time())}")
            sock.sendall(bytes([0x10]) + _enc_len(len(body)) + body)          # CONNECT (anonymous, clean session)
            h, d = _read_packet(sock)
            if h >> 4 != 2 or len(d) < 2 or d[1] != 0:
                raise ConnectionError("broker refused the connection")
            sub = struct.pack("!H", 1) + _enc_str("/channel/#") + bytes([0])
            sock.sendall(bytes([0x82]) + _enc_len(len(sub)) + sub)            # SUBSCRIBE (read-only)
            self.connected = True
            self._set("online")
            sock.settimeout(IDLE_S)
            last_ping = last_rx = time.time()
            while not self.stop_flag.is_set():
                if self.address() != addr:                                    # Settings changed the address
                    return
                now = time.time()
                if now - last_rx > SILENT_S:
                    raise ConnectionError(f"nothing from the robot's MQTT broker for {SILENT_S:g} s - reconnecting")
                if now - last_ping > PING_S:
                    sock.sendall(bytes([0xC0, 0]))                            # PINGREQ keep-alive (the broker answers)
                    last_ping = now
                try:
                    first = sock.recv(1)
                except socket.timeout:
                    continue                                                  # idle: no packet has begun
                if not first:
                    raise ConnectionError("broker closed the connection")
                sock.settimeout(PACKET_S)                                     # a packet has begun: the rest must come
                try:
                    h, d = _read_packet(sock, first[0])
                except socket.timeout as exc:
                    raise ConnectionError("the robot's MQTT broker stopped in the middle of a message - reconnecting") from exc
                sock.settimeout(IDLE_S)
                last_rx = time.time()
                if h >> 4 != 3:                                               # not a PUBLISH (PINGRESP, SUBACK ...)
                    continue
                tl = struct.unpack("!H", d[:2])[0]
                topic = d[2:2 + tl].decode(errors="replace")
                qos = (h >> 1) & 3
                payload = d[2 + tl + (2 if qos else 0):]
                if qos == 1:
                    sock.sendall(bytes([0x40, 2]) + d[2 + tl:4 + tl])       # PUBACK (protocol requirement)
                if any(s in topic for s in SKIP):
                    continue
                try:
                    self.state.apply(*decode_message(topic, payload))
                except Exception:
                    pass
        finally:
            try:
                sock.sendall(bytes([0xE0, 0]))
            except OSError:
                pass
            sock.close()
