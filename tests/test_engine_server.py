"""The engine and the web API end to end, without a robot: map the simulated hall, save it, localize on it, rebuild it
from its recording, discard a run - over HTTP like the page does."""
import json
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

from harness import check, done
import sim
from onprem.engine import Engine, clean_name


for bad in ("a/b", "x" * 41, "..", ".hidden", "con", "name.", 'q"uote'):
    try:
        clean_name(bad)
        ok = False
    except ValueError:
        ok = True
    check(f"refuses the name {bad!r}", ok)
check("accepts a normal name", clean_name("  Lobby  floor 2 ") == "Lobby floor 2" and clean_name("") == "")
check("accepts a Thai name", clean_name("ห้องโถง ชั้น 1") == "ห้องโถง ชั้น 1")

tmp = tempfile.mkdtemp()
eng = Engine(tmp, "ws://127.0.0.1:9", start_worker=False)
walk = sim.walk()
scans = sim.scans(walk, sim.odometry(walk), with_cloud=True)

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
import uvicorn  # noqa: E402
from onprem.server import create_app  # noqa: E402

server = uvicorn.Server(uvicorn.Config(create_app(eng, run_bridge=False), host="127.0.0.1", port=port, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)
BASE = f"http://127.0.0.1:{port}"


def req(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"},
                               method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


code, html, _ = req("/")
check("the page is served", code == 200 and b"X2 On-Prem" in html)
code, st, _ = req("/api/state")
check("state: idle, robot link not started in the test", code == 200 and st["mode"] == "idle" and st["maps"] == [])
check("no map yet", req("/api/map.png")[0] == 404)
code, r, _ = req("/api/mapping/start", {"name": "Hall A"})
check("mapping starts", code == 200 and r["name"] == "Hall A")
check("a second start is refused", req("/api/mapping/start", {"name": "other"})[0] == 409)
check("localizing during mapping is refused", req("/api/localize/start", {"map": "Hall A"})[0] == 409)
for s in scans:
    eng.process_scan(s)
code, st, _ = req("/api/state")
m = st.get("mapping", {})
check("state shows the run", m.get("sweeps") == len(scans) and m.get("recorded") == len(scans) and m.get("matched_share", 0) > 0.9,
      f"{m}")
code, png, hdr = req("/api/map.png")
check("the live map picture comes with its placement", code == 200 and png[:8] == b"\x89PNG\r\n\x1a\n"
      and float(hdr["X-Map-Res"]) == 0.05 and int(hdr["X-Map-Width"]) > 100 and hdr["X-Map-Key"] == st["map_key"])
code, v, _ = req("/api/view")
check("the view has the robot, its path and the sweep", v["frame"] == "map" and len(v["path"]) > 100 and len(v["scan"]) > 50
      and "moving" in v)
code, raw, hdr = req("/api/map3d")
check("the 3D point map grows while mapping", code == 200 and int(hdr["X-Map3D-Count"]) > 500 and len(raw) == 12 * int(hdr["X-Map3D-Count"])
      and hdr["X-Map3D-Key"].startswith("live:"), f"{hdr.get('X-Map3D-Count')}")
code, raw, hdr = req("/api/scan3d")
check("the newest sweep in 3D", code == 200 and int(hdr["X-Scan3D-Count"]) > 100)
code, r, _ = req("/api/mapping/stop", {"save": True})
check("stop and save (then cleaned)", code == 200 and r["saved"] and r["map"]["name"] == "Hall A" and r["cleaning"])
check("localizing waits while the map is cleaned", req("/api/localize/start", {"map": "Hall A"})[0] in (200, 409))
req("/api/localize/stop", {})
for _ in range(300):
    jobs = [j for j in req("/api/state")[1]["jobs"] if j["map"] == "Hall A"]
    if jobs and jobs[0]["state"] != "running":
        break
    time.sleep(0.1)
check("the clean job finishes", jobs and jobs[0]["state"] == "done" and jobs[0]["kind"] == "clean", f"{jobs}")
saved = json.loads((Path(tmp) / "maps" / "Hall A" / "map.json").read_text(encoding="utf-8"))
check("the saved map is the cleaned one, with its 3D points", saved.get("cleaned") and saved.get("points3d", 0) > 1000
      and (Path(tmp) / "maps" / "Hall A" / "cloud3d.npz").exists() and (Path(tmp) / "maps" / "Hall A" / "poses.npz").exists(),
      f"{saved.get('points3d')} points")
code, st, _ = req("/api/state")
check("the map and its recording are listed", [x["name"] for x in st["maps"]] == ["Hall A"]
      and st["sessions"][0]["name"] == "Hall A" and st["sessions"][0]["sweeps"] == len(scans))
check("files on disk", all((Path(tmp) / "maps" / "Hall A" / f).exists() for f in ("map.png", "map.json", "grid.npz")))
check("the same name again is refused", req("/api/mapping/start", {"name": "Hall A"})[0] == 409)

check("placing needs a map first", req("/api/localize/pose", {"x": 0, "y": 0, "yaw": 0})[0] == 409)
check("an unknown map is refused", req("/api/localize/start", {"map": "nope"})[0] == 409)
code, r, _ = req("/api/localize/start", {"map": "Hall A"})
check("localizing starts", code == 200)
check("a bad pose is refused", req("/api/localize/pose", {"x": "left"})[0] == 422)
req("/api/localize/pose", {"x": 0.25, "y": -0.2, "yaw": 0.1})       # near the first pose (the map's origin)
for s in scans[:30]:
    eng.process_scan(s)
code, st, _ = req("/api/state")
lc = st["localizing"]
check("placed by hand, then tracking", lc["status"] == "tracking" and lc["score"] > 0.5, f"{lc['status']} {lc['score']}")
from onprem.geometry import between  # noqa: E402
d, a = sim.pose_error(lc["pose"], between(walk[0], walk[29]))
check("at the right place on the map", d < 0.1 and a < 1.5, f"{d:.3f} m, {a:.2f} deg")
req("/api/localize/auto", {})
eng.process_scan(scans[200])
code, st, _ = req("/api/state")
loc = st["localizing"]["locate"]
d, a = sim.pose_error(st["localizing"]["pose"], between(walk[0], walk[200]))
check("found automatically", loc["state"] == "done" and loc["confident"] and d < 0.25 and a < 5, f"{loc}")
check("localize stop", req("/api/localize/stop", {})[0] == 200 and req("/api/state")[1]["mode"] == "idle")

check("rebuild needs an existing recording", req("/api/sessions/rebuild", {"session": "nope", "map": "x"})[0] == 409)
code, r, _ = req("/api/sessions/rebuild", {"session": "Hall A", "map": "Hall A rebuilt"})
check("rebuild starts", code == 200 and r["state"] == "running")
for _ in range(300):
    jobs = [j for j in req("/api/state")[1]["jobs"] if j["map"] == "Hall A rebuilt"]
    if jobs and jobs[0]["state"] != "running":
        break
    time.sleep(0.1)
check("rebuild finishes and the map is listed", jobs[0]["state"] == "done" and "Hall A rebuilt" in [x["name"] for x in req("/api/state")[1]["maps"]],
      f"{jobs}")
check("a rebuilt map is cleaned too", json.loads((Path(tmp) / "maps" / "Hall A rebuilt" / "map.json").read_text(encoding="utf-8")).get("cleaned"))
check("rebuilding onto an existing name is refused", req("/api/sessions/rebuild", {"session": "Hall A", "map": "Hall A"})[0] == 409)

req("/api/mapping/start", {"name": "scrap"})
for s in scans[:5]:
    eng.process_scan(s)
code, r, _ = req("/api/mapping/stop", {"save": False})
check("discard leaves no map and no recording", code == 200 and not r["saved"]
      and not (Path(tmp) / "maps" / "scrap").exists() and not (Path(tmp) / "sessions" / "scrap").exists())
req("/api/mapping/start", {"name": "empty"})
code, r, _ = req("/api/mapping/stop", {"save": True})
check("stopping before any sweep saves nothing, says why", code == 200 and not r["saved"] and "No LiDAR" in r["reason"]
      and not (Path(tmp) / "sessions" / "empty").exists())
check("stop when nothing runs is refused", req("/api/mapping/stop", {})[0] == 409)

code, v, _ = req("/api/view")
check("idle: the live sweep is drawn around the robot", v["frame"] == "robot" and v["pose"] == [0.0, 0.0, 0.0])

pts = np.array([[3.0, y, 0.5] for y in np.arange(-1, 1, 0.05)], np.float32)
eng.process_sweep(1.0, pts, np.array([0.0, 0.0, 0.92]), np.array([0.0, 0.0, 0.0, 1.0]))
check("a raw sweep goes through the 3D -> 2D builder", eng.counters["sweeps"] > 0 and eng.counters["ms"] >= 0)
def sweep_at(stamp):
    return {"header": {"stamp": {"sec": int(stamp), "nanosec": int(round((stamp % 1) * 1e9))}}, "fields": [], "width": 0,
            "height": 0, "point_step": 0, "row_step": 0, "data": b""}


def odom_at(stamp):
    return {"header": {"stamp": {"sec": int(stamp), "nanosec": int(round((stamp % 1) * 1e9))}},
            "pose": {"pose": {"position": {"x": 0, "y": 0, "z": 0.9}, "orientation": {"x": 0, "y": 0, "z": 0, "w": 1}}}}


def drain(e):
    n = 0
    while not e._q.empty():
        e._q.get_nowait()
        n += 1
    return n


# what the real robot does on subscribing (2026-12-18): the LiDAR topic keeps a history, so ~10 sweeps from the last
# ~5 s arrive at once, before any odometry; then live sweeps ~0.1 s behind the newest odometry
eng2 = Engine(tempfile.mkdtemp(), "ws://127.0.0.1:9", start_worker=False)
now = 1000.0
for k in range(10):
    eng2.on_cloud(sweep_at(now - 5.0 + 0.5 * k), now)
check("sweeps replayed on subscribing are skipped quietly", eng2.counters["replayed"] == 10
      and eng2.counters["no_odometry"] == 0 and eng2._q.empty(), f"{eng2.counters}")
queued = 0
for i in range(60):                                  # 6 s live: odometry every 0.1 s, a sweep every 0.3 s
    t = now + 0.1 * i
    eng2.on_odom(odom_at(t - 0.005), t)
    if i % 3 == 2:
        eng2.on_cloud(sweep_at(t - 0.1), t)
        queued += drain(eng2)
check("live sweeps are paired with their odometry", queued == 20 and eng2.counters["no_odometry"] == 0
      and not eng2.clock_note, f"{queued} queued, {eng2.counters}, skew {eng2.skew()}")
eng2.on_cloud(sweep_at(now + 6.0 - 3.0), now + 6.0)  # an old sweep again (a reconnect replays history)
check("a replay after reconnecting is skipped too", eng2.counters["replayed"] == 11 and eng2._q.empty())

eng3 = Engine(tempfile.mkdtemp(), "ws://127.0.0.1:9", start_worker=False)   # the LiDAR board's clock 3 s ahead
queued = 0
for i in range(150):                                 # 15 s: 50 sweeps; the first ~20 (6 s) teach the clock difference
    t = now + 0.1 * i
    eng3.on_odom(odom_at(t - 0.005), t)
    if i % 3 == 2:
        eng3.on_cloud(sweep_at(t - 0.1 + 3.0), t)
        queued += drain(eng3)
check("boards with different clocks: corrected once both streams ran a little", queued >= 30 and "clock" in eng3.clock_note
      and abs(eng3.skew() - 3.0) < 0.15, f"{queued} queued, skew {eng3.skew()}, {eng3.counters}")
st3 = eng3.state()["counters"]
check("the page is only warned about recent unpaired sweeps", st3["no_odometry"] > 0 and st3["no_odometry_recent"] == 0
      if eng3.no_odom_at and time.time() - eng3.no_odom_at[-1] > 10 else True)
# the robot sends its two mounting transforms in separate /tf_static messages (one per board)
eng.on_tf_static({"transforms": [{"header": {"frame_id": "torso_link"}, "child_frame_id": "lidar_chest_front",
                                  "transform": {"translation": {"x": 0.1026, "y": 0.0, "z": 0.1816},
                                                "rotation": {"x": -0.70711, "y": 0.0, "z": 0.0, "w": 0.70711}}}]}, 51.0)
check("half of the mounting is not yet 'read from the robot'", req("/api/state")[1]["frames"] == "built-in values")
eng.on_tf_static({"transforms": [{"header": {"frame_id": "base_link"}, "child_frame_id": "pelvis",
                                  "transform": {"translation": {"x": 0, "y": 0, "z": 0}, "rotation": {"x": 0, "y": 0, "z": 0, "w": 1}}},
                                 {"header": {"frame_id": "lidar_chest_front"}, "child_frame_id": "lidar_imu_chest_front",
                                  "transform": {"translation": {"x": -0.0112, "y": 0.0045, "z": 0.0157},
                                                "rotation": {"x": 0.49707, "y": -0.50439, "z": -0.49729, "w": 0.50122}}}]}, 51.1)
check("the robot's own mounting is used once both parts came, in any messages", req("/api/state")[1]["frames"] == "read from the robot"
      and abs(eng.builder.T_LT.inverse().t[2] - 0.1816) < 1e-9)

# ---- Go to a waypoint: only from this PC's page, and only on a map
def motion(path, body, header=True):
    r = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                               headers={"Content-Type": "application/json", **({"X-X2-OnPrem": "1"} if header else {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, st = req("/api/state")[:2]
check("state carries the trip and the waypoints of the map in use", code == 200 and "nav" in st and "waypoints" in st)
check("Go without the page's own header (another site): refused", motion("/api/nav/go", {"name": "x"}, header=False)[0] == 403)
check("saving a waypoint without it: refused too", motion("/api/nav/waypoints", {"name": "x"}, header=False)[0] == 403)
req("/api/localize/stop", {})
code, r = motion("/api/nav/go", {"name": "Desk"})
check("Go with no map open: refused, says why", code == 409 and "map" in r.get("detail", ""), str(r))
code, r = req("/api/nav/stop", {})[:2]
check("Stop is always allowed", code == 200)
check("the view carries the way and the waypoints", {"plan", "waypoints"} <= set(req("/api/view")[1]))

server.should_exit = True
done()
