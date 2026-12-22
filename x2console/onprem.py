"""X2 On-Prem inside the console: the On-Prem page shows it in a frame and starts it when it isn't running, so a robot
whose map licence AgiBot's software refuses still gets maps and localization - without switching dashboards.

X2 On-Prem is the separate read-only mapping and localization app (its own folder, normally ..\\X2_OnPrem next to this
one; settings onprem_dir / onprem_url / onprem_python). It only listens to the robot (LiDAR, leg odometry), never
sends it anything. Started here it runs with this console's Python (same packages: numpy, opencv, fastapi) and stops
with the console; one started some other way (Start-OnPrem.bat) is used as it is.
"""
import collections
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .d1 import _ASSIGN_TO_JOB

ROOT = Path(__file__).resolve().parent.parent
START_WAIT_S = 20.0
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class OnPrem:
    def __init__(self, cfg, log=None):
        self.cfg, self.log = cfg, log
        self.proc, self.started, self.exit_code, self.tied = None, None, None, False
        self.lines = collections.deque(maxlen=200)
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- where
    def url(self):
        return str(self.cfg.get("onprem_url") or "http://127.0.0.1:8785").rstrip("/")

    def folder(self):
        return Path(self.cfg.get("onprem_dir") or (ROOT.parent / "X2_OnPrem"))

    def python(self):
        return str(self.cfg.get("onprem_python") or sys.executable)

    def probe(self, timeout=0.8):
        """On-Prem's own state when it answers, else None."""
        try:
            with NO_PROXY.open(self.url() + "/api/state", timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except Exception:  # noqa: BLE001 - not running (or not On-Prem)
            return None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def call(self, method, path, body=None, timeout=15.0):
        """A request to On-Prem's own API (as its page makes them: with its X-X2-OnPrem header) -> JSON.
        RuntimeError with On-Prem's reason when it refuses or doesn't answer."""
        req = urllib.request.Request(self.url() + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-X2-OnPrem": "1"})
        try:
            with NO_PROXY.open(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read() or b"{}").get("detail") or f"HTTP {e.code}"
            except ValueError:
                why = f"HTTP {e.code}"
            raise RuntimeError(f"X2 On-Prem: {why}") from None
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError(f"X2 On-Prem doesn't answer at {self.url()} ({e.__class__.__name__}) - open the On-Prem page") from None

    # ---------------------------------------------------------------- start / stop
    def start(self):
        """Start On-Prem (no browser of its own) unless something already answers at its address."""
        if self.probe():
            return {"started": False, "already": True}
        if self.running():
            return {"started": False, "starting": True}
        run = self.folder() / "run.py"
        if not run.exists():
            raise RuntimeError(f"X2 On-Prem is not at {self.folder()} (no run.py) - set onprem_dir in data\\config.json")
        port = self.url().rsplit(":", 1)[-1]
        cmd = [self.python(), "-u", str(run), "--no-browser"] + (["--port", port] if port.isdigit() else [])
        cmd += ["--console", f"http://127.0.0.1:{int(self.cfg.get('port') or 8780)}"]    # its trips walk through this console
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.proc = subprocess.Popen(cmd, cwd=self.folder(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1, creationflags=flags,
                                     env={**os.environ, "PYTHONUNBUFFERED": "1"})
        self.tied = bool(_ASSIGN_TO_JOB and _ASSIGN_TO_JOB(self.proc))      # it ends with the console
        self.started, self.exit_code = time.time(), None
        with self.lock:
            self.lines.append(f"{time.strftime('%H:%M:%S')}  [console] {' '.join(cmd)}")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        if self.log:
            self.log.add("COMMAND", "X2 On-Prem started (read-only: listens to the robot)")
        return {"started": True, "pid": self.proc.pid}

    def _reader(self, proc):
        for line in proc.stdout:
            with self.lock:
                self.lines.append(f"{time.strftime('%H:%M:%S')}  {line.rstrip()}")
        code = proc.wait()
        with self.lock:
            self.exit_code = code
            self.lines.append(f"{time.strftime('%H:%M:%S')}  [X2 On-Prem exited with code {code}]")

    def stop(self):
        if not self.running():
            raise RuntimeError("X2 On-Prem was not started by this console")
        pid = self.proc.pid
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        if self.log:
            self.log.add("OK", "X2 On-Prem stopped")
        return {"stopped": pid}

    # ---------------------------------------------------------------- status
    def status(self):
        s = self.probe()
        ours = self.running()
        with self.lock:
            tail = list(self.lines)[-12:]
        starting = ours and not s and self.started is not None and time.time() - self.started < START_WAIT_S
        return {
            "running": bool(s), "starting": starting, "ours": ours, "url": self.url(),
            "folder": str(self.folder()), "found": (self.folder() / "run.py").exists(),
            "version": (s or {}).get("version"), "mode": (s or {}).get("mode"),
            "bridge": ((s or {}).get("bridge") or {}).get("status"),
            "maps": len((s or {}).get("maps") or []),
            "exit_code": self.exit_code if not ours else None,
            "log": tail if (not s and (ours or self.exit_code is not None)) else [],
        }


class OnPremRooms:
    """The console's waypoint list, with On-Prem's waypoints for the map On-Prem follows the robot on (map ids
    "onprem:<name>"); anything else - and adding, renaming, deleting - goes to the console's own store."""

    def __init__(self, store, robot):
        self.store, self.robot = store, robot

    def list(self, map_id):
        if str(map_id or "").startswith("onprem:"):
            if map_id != self.robot.working:
                return []
            return [{"name": w["name"], "x": w["x"], "y": w["y"], "yaw": w.get("yaw", 0.0)}
                    for w in (self.robot.onprem or {}).get("waypoints") or []]
        return self.store.list(map_id)

    def __getattr__(self, name):
        return getattr(self.store, name)


def add_routes(app, cfg, log, ApiError, ok, onprem=None):
    """GET /api/onprem, POST /api/onprem/start, POST /api/onprem/stop."""
    import asyncio
    svc = onprem or OnPrem(cfg, log)

    @app.get("/api/onprem")
    async def onprem_status():
        return await asyncio.to_thread(svc.status)

    @app.post("/api/onprem/start")
    async def onprem_start():
        try:
            r = await asyncio.to_thread(svc.start)
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc
        return ok("X2 On-Prem is starting" if r.get("started") else "X2 On-Prem is running", **r)

    @app.post("/api/onprem/stop")
    async def onprem_stop():
        try:
            r = await asyncio.to_thread(svc.stop)
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc
        return ok("X2 On-Prem stopped", **r)

    # ---- Go to an On-Prem waypoint from the Navigation / Reception pages (when AgiBot's map service is off)
    from fastapi import Request

    @app.get("/api/onprem/nav")
    async def onprem_nav():
        """The map On-Prem follows the robot on, how sure it is, its waypoints and the trip - for the console's pages."""
        st = await asyncio.to_thread(svc.probe, 1.5)
        tp = getattr(app.state, "teleop", None)
        teleop = tp.status()["state"] if tp else None
        if not st:
            return {"running": False, "map": None, "status": None, "waypoints": [], "job": None, "teleop": teleop}
        loc = st.get("localizing") or {}
        return {"running": True, "map": loc.get("map"), "status": loc.get("status"), "waypoints": st.get("waypoints") or [],
                "job": st.get("nav"), "teleop": teleop}

    async def go(name):
        """Switch Teleop on if it isn't (the trip drives through it), then On-Prem walks to the waypoint."""
        tp = getattr(app.state, "teleop", None)
        if tp is None:
            raise ApiError(409, "Teleop isn't available in this console")
        if tp.state != "on":
            try:
                await tp.enable()
            except RuntimeError as exc:
                raise ApiError(409, f"Can't drive from this PC: {exc}") from exc
        try:
            return await asyncio.to_thread(svc.call, "POST", "/api/nav/go", {"name": name})
        except RuntimeError as exc:
            log.add("FAILED", f"On-Prem Go to {name}: {exc}")
            raise ApiError(409, str(exc)) from exc

    app.state.onprem_go = go

    @app.post("/api/onprem/nav/go")
    async def onprem_nav_go(request: Request):
        """Operator-confirmed: switch Teleop on if it isn't (the trip drives through it), then On-Prem walks there."""
        if request.headers.get("x-x2-confirm") != "yes":
            raise ApiError(403, "Go needs operator confirmation")
        try:
            d = await request.json()
        except ValueError:
            d = {}
        name = str((d or {}).get("name") or "")
        log.add("COMMAND", f"On-Prem Go to {name}")
        return ok(f"Walking to {name}", job=await go(name))

    @app.post("/api/onprem/nav/stop")
    async def onprem_nav_stop():
        tp = getattr(app.state, "teleop", None)
        if tp is not None and tp.state == "on":
            tp.stop()                                        # zero at once, before On-Prem's own stop arrives
        try:
            r = await asyncio.to_thread(svc.call, "POST", "/api/nav/stop", {})
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc
        log.add("OK", "On-Prem trip stopped")
        return ok("Stopped", job=r)

    return svc
