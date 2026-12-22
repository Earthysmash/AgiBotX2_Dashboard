"""Offline demo of the D1 Teleop page (no robot, no D1 server): tests/demo_server.py with a simulated D1.

    python tests/demo_d1_teleop.py --port 8794

The D1 server's own interlock - d1\\motion_status.py, imported unchanged - runs in this process, and a thread plays
the robot-side bridge (robot_follow.py --selectable): it sends READY heartbeats, follows the Follow/Teleop choice,
"stands up" on request and reports back the teleop command it is given. The console's relay check
(x2console.d1.motion_check) is applied exactly as for the real D1. Nothing here talks to a robot.
"""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tests", ROOT / "d1"):
    sys.path.insert(0, str(p))

import demo_server  # noqa: E402
from motion_status import MotionStatus  # noqa: E402  (d1\motion_status.py, unchanged)
from x2console.d1 import POST_PATHS, D1Error, motion_check  # noqa: E402


class SimD1(demo_server.DemoD1):
    """A D1 server + robot bridge in memory."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.motion = MotionStatus()
        self.robot_mode, self.bridge_mode = 0, "follow"       # lying down, the bridge starts in Follow
        threading.Thread(target=self._bridge, daemon=True).start()

    def reachable(self):
        return True

    def _bridge(self):
        stood = 0
        while True:
            snap = self.motion.snapshot()
            if snap["selected_mode"] != self.bridge_mode and not snap["requested"]:
                self.bridge_mode = snap["selected_mode"]
            if snap["stand_request_id"] != stood:
                stood, self.robot_mode = snap["stand_request_id"], 1
            cmd = list(snap["teleop_command"]) if self.bridge_mode == "teleop" and snap["requested"] else [0.0, 0.0, 0.0]
            if any(cmd):
                self.robot_mode = 18
            elif self.robot_mode == 18:
                self.robot_mode = 1
            self.motion.heartbeat({"state": "ACTIVE" if snap["requested"] else "READY", "command": cmd,
                                   "mode": self.bridge_mode, "selectable": True, "robot_mode": self.robot_mode,
                                   "special_action": "idle"})
            time.sleep(0.1)

    def relay(self, method, path, body=None, timeout=3):
        if method == "GET":
            if path in ("/api/motion", "/api/teleop"):
                return 200, self.motion.snapshot()
            if path == "/health":
                return 200, {"stale": True, "camera": "demo: no camera"}
            return super().relay(method, path, body, timeout)       # events, target, survey: "not answering"
        if not any(rx.match(path) for rx in POST_PATHS):
            raise D1Error(f"The console does not relay POST {path}", 403)
        if path in ("/api/motion", "/api/teleop"):
            why = motion_check(path, body, bool(self.cfg.get("read_only")))
            if why:
                raise D1Error(why, 403)
        try:
            if path == "/api/motion":
                return 200, self.motion.control(body.get("action"), mode=body.get("mode"))
            if path == "/api/teleop":
                return 200, self.motion.teleop(body)
        except ValueError as exc:
            return 409, {"error": str(exc)}
        return 200, {}


demo_server.DemoD1 = SimD1
if __name__ == "__main__":
    demo_server.main()
