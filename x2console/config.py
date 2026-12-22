"""Settings with safe defaults for the X2 on its LAN. Stored in data/config.json next to the app."""
import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULTS = {
    # Robot addresses (firmware v1.0.0.31, LAN). Found by read-only probing; see README.
    "api_host": "10.0.1.41",          # SOC1: MappingService / LocalizationService / RelocalizationService
    "map_port": 50000,
    "pnc_port": 53176,                # PncService (navigation)
    "loc_state": "10.0.1.40:51057",   # SLAMLocalizationService (SOC0)
    "mqtt": "10.0.1.40:1883",         # robot MQTT broker (we only subscribe)
    # foxglove_bridge on soc0 (also reachable on the robot's Wi-Fi): cameras, LiDAR, the robot's SLAM pose and planned
    # routes, joints, microphones and speech status; the robot's speech, speaker volume and greeting gesture
    # (allow-listed service calls) and the relocalization pose. Optional: see bridge.py
    "bridge_url": "ws://10.0.1.40:8765",
    # Route planning: "console" = A* on the PC, via-points sent one by one; "robot" = goal sent straight to the robot
    "planner": "console",
    # "onprem" = maps, the robot's place and trips from X2 On-Prem (no AgiBot map licence needed);
    # "agibot" = the robot's own map service, SLAM and navigation
    "slam": "onprem",
    "plan_inflate_m": 0.45,           # keep the route this far from walls (X2 footprint radius ~0.39 m + margin)
    "plan_via_max_m": 10.0,           # longest straight leg between via-points (the robot pauses at each one)
    # Navigation speed / arrival radius are NOT configurable: the HTTP PlanningNaviToPose2D request has no field
    # for them (AimDK docs). The robot uses its own: MPPI vx_max 0.5 m/s, PncService limit 0.8 m/s (robot config).
    # Which robot the console works with: "x2" (AgiBot X2 Ultra) or "d1" (AgiBot D1 EDU)
    "robot": "x2",
    # D1 EDU: the user's D1 software in .\d1 runs unchanged; these are its documented defaults (d1\RUN_FOLLOW_TH.md)
    "d1_url": "http://127.0.0.1:8080",            # D1 PC server (the robot bridge reaches it through the SSH -R tunnel)
    "d1_source": "rtsp://127.0.0.1:18554/test",   # camera via the SSH -L tunnel (or rtsp://192.168.234.1:8554/test direct)
    "d1_mode": "full",                            # full | follow | preview
    "d1_imgsz": 640,
    "d1_python": "",                              # empty = the system Python that has Flask/OpenCV/ultralytics
    "d1_ssh": "firefly@192.168.234.1",
    # Visitor screening (x2console/screening.py): tiers from what people wear in the D1 camera + the D1's red events
    "screening_on": False,                        # the switch on the Screening page, remembered across restarts
    "screening_source": "d1",                     # "d1" = the D1 server's camera; or a video file / webcam number / rtsp URL
    "screening_fps": 6,                           # pictures analysed per second (the model runs on this PC's CPU)
    "screening_threads": 4,                       # CPU threads for the model (the D1 server needs the CPU too)
    # red (gun/knife) alerts from: "auto" = the console's weapon model while screening runs with it, else the D1's
    # events; "d1" = the D1 server's events only; "console" = the console's model only; "both"
    "screening_red_source": "auto",
    # Safety
    "read_only": False,               # True blocks every command that changes the robot (STOP still works)
    "port": 8780,
}
# Keys starting with "_" live only in memory, never in the file. run.py --read-only (this session only) sets
# "_read_only_session" and keeps the file's own value in "_read_only_saved", which save() writes instead.


def load():
    cfg = dict(DEFAULTS)
    try:
        cfg.update({k: v for k, v in json.loads(CONFIG_PATH.read_text(encoding="utf-8")).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return cfg


def read_only_session(cfg):
    """run.py --read-only: read-only for this session, while config.json keeps its own setting."""
    cfg["_read_only_saved"] = bool(cfg.get("read_only", DEFAULTS["read_only"]))
    cfg["_read_only_session"] = True
    cfg["read_only"] = True
    return cfg


def save(cfg):
    """Write the settings (DEFAULTS' keys only) to config.json in one step: a temporary file, then replace - a crash
    halfway leaves the old file whole."""
    out = {k: cfg.get(k, v) for k, v in DEFAULTS.items()}
    if cfg.get("_read_only_session"):                  # --read-only lasts this session only
        out["read_only"] = bool(cfg.get("_read_only_saved", DEFAULTS["read_only"]))
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    tmp.write_text(json.dumps(out, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)
