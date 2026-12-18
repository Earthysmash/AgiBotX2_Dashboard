"""Start the AgiBot Console (X2 Ultra + D1 EDU):  python run.py [--read-only] [--port 8780] [--no-browser]

Serves the React web UI (web/dist) and its local JSON API on 127.0.0.1.
"""
import argparse
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from x2console import __version__, config, rooms  # noqa: E402
from x2console.aimdk import ActivityLog, AimDK  # noqa: E402
from x2console.bridge import BridgeState  # noqa: E402
from x2console.live import LiveClient, LiveState  # noqa: E402
from x2console.robot import Robot  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="AgiBot Console (X2 Ultra + D1 EDU)")
    ap.add_argument("--read-only", action="store_true",
                    help="block every command that changes the robot except STOP (this session only)")
    ap.add_argument("--port", type=int, help="local web port (default from settings, 8780)")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = ap.parse_args()

    cfg = config.load()
    if args.read_only:
        config.read_only_session(cfg)            # this session only: config.json keeps its own read-only setting
    log = ActivityLog(config.DATA_DIR / "activity.log")
    api = AimDK(cfg, log)
    robot = Robot(cfg, api, LiveState(), BridgeState(), rooms.Rooms(config.DATA_DIR / "rooms.json"))
    live = LiveClient(robot.live, lambda: cfg["mqtt"])  # robot MQTT, subscribe only; follows Settings changes
    port = args.port or cfg["port"]
    url = f"http://127.0.0.1:{port}"
    print(f"AgiBot Console {__version__}: {url}  "
          f"({'READ-ONLY' if cfg['read_only'] else 'commands ask for confirmation'})", flush=True)

    import uvicorn
    from x2console.server import create_app
    app = create_app(cfg, api, robot, log, start_live=live.start)
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
