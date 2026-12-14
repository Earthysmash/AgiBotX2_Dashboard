"""AgiBot D1 EDU integration.

The D1 software in ..\\d1 (by the user, already working with the official SDK) is used UNCHANGED:
- this module starts/stops the D1 PC server exactly as d1\\RUN_FOLLOW_TH.md does (live_demo.py / detect_web.py);
- the console relays only a small allow-list of D1 HTTP calls (status, event review, survey capture, STOP);
- arming, follow, teleop, stand-up and special actions happen only in the D1's own panel (dashboard.html),
  which the console shows as-is. The robot-side bridge (robot_follow.py) keeps talking to the same server/port.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# the D1 server prints one access line per HTTP request (several per second while a page polls it):
# successful ones are left out of the console's log, errors (4xx/5xx) and everything else are kept
ACCESS_OK = re.compile(r'"[A-Z]+ \S+ HTTP/[\d.]+" [23]\d\d ')

# GET paths the console may read, and POST paths it may relay (with the header the D1 server requires)
READ_PATHS = re.compile(r"^/(health|api/target|api/overlay|api/events|api/survey|api/motion)$")
POST_PATHS = {
    re.compile(r"^/api/events/[0-9a-f]{32}/review$"): "X-D1-Review",
    re.compile(r"^/api/survey/capture$"): "X-D1-Survey",
    re.compile(r"^/api/motion$"): "X-D1-Motion",          # body must be {"action": "stop"} - checked below
}
MODES = {
    # mode: (script, extra args) - the commands from d1\RUN_FOLLOW_TH.md / README.md
    "full": ("live_demo.py", []),                         # people/objects + weapon model (models/best.pt)
    "follow": ("live_demo.py", ["--follow"]),             # person-only fast path for robot_follow.py
    "preview": ("detect_web.py", ["--preview-only"]),     # camera only, for Teleop
}


def _kill_with_console_job():
    """A Windows job that ends every process in it when the console process ends - however it ends
    (window closed, Task Manager, crash). The D1 server runs without a window, so it must not outlive
    the console unseen. Returns None where this is not available."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # extended limits
            return None
        return lambda proc: bool(k32.AssignProcessToJobObject(job, int(proc._handle)))
    except Exception:
        return None


_ASSIGN_TO_JOB = _kill_with_console_job()


class D1Error(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class D1Service:
    def __init__(self, cfg, root: Path, log_path: Path):
        self.cfg, self.root, self.log_path = cfg, Path(root), Path(log_path)
        self.proc = None
        self.mode = None
        self.started = None
        self.exit_code = None
        self.user_stopped = False
        self.tied = False
        self.lines = deque(maxlen=400)
        self.lock = threading.Lock()

    # ------------------------------------------------------------- python
    def python(self):
        """An interpreter with the D1 dependencies (Flask, OpenCV, ultralytics) - not the console's .venv."""
        configured = self.cfg.get("d1_python") or ""
        if configured:
            return configured
        exe = shutil.which("python") or shutil.which("py") or sys.executable
        if ".venv" in exe.lower():
            exe = shutil.which("py") or exe
        return exe

    def check_python(self, mode):
        mods = "flask,cv2" + ("" if mode == "preview" else ",ultralytics")
        code = f"import {mods}"
        try:
            r = subprocess.run([self.python(), "-c", code], capture_output=True, text=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise D1Error(f"Can't run the D1 Python ({self.python()}): {exc}", 500) from exc
        if r.returncode != 0:
            raise D1Error(f"The D1 Python ({self.python()}) is missing packages: {r.stderr.strip()[-300:]}. "
                          f"Install them with: python -m pip install -r d1\\requirements.txt", 500)

    # ------------------------------------------------------------ process
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def _reader(self, proc):
        with self.log_path.open("a", encoding="utf-8") as f:
            for line in iter(proc.stdout.readline, ""):
                line = line.rstrip()
                if ACCESS_OK.search(line):
                    continue
                stamp = time.strftime("%H:%M:%S")
                with self.lock:
                    self.lines.append(f"{stamp}  {line}")
                f.write(f"{time.strftime('%Y-%m-%d')} {stamp}  {line}\n")
                f.flush()
        code = proc.wait()
        with self.lock:
            self.exit_code = code
            self.lines.append(f"{time.strftime('%H:%M:%S')}  [D1 server exited with code {code}]")

    def start(self, mode, imgsz=None, source=None):
        if mode not in MODES:
            raise D1Error("Mode must be full, follow or preview", 400)
        if self.running():
            raise D1Error("The D1 server is already running - stop it first", 409)
        if self.reachable():
            raise D1Error(f"Another D1 server already answers at {self.base()} (started outside the console). "
                          "Use it as it is, or close it first.", 409)
        self.check_python(mode)
        script, extra = MODES[mode]
        src = (source or self.cfg.get("d1_source") or "rtsp://127.0.0.1:18554/test").strip()
        cmd = [self.python(), "-u", str(self.root / script), "--source", src, *extra]
        if mode != "preview" and imgsz:
            cmd += ["--imgsz", str(int(imgsz))]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.proc = subprocess.Popen(cmd, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1, creationflags=flags,
                                     env={**os.environ, "PYTHONUNBUFFERED": "1"})
        # children it starts later (live_demo.py -> detect_web.py) join the same job
        self.tied = bool(_ASSIGN_TO_JOB and _ASSIGN_TO_JOB(self.proc))
        self.mode, self.started, self.exit_code, self.user_stopped = mode, time.time(), None, False
        with self.lock:
            self.lines.append(f"{time.strftime('%H:%M:%S')}  [console] {' '.join(cmd)}")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        return {"mode": mode, "pid": self.proc.pid}

    def stop(self):
        """Ask the D1 server to drop motion permission first (as its own shutdown does), then end it."""
        if not self.running():
            raise D1Error("The D1 server was not started by this console", 409)
        try:
            self.relay("POST", "/api/motion", {"action": "stop"}, timeout=2)
        except D1Error:
            pass
        time.sleep(0.4)
        pid = self.proc.pid
        self.user_stopped = True
        # live_demo.py starts detect_web.py as a child: end the whole tree
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        with self.lock:
            self.lines.append(f"{time.strftime('%H:%M:%S')}  [console] D1 server stopped")
        return {"stopped": pid}

    def status(self):
        with self.lock:
            tail = list(self.lines)[-60:]
        ours = self.running()
        reach = self.reachable()      # once: a closed port takes ~1 s to fail on Windows
        return {"running": ours, "pid": self.proc.pid if ours else None, "mode": self.mode if ours else None,
                "started": self.started if ours else None, "exit_code": self.exit_code,
                "user_stopped": self.user_stopped, "url": self.base(),
                "reachable": reach, "external": (not ours) and reach,
                "python": self.python(), "log": tail}

    # -------------------------------------------------------------- relay
    def base(self):
        return (self.cfg.get("d1_url") or "http://127.0.0.1:8080").rstrip("/")

    def reachable(self):
        try:
            with NO_PROXY.open(self.base() + "/health", timeout=0.8) as r:
                return r.status == 200
        except Exception:
            return False

    def relay(self, method, path, body=None, timeout=3):
        """Forward an allowed call to the D1 server; returns (status, json)."""
        if method == "GET":
            if not READ_PATHS.match(path):
                raise D1Error(f"The console does not relay GET {path}", 403)
            headers = {}
        else:
            header = next((h for rx, h in POST_PATHS.items() if rx.match(path)), None)
            if not header:
                raise D1Error(f"The console does not relay POST {path} - use the D1 panel", 403)
            if path == "/api/motion" and (not isinstance(body, dict) or body.get("action") != "stop"):
                raise D1Error("The console only sends STOP to the D1; arm/teleop/special actions stay in the D1 panel", 403)
            headers = {header: "1", "Content-Type": "application/json"}
        data = json.dumps(body or {}).encode() if method == "POST" else None
        req = urllib.request.Request(self.base() + path, data=data, method=method, headers=headers)
        try:
            with NO_PROXY.open(req, timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read() or b"{}")
            except ValueError:
                payload = {}
            return exc.code, payload if isinstance(payload, dict) else {}
        except Exception as exc:
            raise D1Error(f"D1 server not answering at {self.base()} ({getattr(exc, 'reason', exc)})", 502) from exc
