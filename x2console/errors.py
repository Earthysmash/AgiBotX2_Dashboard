"""Explain errors for the operator: a short title, WHY it happened and WHAT TO TRY.

The raw message (kept as `detail`) comes from aimdk.py / live.py / server.py. Patterns cover what the X2 and
Windows actually return: timeouts, refused connections, no route, HTTP 404/5xx from the robot's API, the robot
declining a command (header.code != 0), readiness checks, planning errors and the console's own safety rules.
"""
import re

TITLES = {
    "start-mapping": "Couldn't start mapping",
    "discard-mapping": "Couldn't discard the mapping run",
    "save-mapping": "Couldn't save the map",
    "set-working": "Couldn't set the working map",
    "relocalize": "Couldn't start relocalization",
    "relocalize-at": "Couldn't relocalize at that position",
    "relocalize-pose": "Couldn't send the position to the robot",
    "stop-reloc": "Couldn't stop relocalization",
    "navigate": "Couldn't start the trip",
    "tour": "Couldn't start the tour",
    "nav-pause": "Couldn't pause the robot",
    "nav-resume": "Couldn't resume the robot",
    "nav-cancel": "Couldn't stop the robot's navigation",
}

CONNECT_HINT = ("Check the robot is switched on and the LAN cable is plugged in (this PC needs a fixed address on the "
                "robot's LAN, such as 10.0.1.100/24). If you use Wi-Fi or the robot's hotspot, check the addresses in "
                "Settings.")

# The robot's map / SLAM side. On this X2 these answered 404 when the modules behind them never started: from the
# 2026-11-20 18:03 boot to 2026-12-02 its logs said "license denied: SignatureInvalid(5) ... default license missing signature"
# (MapManagerModule in map_manager.log; MappingModule / LocalizationModule / RelocalizationModule in the SLAM log).
# Found with the read-only tools/robot-inspect/inspect9.sh and inspect10.sh on 2026-12-02.
MAP_SERVICES = ("MappingService", "LocalizationService", "RelocalizationService", "SLAMLocalizationService")
MAP_GETTERS = ("GetStoredMapNames", "GetCurrentWorkingMap", "Get2DWholeMap", "SLAMGetCurrentLocalizationState")
MAP_DOWN = {"short": "Map service not answering",
            "hint": "If navigation and live state still work (top bar), only the robot's map service stopped - it may be "
                    "restarting. Wait a minute; if it keeps going on and off, restart the robot."}
MAP_LICENSE = {
    "short": "Map service off (robot license)",
    "hint": "Only AgiBot after-sales can fix this, with a correctly signed license - send them the license error "
            "(full text, read-only, from the console folder: powershell -ExecutionPolicy Bypass -File "
            "tools\\robot-inspect\\x2-inspect.ps1 -Target agi@10.0.1.41 -Stage 10). Live state still works; maps, "
            "relocalization and trips to waypoints wait for the fix.",
}


HOTSPOT_HINT = ("Connect this PC's Wi-Fi to the robot's own hotspot (its name is the robot's serial number) - or switch "
                "Settings → Robot connection back to LAN cable.")
TUNNEL_HINT = ("Settings → Robot connection → Robot Wi-Fi: copy the tunnel command, run it in a terminal, type the robot "
               "password and keep that window open.")
NAV_WIFI_HINT = ("On the robot Wi-Fi the navigation board (soc1) answers at its own address, 192.168.88.138 on 2026-12-14. "
                 "If that changed or the hotspot keeps devices apart, use the tunnel instead (Settings → Robot connection → "
                 "Robot Wi-Fi) and set the API host to 127.0.0.1 - or switch back to the LAN cable.")


def _connect_hint(where):
    if where.startswith("192.168.88.") and not where.startswith("192.168.88.88"):
        return NAV_WIFI_HINT
    return HOTSPOT_HINT if where.startswith("192.168.88.") else CONNECT_HINT


def _target(msg):
    m = re.search(r"(?:at|from|MQTT)\s+(\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?)", msg)
    return m.group(1) if m else "the robot"


def _method(msg):
    m = re.search(r"/rpc/aimdk\.protocol\.(\w+/\w+)", msg) or re.match(r"(\w+):", msg)
    return m.group(1) if m else "this command"


def explain(message, robot_code=None, command=False):
    """-> {"reason", "hint"}. command=True: the failed call was meant to change the robot."""
    msg = str(message or "")
    low = msg.lower()
    where = _target(msg)

    # ---- D1 EDU (its PC server runs on this computer)
    if "d1 server not answering" in low:
        return {"reason": "The D1 server on this PC is not running, so there is no camera, detection or robot bridge link.",
                "hint": "Start it in D1 → Setup (or run python live_demo.py in the d1 folder)."}
    if "another d1 server already answers" in low:
        return {"reason": msg.split(" (")[0] + ".", "hint": "Close the other D1 window first, or keep using it as it is."}
    if "d1 python" in low:
        return {"reason": msg, "hint": "Install the D1 packages once into that Python (named above - the D1 does not use "
                                       "the console's .venv): <that python> -m pip install -r d1\\requirements.txt"}
    if "use the d1 panel" in low or "stay in the d1 panel" in low:
        return {"reason": "Arming, follow, teleop and special actions are only sent from the D1's own control panel.",
                "hint": "Open D1 → Control."}
    if "d1 has motion enabled" in low:
        return {"reason": "The D1 is armed (follow or teleop), so switching away could leave it moving unattended.",
                "hint": "Press STOP and wait for READY, then switch."}

    # ---- LiDAR alignment / sending a pose through the camera bridge (foxglove_bridge on soc0)
    if "no lidar scan" in low:
        return {"reason": "The console has no fresh LiDAR scan from the robot, so there is nothing to align.",
                "hint": "Check Sensors shows the bridge live, and that nothing covers the chest LiDAR - the robot sends "
                        "empty frames when its LiDAR has no data."}
    if "no camera bridge set" in low:
        return {"reason": "The position goes to the robot through foxglove_bridge, and no bridge address is set.",
                "hint": "Start foxglove_bridge on soc0 (Sensors page), then set its address in Settings → Robot connection."}
    if "clientpublish is off" in low:
        return {"reason": "The bridge on the robot runs with sending turned off, so it can't pass the position on.",
                "hint": "Restart foxglove_bridge with its default settings (client publish on)."}
    if "camera bridge" in low and ("refused" in low or "10061" in low or "timed out" in low or "timeout" in low
                                   or "did not introduce" in low or "invalidstatus" in low or "oserror" in low):
        url = re.search(r"wss?://[\w.\-]+(?::\d+)?", msg)
        return {"reason": f"The console couldn't reach foxglove_bridge on the robot ({url.group(0) if url else where}), "
                          "so nothing was sent.",
                "hint": "Start it on soc0 in an SSH session (Sensors page shows the command) and check Sensors says live."}

    if msg.startswith("Can't import"):
        return {"reason": msg.split(": ", 1)[-1],
                "hint": "Pick the map's PNG and its JSON together (as the console saves them in its data\\maps folder)."}

    if "read-only mode" in low:
        return {"reason": "Read-only mode is on, so the console blocks every command that changes the robot "
                          "(STOP still works).",
                "hint": "Turn it off in Settings → Safety if you mean to control the robot."}
    if "needs operator confirmation" in low:
        return {"reason": "The command was not confirmed in the console's dialog, so it was not sent.",
                "hint": "Use the buttons in the console; each one asks for confirmation first."}
    if "not allowed by this console" in low:
        return {"reason": "This console only sends map, localization and navigation commands, the robot's speech and "
                          "volume, and the optional greeting bow or wave (a preset, through the camera bridge) - never "
                          "joint or kinematics commands.",
                "hint": ""}
    # the live state (MQTT): a connection that went quiet or broke in the middle of a message is dropped and reopened
    if "mqtt broker" in low and "reconnecting" in low:
        return {"reason": f"The live state connection to {where} went quiet or broke in the middle of a message, so the "
                          "console dropped it and connects again.",
                "hint": _connect_hint(where) + " If it keeps happening, the robot's Wi-Fi or cable link is unsteady."}
    if msg.startswith("Not ready:"):
        checks = [c.strip() for c in msg[len("Not ready:"):].split(";") if c.strip()]
        hints = []
        joined = " ".join(checks).lower()
        if "api not reachable" in joined:
            hints.append(CONNECT_HINT)
        if "robot license" in joined:
            hints.append(MAP_LICENSE["hint"])
        if "live robot state offline" in joined:
            hints.append("The live state comes over MQTT from the robot (the address in Settings → Robot connection) - "
                         "check this PC's link to the robot.")
        if "no working map" in joined:
            hints.append("Set a working map in Mapping → Map library (★).")
        if "not localized" in joined:
            hints.append("Relocalize in Mapping, or point the robot position in Navigation → Robot position.")
        if "motion mode" in joined:
            hints.append("Put the robot in STAND_DEFAULT (standing) with its remote.")
        if "navigation running" in joined or "already running" in joined:
            hints.append("Wait for the current trip, or stop it with STOP NAVIGATION.")
        return {"reason": "Some checks before guiding failed: " + "; ".join(checks) + ".", "hint": " ".join(hints)}
    if "already running" in low:
        return {"reason": "Another trip or tour is still running; the console runs one at a time.",
                "hint": "Wait for it to finish, or stop it with STOP NAVIGATION in the top bar."}

    # ---- planning (console planner)
    if "robot position unknown" in low or "robot position is" in low:
        return {"reason": "The console doesn't know where the robot stands, so it can't plan a route from there.",
                "hint": "Navigation → Robot position → Set on map (press where the robot is, drag the way it faces)."}
    if "too close to a wall" in low or "outside the explored area" in low:
        return {"reason": "The waypoint is within the safety distance of a wall, or in an area the map never explored.",
                "hint": "Move the waypoint into open space (Navigation → edit), or lower the wall clearance in Settings."}
    if "behind a virtual wall" in low:
        return {"reason": msg, "hint": "Move the waypoint, or change the virtual walls (Navigation -> Virtual wall)."}
    if msg.startswith("No route") and "gap only about" in low:
        rest = msg.split(": ", 1)[-1]
        return {"reason": f"{rest[:1].upper()}{rest[1:]}: too narrow for the console's Wall clearance, and narrower than the robot (about 0.8 m).",
                "hint": "The map is probably off there (walls drawn out of line while mapping make the passage look narrower). "
                        "Map that passage again. A smaller Wall clearance (Settings) lets the console try it, but the robot's own planner may still refuse."}
    if msg.startswith("No route"):
        return {"reason": "No path on the map connects the robot to the waypoint while keeping the wall clearance.",
                "hint": "Check the robot position is right, the waypoint is in a reachable room, and doors were open while mapping."}
    if "outside the map" in low:
        return {"reason": "The position is outside the working map.",
                "hint": "Pick a point inside the map, or check that the right working map is set."}

    # ---- network / transport
    # robot Wi-Fi mode: the navigation board (soc1) is reached through an SSH tunnel on this PC
    if where.startswith(("127.0.0.1", "localhost")) and any(
            s in low for s in ("10061", "refused", "timed out", "timeout")):
        return {"reason": f"Nothing answers at {where} on this PC. In robot Wi-Fi mode that is the SSH tunnel to the "
                          "robot's navigation board, and it is not running (or its window was closed).",
                "hint": TUNNEL_HINT}
    if (_method(msg) in MAP_GETTERS or _method(msg).split("/")[-1] in MAP_GETTERS) and any(
            s in low for s in ("10061", "refused", "timed out", "timeout")):
        how = "refused the connection" if any(s in low for s in ("10061", "refused")) else "did not answer in time"
        return {"reason": f"The robot's map service at {where} {how} while reading {_method(msg)}.", **MAP_DOWN}
    if "timed out" in low or "timeout" in low:
        out = (" The command may or may not have reached the robot - check its state before trying again." if command else "")
        return {"reason": f"The robot did not answer at {where} within the time limit.{out}",
                "hint": _connect_hint(where) + " The service can also be busy right after boot - try again in a moment."}
    if "10061" in msg or "connection refused" in low or "actively refused" in low or "connectionrefused" in low:
        return {"reason": f"The robot refused the connection at {where}: nothing is listening on that port "
                          "(the robot is still booting, its software is restarting, or the port is wrong).",
                "hint": "Wait a minute after the robot boots and try again. Check the ports in Settings → Robot connection."}
    if any(s in msg for s in ("10065", "10051", "10060")) or "no route to host" in low or "network is unreachable" in low:
        return {"reason": f"This PC has no network path to {where}.", "hint": _connect_hint(where)}
    if "getaddrinfo" in low or "name or service not known" in low:
        return {"reason": "The robot address in Settings is not a valid host name or IP.",
                "hint": "Use an IP address such as 10.0.1.41 (Settings → Robot connection)."}
    if any(s in low for s in ("10054", "10053", "connection reset", "connectionreset", "connection aborted",
                              "connectionaborted", "connection closed", "broken pipe")):
        return {"reason": f"The connection to {where} was cut while talking to the robot.",
                "hint": "Check the cable or Wi-Fi; the robot's software may also have restarted."}

    # ---- HTTP answers from the robot's API
    m = re.search(r"HTTP (\d{3})", msg)
    if m:
        code = int(m.group(1))
        if code == 404 and _method(msg).split("/")[0] in MAP_SERVICES:
            return {"reason": f"The robot answers at {where}, but its map service ({_method(msg)}) is not running. On this X2 "
                              "that happened when the robot's license check failed at boot: its map, SLAM, localization and "
                              "relocalization modules refused to start (\"license denied ... default license missing "
                              "signature\" in its map_manager log, Nov 20 - Dec 2, 2026).",
                    **MAP_LICENSE}
        if code == 404:
            return {"reason": f"The robot's API at {where} does not offer {_method(msg)} right now.",
                    "hint": "The robot's map/navigation service may still be starting after a reboot - wait 1-2 minutes. "
                            "If it stays, the robot software may serve it on another port."}
        if code >= 500:
            return {"reason": f"The robot's API at {where} had an internal error while handling {_method(msg)}.",
                    "hint": "Try again. If it repeats, restart the robot's software (or the robot)."}
        return {"reason": f"The robot's API at {where} rejected the request (HTTP {code}).",
                "hint": "The request format may not match this firmware (v1.0.0.31)."}

    # ---- the robot answered but declined
    if robot_code is not None or "robot answered" in low or "robot code" in low:
        detail = msg.split(":", 1)[1].strip() if ":" in msg else msg
        if "no map is stored" in low:
            return {"reason": "The robot has no saved maps.", "hint": "Build a map in Mapping first."}
        if "map not found" in low:
            return {"reason": "The robot doesn't have that map (deleted, or a wrong map ID).",
                    "hint": "Pick a map from Mapping → Map library."}
        if "commonstate_" in low or "robot answered" in low:
            return {"reason": f"The robot's navigation refused the goal ({detail}).",
                    "hint": "Check the robot is localized and standing (STAND_DEFAULT), and that the goal is in open space."}
        return {"reason": f"The robot declined the command: {detail}.",
                "hint": "Check the robot's state on the Dashboard (mode, SLAM state) and try again."}
    if "invalid response" in low:
        return {"reason": "The robot answered with data the console can't read.",
                "hint": "The robot firmware may differ from v1.0.0.31 that this console was built for."}
    if "map not available" in low:
        return {"reason": msg, "hint": "The robot's map service may be busy or offline - try again in a moment."}
    return {"reason": msg, "hint": ""}


def describe(message, title, robot_code=None, command=False):
    return {"title": title, **explain(message, robot_code, command), "detail": str(message or "")}
