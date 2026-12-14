"""Offline tests: error explanations (title / why / what to try) for real X2 and Windows error messages.
Run: .venv\\Scripts\\python.exe tests\\test_errors.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console.errors import describe, explain  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def has(info, *words):
    text = (info["reason"] + " " + info["hint"]).lower()
    return all(w.lower() in text for w in words)


# messages exactly as aimdk.py / live.py / server.py produce them (the 404 one happened on the robot on 2026-11-20)
CASES = [
    ("404 from the robot's API (a non-map service)",
     explain("ActionGetState: HTTP 404 from 10.0.1.41:50000 The resource '/rpc/aimdk.protocol.PncService/ActionGetState' was not found."),
     ("10.0.1.41:50000", "PncService/ActionGetState", "reboot")),
    # exactly what the console showed on 2026-12-02: the map modules are off because the robot's license check fails
    ("404 from the map service = robot license",
     explain("GetStoredMapNames: HTTP 404 from 10.0.1.41:50000 The resource '/rpc/aimdk.protocol.MappingService/GetStoredMapNames' was not found."),
     ("answers at 10.0.1.41:50000", "MappingService/GetStoredMapNames", "license", "AgiBot", "Live state still works")),
    ("404 from relocalization = robot license",
     explain("StartGlobalRelocalization: HTTP 404 from 10.0.1.41:50000 The resource "
             "'/rpc/aimdk.protocol.RelocalizationService/StartGlobalRelocalization' was not found.", command=True),
     ("RelocalizationService/StartGlobalRelocalization", "license")),
    ("robot Wi-Fi mode: the SSH tunnel is not running",
     explain("ActionGetState: robot unreachable at 127.0.0.1:53176 ([WinError 10061] No connection could be made because "
             "the target machine actively refused it)"),
     ("Nothing answers at 127.0.0.1:53176", "SSH tunnel", "Robot Wi-Fi", "robot password")),
    ("robot Wi-Fi mode: soc1's Wi-Fi address does not answer",
     explain("ActionGetState: robot unreachable at 192.168.88.138:53176 (timed out)"),
     ("192.168.88.138", "tunnel", "127.0.0.1")),
    ("robot Wi-Fi mode: this PC is not on the robot's hotspot",
     explain("MQTT 192.168.88.88:1883: TimeoutError: timed out"),
     ("192.168.88.88:1883", "hotspot", "LAN cable")),
    ("not ready because the map service is off",
     explain("Not ready: Robot map service off (robot license) - see the Dashboard; No working map - finish the Mapping wizard"),
     ("checks before guiding failed", "AgiBot", "Mapping → Map library")),
    ("timeout on a command warns the outcome is unknown",
     explain("StartMapping: robot unreachable at 10.0.1.41:50000 (timed out)", command=True),
     ("did not answer at 10.0.1.41:50000", "may or may not have reached", "LAN cable")),
    ("connection refused",
     explain("ActionGetState: robot unreachable at 10.0.1.41:53176 ([WinError 10061] No connection could be made "
             "because the target machine actively refused it)"),
     ("refused the connection at 10.0.1.41:53176", "booting")),
    # 2026-12-09 18:27: only the map service went down (navigation and live state kept working)
    ("map service refused, rest of the robot fine",
     explain("GetCurrentWorkingMap: robot unreachable at 10.0.1.41:50000 ([WinError 10061] No connection could be made "
             "because the target machine actively refused it)"),
     ("map service at 10.0.1.41:50000 refused", "GetCurrentWorkingMap", "restart the robot")),
    ("no route to the robot",
     explain("ActionGetState: robot unreachable at 10.0.1.41:53176 ([WinError 10065] A socket operation was attempted "
             "to an unreachable host)"),
     ("no network path to 10.0.1.41:53176", "10.0.1.100/24")),
    ("MQTT live state timeout", explain("MQTT 10.0.1.40:1883: TimeoutError: timed out"), ("10.0.1.40:1883",)),
    ("robot has no such map", explain("Get2DWholeMap: Map not found", robot_code="1"), ("doesn't have that map", "Map library")),
    ("robot has no maps", explain("GetStoredMapNames: no map is stored", robot_code="1"), ("no saved maps", "Build a map")),
    ("navigation refused the goal", explain("PlanningNaviToPose2D: robot answered CommonState_FAILED", "CommonState_FAILED"),
     ("refused the goal", "localized")),
    ("not ready lists the checks and what to do",
     explain("Not ready: Robot is not localized on the working map - Relocalize (Mapping tab); Motion mode SIT - needs "
             "STAND_DEFAULT or LOCOMOTION_DEFAULT"),
     ("checks before guiding failed", "Relocalize", "STAND_DEFAULT")),
    ("read-only", explain("Read-only mode is on (Settings) - command not sent"), ("Read-only mode is on", "Settings")),
    ("no route on the map", explain("No route: the waypoint cannot be reached from the robot position on this map"),
     ("No path on the map", "doors")),
    ("robot position unknown", explain("Robot position unknown - set it on the map (Navigation page)"),
     ("doesn't know where the robot stands", "Set on map")),
    ("waypoint next to a wall", explain("The waypoint is too close to a wall or outside the explored area - move it into open space"),
     ("safety distance", "open space")),
    ("connection reset", explain("Get2DWholeMap: robot unreachable at 10.0.1.41:50000 ([WinError 10054] An existing "
                                 "connection was forcibly closed by the remote host)"), ("was cut",)),
    ("HTTP 500", explain("GetHRPoint: HTTP 500 from 10.0.1.41:50000 An error occurred: 'Handle rpc failed, code: 1002.'"),
     ("internal error", "restart")),
]
for name, info, words in CASES:
    check(name, has(info, *words) and info["reason"], info["reason"] + " | " + info["hint"])

d = describe("StartMapping: robot unreachable at 10.0.1.41:50000 (timed out)", "Couldn't start mapping", command=True)
check("describe keeps title, reason, hint and the raw detail",
      d["title"] == "Couldn't start mapping" and d["reason"] and d["hint"] and d["detail"].startswith("StartMapping"))
check("unknown messages still give a reason", explain("Something odd")["reason"] == "Something odd")

LIC = "StartMapping: HTTP 404 from 10.0.1.41:50000 The resource '/rpc/aimdk.protocol.MappingService/StartMapping' was not found."
d = describe(LIC, "Couldn't start mapping", command=True)
check("map-service 404 on a command keeps the command title and gives the license reason",
      d["title"] == "Couldn't start mapping" and "license" in d["reason"] and d["detail"] == LIC, d["reason"][:90])
check("map-service 404 has a short status label", explain(LIC).get("short") == "Map service off (robot license)")
check("a map service that is down has a short status label", explain(
    "GetStoredMapNames: robot unreachable at 10.0.1.41:50000 (timed out)").get("short") == "Map service not answering")
check("other 404s have no short label", "short" not in explain(
    "ActionGetState: HTTP 404 from 10.0.1.41:53176 The resource '/rpc/aimdk.protocol.PncService/ActionGetState' was not found."))

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
