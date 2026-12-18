"""Read-only client for the robot's foxglove_bridge (Foxglove WebSocket protocol - the bridge the AgiBot Console uses).

It can only subscribe and unsubscribe, and answer the login request some AgiBot bridges send. It never advertises a
topic, publishes, or calls a service or a parameter: nothing this program does can move the robot or change a
setting. Every message to the bridge goes through ReadOnlyBridge.send(), which refuses anything else.
"""
from __future__ import annotations

import asyncio
import json
import struct
import time
from collections import deque

from . import cdr

SUBPROTOCOL = "foxglove.websocket.v1"
ALLOWED_OPS = frozenset({"subscribe", "unsubscribe", "login"})
RETRY_S = 3.0


class TopicStats:
    def __init__(self):
        self.count, self.bytes, self.last = 0, 0, None
        self._times = deque()

    def add(self, now, size):
        self.count += 1
        self.bytes += size
        self.last = now
        self._times.append(now)
        while self._times and self._times[0] < now - 5.0:
            self._times.popleft()

    def rate(self, now=None):
        """Messages per second over the last 5 s (0 when nothing came in the last 2 s)."""
        now = time.time() if now is None else now
        if not self._times or now - self._times[-1] > 2.0:
            return 0.0
        n = sum(1 for t in self._times if t >= now - 5.0)
        span = max(1.0, min(5.0, now - self._times[0]))
        return n / span


def _connect(url):
    import websockets
    return websockets.connect(url, subprotocols=[SUBPROTOCOL], max_size=None, open_timeout=5,
                              ping_interval=20, ping_timeout=20, compression=None)


class ReadOnlyBridge:
    def __init__(self, url, handlers, connect=_connect):
        self.url = url
        self.handlers = dict(handlers)              # topic -> fn(decoded message, PC receive time)
        self.status, self.detail = "starting", ""
        self.stats = {t: TopicStats() for t in self.handlers}
        self.topics_seen = 0
        self.errors = {}                            # topic -> last decode / handler problem
        self.connects = 0                           # sessions opened (more than 1 = the link dropped and came back)
        self.last_drop = ""                         # why the last session ended
        self._connect = connect
        self._stop = False

    def rate(self, topic):
        st = self.stats.get(topic)
        return round(st.rate(), 2) if st else 0.0

    def stop(self):
        self._stop = True

    async def send(self, ws, obj):
        """The only way a message leaves this program for the robot."""
        if obj.get("op") not in ALLOWED_OPS:
            raise PermissionError(f"read-only: refusing to send {obj.get('op')!r} to the robot")
        await ws.send(json.dumps(obj))

    async def run(self):
        """Connect, read, reconnect after RETRY_S - until stop()."""
        while not self._stop:
            try:
                self.status, self.detail = "connecting", self.url
                async with self._connect(self.url) as ws:
                    self.connects += 1
                    await self.session(ws)
                if self.status not in ("kicked",):
                    self.status, self.detail = "offline", "the bridge closed the connection"
                self.last_drop = f"{time.strftime('%H:%M:%S')} {self.detail}"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.status, self.detail = "offline", f"{exc.__class__.__name__}: {exc}"[:200]
                if self.connects:
                    self.last_drop = f"{time.strftime('%H:%M:%S')} {self.detail}"
            if self._stop:
                break
            await asyncio.sleep(RETRY_S)

    async def session(self, ws):
        self.status, self.detail = "connected", self.url
        channels, subs, decoders = {}, {}, {}       # channel id -> channel; subscription id -> channel; sid -> fn
        next_id = 1
        async for message in ws:
            if self._stop:
                return
            if isinstance(message, str):
                try:
                    m = json.loads(message)
                except ValueError:
                    continue
                op = m.get("op")
                if op == "login":                   # AgiBot's cobridge asks clients to identify (no credentials)
                    await self.send(ws, {"op": "login", "userId": "x2-onprem", "username": "X2 On-Prem (read-only)"})
                elif op == "kicked":                # another viewer took the bridge over
                    self.status, self.detail = "kicked", "another viewer took over the bridge"
                    return
                elif op == "advertise":
                    new, have = [], {c["topic"] for c in subs.values()}
                    for c in m.get("channels", []):
                        channels[c["id"]] = c
                        if c["topic"] in self.handlers and c.get("encoding") == "cdr" and c["topic"] not in have:
                            subs[next_id] = c
                            have.add(c["topic"])
                            new.append({"id": next_id, "channelId": c["id"]})
                            next_id += 1
                    self.topics_seen = len(channels)
                    if new:
                        await self.send(ws, {"op": "subscribe", "subscriptions": new})
                elif op == "unadvertise":
                    gone = set(m.get("channelIds", []))
                    for cid in gone:
                        channels.pop(cid, None)
                    for sid in [s for s, c in subs.items() if c["id"] in gone]:
                        del subs[sid]               # the bridge dropped it: nothing to unsubscribe
                        decoders.pop(sid, None)
                    self.topics_seen = len(channels)
                continue
            if len(message) < 13 or message[0] != 1:  # 1 = message data; nothing else is expected
                continue
            sid = struct.unpack_from("<I", message, 1)[0]
            c = subs.get(sid)
            if c is None:
                continue
            topic, now = c["topic"], time.time()
            self.stats[topic].add(now, len(message))
            try:
                if sid not in decoders:
                    decoders[sid] = cdr.compile(c["schemaName"], c.get("schema", ""), c.get("schemaEncoding", "ros2msg"))
                msg = decoders[sid](message, 13)
            except Exception as exc:
                self.errors[topic] = f"decode: {exc}"[:200]
                continue
            try:
                self.handlers[topic](msg, now)
            except Exception as exc:
                self.errors[topic] = f"{exc.__class__.__name__}: {exc}"[:200]
