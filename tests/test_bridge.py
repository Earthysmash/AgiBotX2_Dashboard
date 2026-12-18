"""The robot link is read-only: it subscribes to the wanted topics and can send nothing else; messages reach handlers."""
import asyncio
import inspect
import json
import struct

from harness import check, done
from onprem import bridge as br

SCHEMA = "string data"


def cdr_string(s):
    b = s.encode()
    return b"\x00\x01\x00\x00" + struct.pack("<I", len(b) + 1) + b + b"\x00"


def frame(sid, payload):
    return bytes([1]) + struct.pack("<I", sid) + struct.pack("<Q", 0) + payload


def channel(cid, topic, encoding="cdr"):
    return {"id": cid, "topic": topic, "encoding": encoding, "schemaName": "std_msgs/msg/String", "schema": SCHEMA,
            "schemaEncoding": "ros2msg"}


class FakeWS:
    """A bridge connection playing a script; items may be callables that build a message from what was sent."""

    def __init__(self, script):
        self.script, self.sent = list(script), []

    async def send(self, data):
        if not isinstance(data, str):
            raise AssertionError("binary data sent to the robot")
        self.sent.append(json.loads(data))

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0)
        if not self.script:
            raise StopAsyncIteration
        item = self.script.pop(0)
        return item(self) if callable(item) else item


def sub_id(ws, topic_channel):
    return next(s["id"] for m in ws.sent if m["op"] == "subscribe" for s in m["subscriptions"]
                if s["channelId"] == topic_channel)


got = []
b = br.ReadOnlyBridge("ws://test", {"/a": lambda m, t: got.append(("a", m)), "/b": lambda m, t: got.append(("b", m)),
                                    "/bad": lambda m, t: 1 / 0})
ws = FakeWS([
    json.dumps({"op": "serverInfo", "name": "foxglove_bridge"}),
    json.dumps({"op": "login"}),
    json.dumps({"op": "advertise", "channels": [channel(10, "/other"), channel(11, "/a"), channel(12, "/b", "json"),
                                                channel(13, "/bad")]}),
    lambda w: frame(sub_id(w, 11), cdr_string("hello")),
    frame(99, cdr_string("nobody asked")),
    b"\x02not a message",
    lambda w: frame(sub_id(w, 11), b"\x00\x01"),                     # truncated: a decode error, not a crash
    lambda w: frame(sub_id(w, 13), cdr_string("boom")),              # the handler fails: noted, not a crash
    json.dumps({"op": "unadvertise", "channelIds": [11]}),
    frame(1, cdr_string("after unadvertise")),
    "not json",
])
asyncio.run(b.session(ws))
ops = [m["op"] for m in ws.sent]
subs = [s["channelId"] for m in ws.sent if m["op"] == "subscribe" for s in m["subscriptions"]]
check("only subscribe / unsubscribe / login were sent", set(ops) <= br.ALLOWED_OPS, f"{ops}")
check("the login request is answered once", ops.count("login") == 1)
check("subscribes to the wanted CDR topics only", sorted(subs) == [11, 13], f"{subs}")
check("a message reaches its handler decoded", got == [("a", {"data": "hello"})], f"{got}")
check("decode and handler problems are noted, not fatal", "/a" in b.errors and "ZeroDivisionError" in b.errors.get("/bad", ""))
check("message counts per topic", b.stats["/a"].count == 2 and b.stats["/b"].count == 0)
check("status while the link is up", b.status == "connected" and b.topics_seen == 3)

for op in ("advertise", "publish", "unadvertise", "callService", "setParameters", "getParameters",
           "subscribeParameterUpdates", "subscribeConnectionGraph", "fetchAsset", None):
    try:
        asyncio.run(b.send(FakeWS([]), {"op": op}))
        refused = False
    except PermissionError:
        refused = True
    check(f"refuses to send {op!r}", refused)
src = inspect.getsource(br)
check("the only write to the socket is inside send()", src.count("ws.send(") == 1 and "send_binary" not in src)

k = br.ReadOnlyBridge("ws://test", {"/a": lambda m, t: None})
asyncio.run(k.session(FakeWS([json.dumps({"op": "kicked"}), json.dumps({"op": "advertise", "channels": [channel(1, "/a")]})])))
check("kicked by another viewer: stops reading", k.status == "kicked")

br.RETRY_S = 0.01
tries = []


class Refuse:
    def __init__(self, url):
        tries.append(url)
        if len(tries) >= 3:
            r.stop()

    async def __aenter__(self):
        raise OSError("connection refused")

    async def __aexit__(self, *exc):
        return False


r = br.ReadOnlyBridge("ws://10.0.1.40:8765", {"/a": lambda m, t: None}, connect=Refuse)
asyncio.run(asyncio.wait_for(r.run(), 5))
check("an unreachable robot: offline, retried, stoppable", r.status == "offline" and "refused" in r.detail and len(tries) == 3)
st = br.TopicStats()
for i in range(50):
    st.add(100.0 + i * 0.1, 10)
check("rate over the last seconds", abs(st.rate(105.0) - 10.0) < 0.5 and st.rate(110.0) == 0.0)

done()
