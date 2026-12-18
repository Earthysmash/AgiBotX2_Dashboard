"""AimDK HTTP JSON-RPC client for the X2 (standard library only).

Every call is allow-listed. READ calls run freely. CONTROL calls change the robot: each needs confirmed=True and
is written to the activity log. The console passes confirmed=True only for what the operator confirmed in the UI,
for the goals of a trip that was started that way (or by a visitor's spoken "yes" to the robot's question), and for
STOP. Read-only mode blocks every CONTROL call except the ones that stop something (STOP_CALLS): stopping must always
work. Nothing for joints, kinematics or motion presets is allowed here (the optional greeting bow goes through the
camera bridge, see bridge.py).
"""
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections import deque

READ = {
    ("MappingService", "GetStoredMapNames"), ("MappingService", "GetCurrentWorkingMap"),
    ("MappingService", "Get2DWholeMap"),
    ("SLAMLocalizationService", "SLAMGetCurrentLocalizationState"), ("PncService", "ActionGetState"),
}
CONTROL = {
    ("MappingService", "StartMapping"), ("MappingService", "StopMapping"),
    ("MappingService", "SetCurrentWorkingMap"),
    ("RelocalizationService", "StartGlobalRelocalization"), ("RelocalizationService", "StopGlobalRelocalization"),
    ("PncService", "PlanningNaviToPose2D"), ("PncService", "ActionPause"),
    ("PncService", "ActionResume"), ("PncService", "ActionCancel"),
}
# CONTROL calls that stop something: allowed in read-only mode too (still confirmed and logged)
STOP_CALLS = {
    ("PncService", "ActionCancel"), ("PncService", "ActionPause"), ("RelocalizationService", "StopGlobalRelocalization"),
}
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
NAV_SEND_TIMEOUT = 3.0      # s to wait for a reply to PlanningNaviToPose2D; the X2 sends none (it answers by task state)
LOG_MAX_BYTES = 5_000_000   # data/activity.log is renamed to activity.log.1 (replacing an older one) past this size


def new_task_id():
    """A navigation task id chosen by the console (AgiBot docs: task_id 0 = the PNC generates one and returns it in the
    reply, which this X2 never sends; Cancel/Pause/Resume/ActionGetState need the exact id)."""
    return secrets.randbits(62) or 1


def _reply_timed_out(exc):
    """True when the request reached the robot but no reply came in time. urllib wraps connect/send failures in
    URLError; only the wait for the reply raises a bare timeout."""
    return isinstance(exc, TimeoutError) and not isinstance(exc, urllib.error.URLError)


class RpcError(Exception):
    def __init__(self, message, robot_code=None):
        super().__init__(message)
        self.robot_code = robot_code      # set when the robot answered but declined (e.g. "No map is Stored")


class ActivityLog:
    """What the console did and sent to the robot, newest last: the last `size` lines in memory (the Activity page),
    and every line appended to `path` (data/activity.log), which is renamed to activity.log.1 once it passes
    max_bytes - so the folder holds at most about twice that."""

    def __init__(self, path=None, size=300, max_bytes=LOG_MAX_BYTES):
        self.items, self.path, self.lock = deque(maxlen=size), path, threading.Lock()
        self.max_bytes = max_bytes

    def add(self, kind, text):
        line = f"{time.strftime('%H:%M:%S')}  {kind:8} {text}"
        with self.lock:                                   # one writer at a time: whole lines, and a safe rotation
            self.items.append(line)
            if self.path:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self._rotate()
                    with self.path.open("a", encoding="utf-8") as f:
                        f.write(time.strftime("%Y-%m-%d ") + line + "\n")
                except OSError:
                    pass

    def _rotate(self):
        try:
            if self.path.stat().st_size < self.max_bytes:
                return
        except OSError:                                   # no file yet
            return
        try:
            os.replace(self.path, self.path.with_name(self.path.name + ".1"))
        except OSError:                                   # e.g. the old one is open elsewhere: keep appending
            pass

    def lines(self):
        with self.lock:
            return list(self.items)


class AimDK:
    def __init__(self, cfg, log: ActivityLog):
        self.cfg, self.log = cfg, log

    def _target(self, service):
        if service == "PncService":
            return f"{self.cfg['api_host']}:{self.cfg['pnc_port']}"
        if service == "SLAMLocalizationService":
            return self.cfg["loc_state"]
        return f"{self.cfg['api_host']}:{self.cfg['map_port']}"

    # ------------------------------------------------------------------ core
    def call(self, service, method, body=None, *, confirmed=False, timeout=10, no_reply_ok=False):
        """POST one AimDK RPC. no_reply_ok: the robot takes this request without answering it; a request that was
        sent but got no reply within `timeout` returns None instead of raising."""
        key = (service, method)
        control = key in CONTROL
        if key not in READ and not control:
            raise RpcError(f"{service}/{method} is not allowed by this console")
        if control and self.cfg.get("read_only") and key not in STOP_CALLS:
            raise RpcError("Read-only mode is on (Settings) - command not sent")
        if control and not confirmed:
            raise RpcError("Command needs operator confirmation")
        target = self._target(service)
        url = f"http://{target}/rpc/aimdk.protocol.{service}/{method}"
        data = json.dumps(body or {}).encode()
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        if control:
            self.log.add("COMMAND", f"{service}/{method} {data.decode()[:200]}")
        try:
            with NO_PROXY.open(req, timeout=timeout) as resp:
                raw = resp.read(32 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            msg = exc.read(400).decode(errors="replace")
            if control:
                self.log.add("FAILED", f"{method}: HTTP {exc.code} from {target} {msg}")
            raise RpcError(f"{method}: HTTP {exc.code} from {target} {msg}") from exc
        except Exception as exc:
            if no_reply_ok and _reply_timed_out(exc):
                if control:
                    self.log.add("OK", f"{method}: sent ({target} takes it without a reply)")
                return None
            reason = getattr(exc, "reason", exc)            # URLError wraps the socket error
            if control:
                self.log.add("FAILED", f"{method}: {reason} at {target} (outcome unknown - not retried)")
            raise RpcError(f"{method}: robot unreachable at {target} ({reason})") from exc
        try:
            out = json.loads(raw)
        except ValueError as exc:
            raise RpcError(f"{method}: invalid response") from exc
        code = str(out.get("header", {}).get("code", "0"))
        if code != "0":
            if control:
                self.log.add("DECLINED", f"{method}: code {code} {out['header'].get('msg', '')}")
            raise RpcError(f"{method}: {out['header'].get('msg') or 'robot code ' + code}", robot_code=code)
        state = out.get("state")
        if control and service == "PncService" and state and state != "CommonState_SUCCESS":
            self.log.add("DECLINED", f"{method}: {state}")
            raise RpcError(f"{method}: robot answered {state}", robot_code=state)
        if control:
            self.log.add("OK", f"{method}")
        return out

    # ------------------------------------------------------------------ maps
    def list_maps(self):
        try:
            out = self.call("MappingService", "GetStoredMapNames", {"command": "MappingCommand_GET_STORED_MAP_NAME"})
        except RpcError as exc:
            if exc.robot_code:          # the robot answered, e.g. "no map is stored": not a connection problem
                return []
            raise
        maps = out.get("data", {}).get("map_lists", []) or []
        return [{"id": str(m.get("map_id")), "name": m.get("map_name") or str(m.get("map_id")),
                 "index": m.get("map_index")} for m in maps]

    def working_map(self):
        try:
            out = self.call("MappingService", "GetCurrentWorkingMap", {"command": "MappingCommand_GET_CURRENT_WORKING_MAP"})
        except RpcError as exc:
            if exc.robot_code:          # robot answered: no working map
                return None
            raise
        mid = out.get("data", {}).get("map_id")
        return str(mid) if mid not in (None, "", "0") else None

    def map_image(self, map_id):
        import base64
        out = self.call("MappingService", "Get2DWholeMap",
                        {"command": "MappingCommand_GET_2D_WHOLE_MAP", "map_id": str(map_id)}, timeout=30)
        d = out.get("data", {})
        b64 = str(d.get("map_data") or "")
        if b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        return {"id": str(d.get("map_id", map_id)), "name": d.get("map_name", ""), "png": base64.b64decode(b64),
                "w": int(d.get("width", 0)), "h": int(d.get("height", 0)), "res": float(d.get("resolution", 20) or 20),
                "ox": float(d.get("origin_x", 0)), "oy": float(d.get("origin_y", 0)),
                "rotate": float(d.get("rotate_angle", 0) or 0)}

    def start_mapping(self, confirmed=False):
        return self.call("MappingService", "StartMapping", {"command": "MappingCommand_START_MAPPING"}, confirmed=confirmed)

    def save_mapping(self, name, confirmed=False):
        out = self.call("MappingService", "StopMapping", {"command": "MappingCommand_SAVING_MAP", "map_name": name},
                        confirmed=confirmed, timeout=150)
        mid = out.get("data", {}).get("map_id")
        return str(mid) if mid else None

    def set_working_map(self, map_id, confirmed=False):
        self.call("MappingService", "SetCurrentWorkingMap",
                  {"command": "MappingCommand_SET_CURRENT_WORKING_MAP", "map_id": str(map_id)}, confirmed=confirmed)
        return self.working_map() == str(map_id)

    # --------------------------------------------------------- localization
    def start_relocalization(self, map_id, confirmed=False):
        return self.call("RelocalizationService", "StartGlobalRelocalization",
                         {"command": "RelocalizationCommand_GLOBAL_START", "map_id": str(map_id)}, confirmed=confirmed, timeout=30)

    def stop_relocalization(self, map_id, confirmed=False):
        return self.call("RelocalizationService", "StopGlobalRelocalization",
                         {"command": "RelocalizationCommand_GLOBAL_STOP", "map_id": str(map_id)}, confirmed=confirmed)

    def localization_running(self):
        return bool(self.call("SLAMLocalizationService", "SLAMGetCurrentLocalizationState", {}, timeout=3).get("isRunning"))

    # ------------------------------------------------------------ navigation
    def navigate_to(self, map_id, x, y, yaw, confirmed=False, task_id=None):
        """PlanningNaviToPose2D keeps the robot's planner and obstacle avoidance. Returns the task id.
        The X2's navigation (vectorflux PncServiceModule) starts the task but never answers this call over HTTP:
        "responseCurrentTask: disable rpc, send pnc task response msg directly" (robot log 2026-12-09 20:19:27).
        So the console names the task itself and follows it with ActionGetState(task_id); a reply, if one comes, wins."""
        tid = int(task_id or new_task_id())
        out = self.call("PncService", "PlanningNaviToPose2D", {
            "task_id": tid, "map_id": int(map_id),
            "pose": {"position": {"x": round(float(x), 3), "y": round(float(y), 3)}, "angle": round(float(yaw), 4)},
        }, confirmed=confirmed, timeout=NAV_SEND_TIMEOUT, no_reply_ok=True)
        got = str((out or {}).get("task_id") or "0")
        return got if got != "0" else str(tid)

    def navigation_state(self, task_id="0"):
        out = self.call("PncService", "ActionGetState", {"task_id": int(task_id or 0)})
        return str(out.get("task_id", "0")), str(out.get("state", "PncServiceState_UNDEFINED")).replace("PncServiceState_", "")

    def navigation_action(self, action, task_id, confirmed=False):
        """ActionPause / ActionResume / ActionCancel of one navigation task (the exact task id). Cancel and pause also
        work in read-only mode (STOP_CALLS)."""
        if action not in ("ActionPause", "ActionResume", "ActionCancel"):
            raise RpcError(f"PncService/{action} is not allowed by this console")
        return self.call("PncService", action, {"task_id": int(task_id)}, confirmed=confirmed)
