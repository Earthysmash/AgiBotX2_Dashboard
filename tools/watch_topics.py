"""Read-only: watch the robot's voice / assistant topics through the bridge and print every message as it arrives,
to see what the robot does when someone says its wake word ("Lingxi Lingxi"). It only subscribes; nothing is sent
to the robot.

    C:\\X2\\X2Console\\.venv\\Scripts\\python.exe -u tools\\watch_topics.py [--host 10.0.1.40] [--minutes 10] [--match words]

Topics are picked by words in their name or message type (--match, comma-separated). A message is printed only
when it differs from the topic's previous one (times and stamps aside); the microphones and repeats are only counted,
every few seconds. The face screen's idle animations and the bridge's own log lines are left out.
"""
import argparse
import asyncio
import json
import re
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import websockets  # noqa: E402

from x2console import cdr  # noqa: E402

WORDS = "agent,interaction,audio,voice,asr,tts,wake,speech,dialog,chat,nlp,llm,hri,face,greet,emotion,expression,sound"
SKIP = re.compile(r"(image|camera|pointcloud|lidar|depth|/compressed|h265|grid_map|costmap)", re.I)
SUMMARY_S = 10.0
COUNT_ONLY = ("/aima/hal/audio/capture",)        # the raw microphones: 30+ messages a second
VOLATILE = re.compile(r"(stamps?|sec|nanosec|time_to_end_ms|sequence|meas_stamp)=[^,}]*")
TEXT = re.compile(r"[\w\u0e00-\u0e7f\u3000-\u9fff\uff00-\uffef .,!?:;'\"()\-/]{2,}")


def short(v, depth=0):
    """A compact, readable form of a decoded message."""
    if isinstance(v, dict):
        parts = [f"{k}={short(x, depth + 1)}" for k, x in v.items() if k not in ("header",) or depth > 0]
        return "{" + ", ".join(parts) + "}"
    if isinstance(v, (bytes, bytearray)):
        found = [t.strip() for t in TEXT.findall(bytes(v).decode("utf-8", "ignore")) if len(t.strip()) >= 2]
        return f"<{len(v)} bytes{': ' + ' | '.join(found[:6]) if found and len(v) < 4000 else ''}>"
    if isinstance(v, list):
        if len(v) > 8 and all(isinstance(x, (int, float)) for x in v):
            return f"<{len(v)} numbers>"
        return "[" + ", ".join(short(x, depth + 1) for x in v[:8]) + (", …" if len(v) > 8 else "") + "]"
    if isinstance(v, str):
        return repr(v[:160])
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v)


def stamp(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="10.0.1.40")
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--match", default=WORDS)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    words = [w.strip().lower() for w in args.match.split(",") if w.strip()]
    async with websockets.connect(f"ws://{args.host}:8765", subprotocols=["foxglove.websocket.v1"], max_size=None,
                                  open_timeout=8) as ws:
        chans, end = {}, time.time() + 4
        while time.time() < end:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=1.5)
            except asyncio.TimeoutError:
                break
            if isinstance(m, str) and json.loads(m).get("op") == "advertise":
                for c in json.loads(m)["channels"]:
                    chans[c["topic"]] = c
        picked = {t: c for t, c in sorted(chans.items())
                  if any(w in (t + " " + c["schemaName"]).lower() for w in words) and not SKIP.search(t)}
        print(f"{len(chans)} topics on the robot; watching {len(picked)} (read-only):")
        for t, c in picked.items():
            print(f"  {t}  [{c['schemaName']}]")
        subs = {i + 1: c for i, c in enumerate(picked.values())}
        dec = {}
        await ws.send(json.dumps({"op": "subscribe", "subscriptions": [{"id": i, "channelId": c["id"]} for i, c in subs.items()]}))
        print(f"\nlistening for {args.minutes:.0f} min - say the wake word now. Ctrl-C stops.\n", flush=True)
        last_body, counts, last_summary = {}, {}, time.time()
        stop = time.time() + args.minutes * 60
        while time.time() < stop:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                m = None
            now = time.time()
            if isinstance(m, bytes) and m[0] == 1:
                sid = struct.unpack_from("<I", m, 1)[0]
                c = subs.get(sid)
                if c:
                    topic = c["topic"]
                    counts[topic] = counts.get(topic, 0) + 1
                    if topic not in COUNT_ONLY:
                        try:
                            if sid not in dec:
                                dec[sid] = cdr.compile(c["schemaName"], c.get("schema", ""), c.get("schemaEncoding", "ros2msg"))
                            msg = dec[sid](m, 13)
                            body = short(msg)
                        except Exception as exc:  # noqa: BLE001 - show it and carry on
                            msg, body = {}, f"<couldn't decode: {exc.__class__.__name__}>"
                        quiet = (topic == "/rosout" and msg.get("name") in ("foxglove_bridge", "camera.camera")) or \
                                (topic.startswith("/face_ui_proxy") and "idle" in str(msg.get("e_path", "")))
                        key = VOLATILE.sub("", body)
                        if not quiet and key != last_body.get(topic):
                            last_body[topic] = key
                            print(f"{stamp(now)}  {topic}  {body[:700]}", flush=True)
            if now - last_summary >= SUMMARY_S:
                if counts:
                    print(f"{stamp(now)}  (last {SUMMARY_S:.0f} s: " + ", ".join(f"{t.rsplit('/', 1)[-1] or t} x{n}" for t, n in sorted(counts.items())) + ")", flush=True)
                counts, last_summary = {}, now
        await ws.send(json.dumps({"op": "unsubscribe", "subscriptionIds": list(subs)}))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("stopped")
