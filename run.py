"""Start X2 On-Prem (read-only mapping and localization for the AgiBot X2 Ultra).

    python run.py                      robot bridge ws://10.0.1.40:8765, page on http://127.0.0.1:8785/
    python run.py --bridge ws://192.168.88.88:8765   over the robot's own Wi-Fi hotspot
    python run.py --full-rate          the 10 Hz LiDAR (~8 MB/s - use a LAN cable)
"""
import argparse
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from onprem import __version__, robot_model as rm  # noqa: E402
from onprem.engine import Engine  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="X2 On-Prem: maps and localization on this PC, read-only.")
    ap.add_argument("--bridge", default="ws://10.0.1.40:8765", help="the robot's foxglove_bridge address")
    ap.add_argument("--host", default="127.0.0.1", help="address the page listens on (0.0.0.0 = the whole network)")
    ap.add_argument("--port", type=int, default=8785)
    ap.add_argument("--full-rate", action="store_true", help="read the full 10 Hz LiDAR topic instead of ~3.5 Hz")
    ap.add_argument("--data", default=str(HERE / "data"), help="where maps and recordings are kept")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--console", default="http://127.0.0.1:8780",
                    help="the AgiBot Console: Go to a waypoint drives through its Teleop")
    a = ap.parse_args()

    import uvicorn
    from onprem.server import create_app

    engine = Engine(a.data, a.bridge, rm.LIDAR_FULL if a.full_rate else rm.LIDAR)
    url = f"http://{'127.0.0.1' if a.host in ('0.0.0.0', '::') else a.host}:{a.port}/"
    print(f"X2 On-Prem {__version__} (read-only) - page {url} - robot bridge {a.bridge}")
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(engine, console_url=a.console), host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
