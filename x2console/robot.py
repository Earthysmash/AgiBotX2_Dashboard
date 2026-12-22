"""Shared robot model: one background poller for every open browser tab.

The poller only reads (navigation state, working map, map list, localization). Commands come from elsewhere: from
the UI after the operator confirms a dialog, a trip by voice only after the robot asked "which room - is that right?"
and heard a yes, and STOP at once. Also tracks the active guided trip and relocalization.

slam = "onprem" (the default): the map, the robot's place on it, the waypoints and the trips come from X2 On-Prem
(our own mapping, localization and way-finding, onprem.py) - AgiBot's map service, SLAM and navigation are never
asked. slam = "agibot": the robot's own licensed map service and navigation, as before.
"""
import asyncio
import time

from . import config, errors, mapstore, mapview, scanmatch
from .aimdk import RpcError
from .live import MAIN_STATES, SLAM_STATES

RELOC_TIMEOUT_S = 60          # after a minute without success the console offers aligning the LiDAR by hand
SCAN_MATCH_MIN_POINTS = 40    # fewer LiDAR points than this: no fit is judged
SCAN_FIT_CONFIRM = 0.5        # LiDAR fit at the SLAM pose that confirms a SLAM the console did not see relocalize
SCAN_FIT_BAD = 0.35           # below this the SLAM pose is wrong, whatever the robot says...
SCAN_FIT_BAD_TIMES = 2        # ...on this many checks in a row (one bad reading near a dock or a crowd refused a trip
                              # that worked 13 s later - robot test 2026-12-16)
LOC_STATE_MAX_AGE = 30.0      # seconds a reading of the robot SLAM's state stays valid
TRIP_DONE_S = 3.0             # a trip's task reported SUCCESS / FAILED ends the trip once it is older than this
TRIP_IDLE_S = 8.0             # IDLE only once older than this: the goal may still be on its way (navigator.py)
NAV_READY_MODES = ("STAND_DEFAULT", "LOCOMOTION_DEFAULT")   # X2 navigation prerequisite (X2 docs)


class Robot:
    def __init__(self, cfg, api, live_state, bridge_state, rooms, store=None):
        self.cfg, self.api, self.live, self.bridge, self.rooms = cfg, api, live_state, bridge_state, rooms
        self.api_ok, self.api_error = None, ""
        self.maps, self.working, self.loc_running = [], None, None
        self.loc_running_at = 0.0     # when loc_running (the robot SLAM's localization state) was read
        self.slam_confirmed = None    # map the robot's SLAM relocalized on (seen by the console) and kept localizing since
        self._loc_reads = 0           # readings of loc_running so far (orders them exactly; the clock is too coarse)
        self.nav_task, self.nav_state = "0", "UNKNOWN"
        self.trip = None              # {room, x, y, task_id, started, state, ended}
        self.reloc = None             # {map_id, name, started, result, ended}
        self.map_cache = {}           # map_id -> {"meta":..., "png": raw bytes}
        self.store = store or mapstore.MapStore(config.DATA_DIR / "maps")   # copies on this PC
        self._not_on_robot = set()    # imported maps the robot doesn't have
        self.history = []             # [(time, battery %)] every 30 s, last 6 h
        self.pose = None              # believed pose on the working map: {x, y, yaw, source, at, map_id}
        self.pose_note = ""           # why the believed pose was dropped
        self.fields = {}              # map_id -> scanmatch.MapField (distance to walls, for LiDAR matching)
        self.scan_match = None        # {"on", "score", "points", "at", "map_id"}: LiDAR at the robot's own pose vs map
        self._match_ok = 0            # consecutive good matches while relocalizing
        self.bad_fits = 0             # consecutive LiDAR fits below SCAN_FIT_BAD
        self._nav_err = self._map_err = ""  # last error of the navigation and the map service ("" = fine)
        self.onprem_svc = None        # onprem.OnPrem (server.py sets it)
        self.onprem = None            # X2 On-Prem's newest state (slam = "onprem"), or None when it doesn't answer

    # ------------------------------------------------------------ X2 On-Prem
    def onprem_mode(self):
        return self.cfg.get("slam", "onprem") == "onprem"

    def onprem_loc(self):
        """On-Prem's localization ({map, status, pose ...}) or {} when no map is open there."""
        return (self.onprem or {}).get("localizing") or {}

    def onprem_job(self):
        j = (self.onprem or {}).get("nav")
        return j if j and j.get("ended") is None else None

    # ------------------------------------------------------------ derived
    def task(self):
        return self.live.snapshot()["task"]

    def localized_map(self):
        t = self.task()
        mid = str(t.get("loc_map_id") or "")
        return (mid if mid not in ("", "0") else None), t.get("loc_map_name") or ""

    def main_state(self):
        return MAIN_STATES.get(self.task().get("main_state"), "UNKNOWN")

    def slam_state(self):
        return SLAM_STATES.get(self.task().get("slam_state"), "UNKNOWN")

    def map_name(self, map_id):
        return next((m["name"] for m in self.maps if m["id"] == str(map_id)), str(map_id) if map_id else "")

    def _api_problem(self):
        short = errors.explain(self.api_error).get("short")
        if short and "license" in short:          # the UI puts an On-Prem button here: our own maps need no licence
            return f"Robot {short[0].lower()}{short[1:]}"
        return f"Robot {short[0].lower()}{short[1:]} - see the Dashboard" if short else f"Robot API not reachable {self.api_error}"

    def _fresh_fit(self):
        """Share of the latest LiDAR scan on walls at the robot's SLAM pose (working map), or None if unknown."""
        m = self.scan_match
        if m and m["map_id"] == self.working and time.time() - m["at"] < 6 and m["points"] >= SCAN_MATCH_MIN_POINTS:
            return m["on"]
        return None

    def localization(self):
        """Is the robot localized, by its own reports: its task master's flag (loc_map_id, which only the AgiBot app's
        relocalization sets), or its SLAM localizing on the working map (SLAMGetCurrentLocalizationState isRunning)
        after a relocalization the console saw succeed, or with the LiDAR fitting the map. Its navigation needs only the
        SLAM: robot logs 2026-12-09 20:19:27 - PncService started a PlanningNaviToPose2D task at the SLAM pose
        (0.30, -0.16) while loc_map_id was 0. A LiDAR scan that clearly misses the walls overrides the SLAM."""
        if self.onprem_mode():
            loc = self.onprem_loc()
            out = {"id": None, "name": loc.get("map") or "", "how": "onprem", "flag": None, "fit": loc.get("score"),
                   "text": "Robot not found on the map - On-Prem page (Localization: Find automatically)"}
            if not self.onprem:
                out["text"] = "X2 On-Prem isn't running - open the On-Prem page"
            elif loc.get("status") == "tracking" and self.working:
                out |= {"id": self.working, "text": f"Robot found on {loc.get('map')} (On-Prem)"}
            return out
        flag_id, flag_name = self.localized_map()
        if flag_id and self.maps and flag_id not in {m["id"] for m in self.maps}:
            flag_id, flag_name = None, ""            # a map the robot doesn't have (2026-12-14: 545595168880 after boot)
        w, fit = self.working, self._fresh_fit()
        fit_txt = f", LiDAR fits {round(fit * 100)} %" if fit is not None else ""
        out = {"id": None, "name": "", "how": None, "flag": flag_id, "fit": fit,
               "text": "Robot is not localized on the working map - Relocalize (Mapping tab)"}
        if flag_id and flag_id == w:
            out |= {"id": w, "name": self.map_name(w), "how": "robot", "text": "Robot is localized on the working map"}
            return out
        slam = bool(w and self.loc_running and time.time() - self.loc_running_at < LOC_STATE_MAX_AGE)
        if not slam:
            if flag_id:                                      # the flag names another map and the SLAM is not running
                name = flag_name or self.map_name(flag_id)
                out |= {"id": flag_id, "name": name, "how": "robot",
                        "text": f"Robot is not localized on the working map (it reports {name}) - Relocalize (Mapping tab)"}
            return out
        if fit is not None and fit < SCAN_FIT_BAD and self.bad_fits >= SCAN_FIT_BAD_TIMES:
            out["text"] = (f"Robot's SLAM is running, but its LiDAR doesn't fit the working map ({round(fit * 100)} % on walls)"
                           " - Relocalize (Mapping tab)")
        elif self.slam_confirmed == w or (fit is not None and fit >= SCAN_FIT_CONFIRM):
            out |= {"id": w, "name": self.map_name(w), "how": "slam",
                    "text": f"Robot is localized on the working map (its SLAM{fit_txt})"}
        else:
            out["text"] = ("Robot's SLAM is running, but its position isn't confirmed (no relocalization seen, no LiDAR check)"
                           " - Relocalize (Mapping tab)")
        return out

    def readiness(self):
        """Checklist before guiding a visitor. Each item: (ok, text)."""
        snap = self.live.snapshot()
        loc = self.localization()
        if self.onprem_mode():
            job, b = self.onprem_job(), self.bridge
            return [
                (bool(self.onprem), "X2 On-Prem running (maps, localization, way-finding)" if self.onprem
                 else "X2 On-Prem isn't running - open the On-Prem page"),
                (snap["status"] == "online", "Live robot state online" if snap["status"] == "online" else "Live robot state offline (MQTT)"),
                (b.status == "live", "Robot bridge live (LiDAR, walking)" if b.status == "live" else "Robot bridge not live - start it (Sensors page)"),
                (bool(self.working), f"Map: {self.map_name(self.working)}" if self.working else "No map open - On-Prem page, Localization"),
                (bool(self.working) and loc["id"] == self.working, loc["text"]),
                (snap["mode"] in NAV_READY_MODES, f"Motion mode {snap['mode'] or 'unknown'}" + ("" if snap["mode"] in NAV_READY_MODES else " - needs STAND_DEFAULT or LOCOMOTION_DEFAULT")),
                (job is None, "No trip running" if job is None else f"Trip to {job.get('target')} ({job.get('state')})"),
            ]
        return [
            (bool(self.api_ok), "Robot API reachable" if self.api_ok else self._api_problem()),
            (snap["status"] == "online", "Live robot state online" if snap["status"] == "online" else "Live robot state offline (MQTT)"),
            (bool(self.working), f"Working map: {self.map_name(self.working)}" if self.working else "No working map - finish the Mapping wizard"),
            (bool(self.working) and loc["id"] == self.working, loc["text"]),
            (snap["mode"] in NAV_READY_MODES, f"Motion mode {snap['mode'] or 'unknown'}" + ("" if snap["mode"] in NAV_READY_MODES else " - needs STAND_DEFAULT or LOCOMOTION_DEFAULT")),
            (self.nav_state not in ("RUNNING", "PAUSED"), "No navigation task running" if self.nav_state not in ("RUNNING", "PAUSED") else f"Navigation {self.nav_state}"),
        ]

    def ready_to_guide(self):
        return all(ok for ok, _ in self.readiness())

    # ------------------------------------------------------------ robot pose
    def set_pose(self, x, y, yaw, source):
        """Where the robot is on the working map, as far as the console knows (operator or arrival)."""
        self.pose = {"x": float(x), "y": float(y), "yaw": float(yaw), "source": source, "at": time.time(), "map_id": self.working}
        self.pose_note = ""

    def forget_pose(self, reason):
        self.pose, self.pose_note = None, reason

    def live_pose(self):
        """Pose reported by the robot itself: the live map channel while mapping, else its SLAM localization
        (/slam/localization/odometry through the bridge) on the working map."""
        rt = self.live_map()
        if rt and rt.get("robot"):
            x, y = mapview.px_to_m(rt["robot"][0], rt["robot"][1], rt)
            return {"x": x, "y": y, "yaw": rt["robot"][2], "source": "robot (live)", "at": self.live.snapshot()["realtime_at"],
                    "map_id": None}
        sp = self.fresh_slam()
        if sp and self.working:
            return {"x": sp["x"], "y": sp["y"], "yaw": sp["yaw"], "source": "robot (SLAM)", "at": sp["at"],
                    "map_id": self.working}
        mp = self.mqtt_pose()
        if mp and self.working:
            return {"x": mp["x"], "y": mp["y"], "yaw": mp["yaw"], "source": "robot (SLAM, MQTT)", "at": mp["at"],
                    "map_id": self.working}
        return None

    def mqtt_pose(self, max_age=3.0):
        """The robot's pose from MQTT /loc_tele/current_pose (no bridge needed), while its SLAM is localizing."""
        p = self.live.snapshot().get("robot_pose")
        if p and time.time() - p["at"] < max_age and self.loc_running:
            return p
        return None

    def pose_estimate(self):
        """Start point for the console planner: the robot's own report if any, else the believed pose."""
        if self.onprem_mode():
            loc = self.onprem_loc()
            p = loc.get("pose")
            if p and self.working:
                return {"x": p[0], "y": p[1], "yaw": p[2], "source": "On-Prem", "at": time.time(), "map_id": self.working}
            return None
        live = self.live_pose()
        if live:
            return live
        p = self.pose
        if p and self.working and p.get("map_id") == self.working:
            return p
        return None

    # ------------------------------------------------------------- maps
    async def map_view(self, map_id, force=False):
        """The map from the robot (saved on this PC each time), or this PC's copy when the robot can't give it."""
        map_id = str(map_id)
        cached = self.map_cache.get(map_id)
        stale_copy = cached and cached["meta"].get("saved") and not self._map_err and map_id not in self._not_on_robot
        if force or not cached or stale_copy:
            saved = self.store.load(map_id)
            if saved and not force and (self._map_err or map_id in self._not_on_robot):
                self.map_cache[map_id] = {"meta": saved["meta"], "png": saved["png"]}   # don't wait for a dead service
                return self.map_cache[map_id]
            try:
                info = await asyncio.to_thread(self.api.map_image, map_id)
            except RpcError as exc:
                if not saved:
                    raise
                if exc.robot_code:                      # the robot answered: it doesn't have this map
                    self._not_on_robot.add(map_id)
                self.map_cache[map_id] = {"meta": saved["meta"], "png": saved["png"]}
                return self.map_cache[map_id]
            meta = {k: info[k] for k in ("w", "h", "res", "ox", "oy")}
            self.map_cache[map_id] = {"meta": meta | {"name": info["name"], "id": map_id}, "png": info["png"]}
            try:
                self.store.save(map_id, info["name"], info["png"], meta | {"rotate": info.get("rotate", 0.0)})
            except OSError:
                pass
        return self.map_cache[map_id]

    def live_map(self, max_age=5.0):
        snap = self.live.snapshot()
        rt = snap["realtime"]
        if rt and rt["png"] and time.time() - snap["realtime_at"] < max_age:
            return rt
        return None

    # ------------------------------------------------------------ poller
    async def poll_once(self, tick):
        """One poll round. Navigation is read every round, the map service every 5th; each keeps its last result,
        so a round that skips the map does not hide a map service that is down (no on/off flapping)."""
        if tick % 15 == 0:
            self._record_history()
        if self.onprem_mode():
            await self.poll_onprem()
            return
        task_id = self.trip["task_id"] if self.trip and not self.trip.get("ended") else "0"
        # idle: every 5th round only - each ActionGetState(0) is an error line in the X2's navigation log
        if task_id != "0" or tick % 5 == 0 or self.nav_state == "UNKNOWN":
            try:
                self.nav_task, self.nav_state = await asyncio.to_thread(self.api.navigation_state, task_id)
                self._nav_err = ""
            except Exception as exc:  # never let the poller die
                fresh = task_id != "0" and time.time() - self.trip["started"] < TRIP_IDLE_S
                if not (isinstance(exc, RpcError) and exc.robot_code and fresh):
                    self._nav_err = str(exc) if isinstance(exc, RpcError) else f"{exc.__class__.__name__}: {exc}"
                # else: the robot answered but doesn't know the task yet - its goal is still on its way (navigator.py)
        if tick % 5 == 0 or (not self.maps and not self._map_err):
            try:
                self.working = await asyncio.to_thread(self.api.working_map)
                if tick % 15 == 0 or not self.maps:
                    self.maps = await asyncio.to_thread(self.api.list_maps)
                self._map_err = ""
                if (self.working, self.maps) != getattr(self, "_indexed", None):
                    self._indexed = (self.working, list(self.maps))
                    try:
                        self.store.save_index(self.working, self.maps)          # for when the map service is down
                    except OSError:
                        pass
            except Exception as exc:
                self._map_err = str(exc) if isinstance(exc, RpcError) else f"{exc.__class__.__name__}: {exc}"
        if tick % 5 == 0 or (self.reloc and not self.reloc.get("ended")):    # every round while relocalizing
            await self.read_loc_running()
        err = self._map_err or self._nav_err
        self.api_ok, self.api_error = not err, err

    async def poll_onprem(self):
        """slam = "onprem": X2 On-Prem's state stands for the map service and the navigation (nothing asks AgiBot's)."""
        svc = self.onprem_svc
        st = await asyncio.to_thread(svc.probe, 1.5) if svc else None
        self.onprem = st
        loc = (st or {}).get("localizing") or {}
        name = loc.get("map")
        self.working = f"onprem:{name}" if name else None
        self.maps = [{"id": f"onprem:{m['name']}", "name": m["name"]} for m in (st or {}).get("maps") or []]
        self.loc_running = loc.get("status") == "tracking"
        self.loc_running_at = time.time()
        job = self.onprem_job()
        self.nav_task, self.nav_state = ("onprem", "RUNNING") if job else ("0", "IDLE")
        self.api_ok, self.api_error = (True, "") if st else (False, "X2 On-Prem isn't running - open the On-Prem page")

    async def poll_forever(self):
        tick = 0
        while True:
            if self.cfg.get("robot", "x2") != "x2":         # the D1 is selected: leave the X2 alone
                await asyncio.sleep(2)
                continue
            if self.onprem_mode():
                await self.poll_once(tick)
                tick += 1
                await asyncio.sleep(1)
                continue
            await self.poll_once(tick)
            if tick % 2 == 0:
                try:
                    await self.check_scan_match()
                except Exception:  # a map that can't be read: no LiDAR check this round
                    self.scan_match = None
            self._update_trip()
            self._update_reloc()
            tick += 1
            await asyncio.sleep(2)

    def _record_history(self):
        b = self.live.snapshot()["battery"]
        if b is not None:
            self.history.append((round(time.time()), round(float(b), 1)))
            del self.history[:-720]

    # ------------------------------------------------------- guided trips
    def start_trip(self, room, task_id):
        self.trip = {"room": room["name"], "x": room["x"], "y": room["y"], "task_id": str(task_id),
                     "started": time.time(), "state": "STARTING", "ended": None}

    def _update_trip(self):
        """Follow the trip's task by the robot's reports. The navigator starts the trip BEFORE it sends the goal (so
        STOP and Pause can name the task at once) and the X2 holds that request up to NAV_SEND_TIMEOUT (3 s): until
        TRIP_IDLE_S the robot may simply not have the task yet, so only an older IDLE ends the trip."""
        t = self.trip
        if not t or t.get("ended"):
            return
        if self.nav_task == t["task_id"]:
            t["state"] = self.nav_state
            age = time.time() - t["started"]
            done = self.nav_state in ("SUCCESS", "FAILED") and age > TRIP_DONE_S
            if done or (self.nav_state == "IDLE" and age > TRIP_IDLE_S):
                t["ended"] = time.time()

    # ------------------------------------------------------ relocalization
    # ------------------------------------------------- LiDAR vs the map
    async def map_field(self, map_id):
        map_id = str(map_id)
        if map_id not in self.fields:
            mv = await self.map_view(map_id)
            self.fields[map_id] = await asyncio.to_thread(scanmatch.MapField, mv["png"], mv["meta"])
        return self.fields[map_id]

    def fresh_scan(self, max_age=5.0):
        s = self.bridge.scan2d
        return s[0] if s and s[0] and time.time() - s[1] < max_age else None

    def fresh_slam(self, max_age=3.0):
        p = self.bridge.slam_pose
        return p if p and time.time() - p["at"] < max_age else None

    def scan_pose(self):
        """The robot's SLAM pose when the latest LiDAR sweep arrived (its points belong there, not at the newest pose
        of a robot that has walked or turned since), or None."""
        s = self.bridge.scan2d
        return s[2] if s and len(s) > 2 else None

    async def check_scan_match(self):
        """Place the latest LiDAR scan at the robot's own pose estimate and measure how much of it lies on walls."""
        scan, sp = self.fresh_scan(), self.scan_pose() or self.fresh_slam()
        if not (scan and sp and self.working):
            self.scan_match = None
            return
        field = await self.map_field(self.working)
        score, on = field.score(scan, sp["x"], sp["y"], sp["yaw"])
        self.scan_match = {"on": round(on, 3), "score": round(score, 3), "points": len(scan), "at": time.time(),
                           "map_id": self.working}
        self.bad_fits = self.bad_fits + 1 if on < SCAN_FIT_BAD else 0

    async def read_loc_running(self):
        """The robot SLAM's own localization state (SLAMGetCurrentLocalizationState isRunning); None if unknown."""
        try:
            running = await asyncio.to_thread(self.api.localization_running)
        except Exception:  # unreachable or not answering: unknown
            running = None
        self.loc_running, self.loc_running_at = running, time.time()
        self._loc_reads += 1
        r = self.reloc
        if running is False:
            self.slam_confirmed = None                       # it stopped localizing: its last fix no longer holds
            if r and not r.get("ended"):
                r["saw_stopped"] = True
        return running

    def start_reloc(self, map_id, how="global", running_before=None):
        """A relocalization has begun. how: "global" (the robot searches the whole map; it stops its localization
        before it answers) or "pose" (start_relocalization + /relocalization_pose; the robot stops it on receipt).
        Robot logs 2026-12-09: on success its SLAM restarts localization (SetRelocalizationResult ->
        SLAMStartLocalization); on failure it stays stopped (result 4201)."""
        self.reloc = {"map_id": str(map_id), "name": self.map_name(map_id), "started": time.time(), "result": None,
                      "ended": None, "via": how, "saw_stopped": how == "global" or running_before is False,
                      "reads_at_start": self._loc_reads}

    def _update_reloc(self):
        r = self.reloc
        if not r or r.get("ended"):
            return
        loc_id, _ = self.localized_map()
        # only the robot's own report counts: its navigation refuses goals until it says so (2026-12-09: a goal sent
        # while only the LiDAR fitted the map timed out). The LiDAR fit is shown in the Relocalize panel as a hint.
        if loc_id == r["map_id"]:
            r["result"], r["ended"] = "success", time.time()
            r["how"] = "robot"
            self.slam_confirmed = r["map_id"]
            self._log_reloc("OK", f"Relocalized on {r['name']}: the robot confirmed it")
        elif self.loc_running and r.get("saw_stopped") and self._loc_reads > r.get("reads_at_start", 0):
            # its SLAM stopped for the search and runs again: it found itself (the robot's own report)
            r["result"], r["ended"] = "success", time.time()
            r["how"] = "slam"
            self.slam_confirmed = r["map_id"]
            self._log_reloc("OK", f"Relocalized on {r['name']}: the robot's SLAM found itself and localizes again")
        elif time.time() - r["started"] > RELOC_TIMEOUT_S:
            r["result"], r["ended"] = "timeout", time.time()
            self._log_reloc("FAILED", f"Relocalization on {r['name']}: no result from the robot within {RELOC_TIMEOUT_S} s")

    def _log_reloc(self, level, text):
        log = getattr(self.api, "log", None)
        if log is not None:
            log.add(level, text)
