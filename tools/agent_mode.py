"""The robot assistant's run mode (AgiBot's agent), read or set through the camera bridge.

Run from the project folder, with the console's Python:
  .venv\\Scripts\\python.exe tools\\agent_mode.py                 read the settings: language, run mode, ... (changes nothing)
  .venv\\Scripts\\python.exe tools\\agent_mode.py only_voice      set the run mode, then read it back
  .venv\\Scripts\\python.exe tools\\agent_mode.py normal          back to the assistant answering

Run modes (aimdk_msgs/AgentPropertyIdType, the robot's own comment): normal - the voice assistant and its speech
recognition; only_voice - only the noise-cleaned sound is provided (the assistant doesn't answer); no_voice - the agent
is off and no sound is captured at all. Only the run mode is ever set. Needs the bridge started with the robot's
message types (the console's Joints page shows the command).
"""
import argparse
import asyncio
import json
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import websockets  # noqa: E402

from x2console import cdr  # noqa: E402

GET = "/aimdk_5Fmsgs/srv/GetAgentPropertiesRequest"
SET = "/aimdk_5Fmsgs/srv/SetAgentPropertiesRequest"
RUN_MODE = 2
MODES = ("normal", "only_voice", "no_voice")
KEYS = {1: "language", 2: "run mode", 3: "greet", 4: "head follow", 5: "duplex timeout (s)", 6: "environment",
        7: "welcome", 8: "site", 9: "languages"}
HDR = {"header": {"stamp": {"sec": 0, "nanosec": 0}}}


def codecs(svc):
    req = (svc.get("request") or {}).get("schema") or svc.get("requestSchema")
    rsp = (svc.get("response") or {}).get("schema") or svc.get("responseSchema")
    return cdr.compile_encoder(svc["type"] + "_Request", req), cdr.compile(svc["type"] + "_Response", rsp)


async def call(ws, svc, request, call_id):
    enc, dec = codecs(svc)
    await ws.send(bytes([2]) + struct.pack("<III", int(svc["id"]), call_id, 3) + b"cdr" + enc(request))
    end = time.time() + 8
    while time.time() < end:
        m = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
        if isinstance(m, bytes) and m[0] == 3 and struct.unpack_from("<I", m, 5)[0] == call_id:
            return dec(m[13 + struct.unpack_from("<I", m, 9)[0]:], 0)
        if isinstance(m, str):
            d = json.loads(m)
            if d.get("op") == "serviceCallFailure" and d.get("callId") == call_id:
                raise RuntimeError(d.get("message"))
    raise RuntimeError("the robot did not answer within 8 s")


async def main(url, mode):
    async with websockets.connect(url, subprotocols=["foxglove.websocket.v1"], max_size=None, open_timeout=5) as ws:
        svcs, end = {}, time.time() + 5
        while time.time() < end and len(svcs) < 2:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            if isinstance(m, str):
                d = json.loads(m)
                if d.get("op") == "advertiseServices":
                    svcs.update({s["name"]: s for s in d["services"] if s["name"] in (GET, SET)})
        if GET not in svcs or (mode and SET not in svcs):
            raise SystemExit("The bridge doesn't offer the agent's services - start it with the robot's message types")

        async def show(label, call_id):
            r = await call(ws, svcs[GET], {"header": HDR, "property_ids": [{"value": k} for k in KEYS]}, call_id)
            props = {p["key"]["value"]: p["value"] for p in r["contents"]["properties"]}
            print(f"{label}: " + ", ".join(f"{KEYS[k]} {props[k]!r}" for k in KEYS if props.get(k)))
            return props

        before = await show("now  ", 1)
        if not mode:
            return
        if before.get(RUN_MODE) == mode:
            print(f"run mode is already {mode} - nothing sent")
            return
        r = await call(ws, svcs[SET], {"header": HDR, "contents": {"properties": [{"key": {"value": RUN_MODE}, "value": mode}]}}, 2)
        h = r["header"]
        print(f"set run mode {before.get(RUN_MODE)!r} -> {mode!r}: status {h['status']['value']} ({h.get('message', '')}), "
              f"code {h['header'].get('code')}")
        await asyncio.sleep(1.0)
        await show("after", 3)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", nargs="?", choices=MODES, help="set this run mode (leave out to only read)")
    ap.add_argument("--url", default="ws://10.0.1.40:8765", help="the camera bridge")
    a = ap.parse_args()
    asyncio.run(main(a.url, a.mode))
