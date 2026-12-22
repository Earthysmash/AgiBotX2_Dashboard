"""Try the page without a robot: the tests' simulated hall - 2.3 m walls and three people walking and stopping - walked
round and round at 3.5 sweeps/s with drifting odometry, fed straight into the engine (no robot link at all).

    python tests/demo_server.py            then open http://127.0.0.1:8786/

Maps and recordings go to a temporary folder that is deleted when the demo stops.
"""
import argparse
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import sim  # noqa: E402
from onprem import robot_model as rm  # noqa: E402
from onprem.engine import Engine  # noqa: E402
from onprem.server import create_app  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="X2 On-Prem demo on a simulated hall (no robot)")
    ap.add_argument("--port", type=int, default=8786)
    ap.add_argument("--rate", type=float, default=3.5, help="sweeps per second")
    a = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="x2-onprem-demo-")
    eng = Engine(tmp, "demo (simulated hall)", start_worker=False)
    eng.bridge.status, eng.bridge.detail = "connected", "demo: simulated hall, no robot"
    eng.builder.sensor_h = 0.92                    # what the floor check finds on the robot
    route = sim.ROUTE[:-1] * 30 + [sim.ROUTE[-1]]
    walk = sim.walk(route)
    odom = sim.odometry(walk, seed=7)

    def feed():
        for i, (tp, op) in enumerate(zip(walk, odom)):
            t0 = time.time()
            scan = sim.scans([tp], [op], seed=i, with_cloud=True, people=lambda _, i=i: sim.walkers(i))[0]   # 3 walkers
            scan.t = t0
            for _ in range(46):                    # what ~160 leg odometry messages a second would show
                eng.bridge.stats[rm.LEG_ODOM].add(t0, 200)
            eng.live_sweeps.add(t0, 0)                 # the LiDAR rate the page shows
            eng.process_scan(scan)
            time.sleep(max(0.0, 1.0 / a.rate - (time.time() - t0)))

    threading.Thread(target=feed, daemon=True).start()
    import uvicorn
    print(f"X2 On-Prem demo (no robot) on http://127.0.0.1:{a.port}/")
    try:
        uvicorn.run(create_app(eng, run_bridge=False), host="127.0.0.1", port=a.port, log_level="warning")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
