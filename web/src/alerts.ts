// Pop up a notification when something important changes on its own: the robot connection, the live state,
// the console server, a trip/tour ending, relocalization succeeding or timing out. Each says WHY.
import { useEffect, useRef } from "react";
import { useApp } from "./context";
import { useD1 } from "./d1";
import { fmtSecs } from "./util";

type Seen = {
  apiOk?: boolean | null;
  live?: string;
  offline?: boolean;
  job?: string;
  reloc?: string;
  ap?: string;
};

export function useEventAlerts() {
  const { state, offline, notify } = useApp();
  const seen = useRef<Seen>({});

  // the console server itself (this PC)
  useEffect(() => {
    const was = seen.current.offline;
    seen.current.offline = offline;
    if (offline && !was)
      notify("error", {
        title: "Console server not answering",
        reason: `The browser can't reach the console at ${window.location.origin}: its window was closed, or it stopped.`,
        hint: "Start it again with Start-AgiBot-Console.bat - this page reconnects by itself.",
      });
    else if (!offline && was) notify("success", { title: "Console server back", reason: "The page is receiving robot data again." });
  }, [offline, notify]);

  useEffect(() => {
    if (!state) return;
    const s = seen.current;
    if (state.robot !== "x2") {
      seen.current = { offline: s.offline };
      return;
    }

    // robot Wi-Fi in use, but this PC's Wi-Fi is not on the robot's hotspot: that alone explains why nothing on the
    // robot answers, so the API / live-state toasts wait (the Wi-Fi warning below says what to do)
    const w = state.pc_wifi;
    const offAp = state.link === "wifi" && !!w && !w.on_robot_ap;

    // robot API (maps, localization, navigation)
    const apiWas = s.apiOk;
    if (state.api.ok === false && apiWas !== false && !offAp)
      notify("error", {
        // the robot is reachable but its map service is off (robot license) - don't call that a lost connection
        title: state.api.short ? "Robot map service not running" : apiWas === true ? "Lost connection to the robot" : "Can't connect to the robot",
        reason: state.api.reason || state.api.error,
        hint: state.api.hint,
        detail: state.api.error,
      });
    else if (state.api.ok === true && apiWas === false)
      notify("success", { title: "Robot connected", reason: "The robot's API answers again (maps, localization, navigation)." });
    s.apiOk = state.api.ok;

    // live robot state over MQTT (battery, mode, localization)
    const liveWas = s.live;
    if (state.live.status === "offline" && liveWas !== "offline" && !offAp)
      notify("warning", {
        title: liveWas === "online" ? "Live robot state lost" : "Can't get the live robot state",
        reason: state.live.reason || state.live.error || "The robot's MQTT broker doesn't answer (its address is in Settings → Robot connection).",
        hint: state.live.hint || "Battery, mode and localization stay unknown until it reconnects; the console retries on its own.",
        detail: state.live.error,
      });
    else if (state.live.status === "online" && liveWas === "offline")
      notify("success", { title: "Live robot state connected", reason: "Battery, mode and localization are updating again." });
    s.live = state.live.status;

    // the Wi-Fi warning (Windows often goes back to a network with internet when the hotspot drops)
    const ap = state.link === "wifi" && w ? (w.on_robot_ap ? "on" : `off|${w.ssid ?? ""}`) : "";
    if (ap.startsWith("off") && s.ap !== ap)
      notify("warning", {
        title: s.ap === "on" ? "This PC left the robot's Wi-Fi" : "This PC is not on the robot's Wi-Fi",
        reason: `The console uses the robot's hotspot, but this PC's Wi-Fi is ${w?.ssid ? `on "${w.ssid}"` : "not connected"}, so the robot, its live state and the bridge can't be reached.`,
        hint: "Connect this PC's Wi-Fi to the robot's hotspot (named after its serial number). While you work with the robot, turn off \"Connect automatically\" for the other network so Windows doesn't switch back - or switch the console to LAN.",
      });
    else if (ap === "on" && s.ap?.startsWith("off")) notify("success", { title: "Back on the robot's Wi-Fi", reason: "This PC has an address on the robot's hotspot again." });
    s.ap = ap;

    // trip / tour finished
    const j = state.job;
    if (j?.ended) {
      const key = `${j.started}|${j.state}`;
      if (s.job !== undefined && s.job !== key) {
        const what = j.kind === "tour" ? `Tour "${j.name}"` : `Trip to ${j.name}`;
        if (j.state === "failed")
          notify("error", { title: `${what} stopped`, reason: j.reason ? `${j.message} ${j.reason}` : j.message, hint: j.hint });
        else if (j.state === "done") notify("success", { title: j.message || `${what} finished`, reason: `Took ${fmtSecs(j.elapsed)}.` });
        else if (j.state === "cancelled") notify("info", { title: `${what} stopped`, reason: j.message });
      }
      s.job = key;
    } else if (j) s.job = `${j.started}|running`;
    else s.job = "";

    // relocalization result
    const r = state.reloc;
    if (r?.ended) {
      const key = `${r.started}|${r.result}`;
      if (s.reloc !== undefined && s.reloc !== key) {
        if (r.result === "success") notify("success", { title: `Localized on ${r.name}`, reason: `The robot found its position after ${fmtSecs(r.elapsed)}.` });
        else if (r.result === "timeout")
          notify("warning", {
            title: "Relocalization not confirmed",
            reason: `The robot did not report being localized on ${r.name} within ${state.reloc_timeout} s.`,
            hint: "Make sure it stands still inside the mapped area, ideally near where mapping started, then try again - or point its position in Navigation.",
          });
      }
      s.reloc = key;
    } else s.reloc = r ? `${r.started}|running` : "";
  }, [state, notify]);
}

type D1Seen = { running?: boolean; online?: boolean; state?: string; stale?: boolean; events?: Set<string> };

const D1_TIER = {
  red: { kind: "error" as const, title: "D1: weapon-like object" },
  orange: { kind: "warning" as const, title: "D1: covered face in a policy zone" },
  blue: { kind: "info" as const, title: "D1: visitor in the watch zone" },
};

/** D1 EDU: server, camera, robot bridge and new events - only while the D1 is the selected robot. */
export function useD1Alerts() {
  const { state, notify } = useApp();
  const { service, health, target, events } = useD1();
  const active = state?.robot === "d1";
  const seen = useRef<D1Seen>({});

  useEffect(() => {
    if (!active) seen.current = {};
  }, [active]);

  // the D1 server process started by the console
  useEffect(() => {
    if (!active || !service) return;
    const was = seen.current.running;
    seen.current.running = service.running;
    // exit_code is set only once the process has really ended (not for a reply sent before it started)
    if (was && !service.running && !service.user_stopped && service.exit_code != null) {
      const last = [...service.log].reverse().find((l) => !l.includes("[D1 server exited"));
      notify("error", {
        title: "D1 server stopped on its own",
        reason: `It exited with code ${service.exit_code}: camera, detection and the robot bridge link are down.`,
        hint: "Read the last lines in D1 → Setup → Server output, fix it, then Start again.",
        detail: last,
      });
    }
  }, [active, service, notify]);

  // camera frames
  useEffect(() => {
    if (!active || !health) return;
    const stale = !!health.stale;
    const was = seen.current.stale;
    seen.current.stale = stale;
    if (stale && was === false)
      notify("warning", {
        title: "D1 camera stopped updating",
        reason: `No new frame from ${health.camera ?? "the camera"} for over a second${health.frame_age_seconds != null ? ` (last ${health.frame_age_seconds} s ago)` : ""}. Follow stops on stale frames.`,
        hint: "Check the SSH tunnel terminal (-L 18554) and that the D1 camera stream is running; the server reconnects by itself.",
      });
    else if (!stale && was === true) notify("success", { title: "D1 camera live again", reason: "Fresh frames are arriving." });
  }, [active, health, notify]);

  // robot bridge (robot_follow.py on the D1)
  useEffect(() => {
    if (!active || !target) return;
    const m = target.motion;
    if (!m) return;
    const s = seen.current;
    const wasOnline = s.online;
    const wasState = s.state;
    s.online = m.online;
    s.state = m.state;
    if (wasOnline === undefined) return;
    if (!m.online && wasOnline) {
      // a bridge that said STOPPED/FAULT just before going quiet was already explained
      if (wasState !== "STOPPED" && wasState !== "FAULT")
        notify("warning", {
        title: "D1 robot bridge stopped reporting",
        reason: "No heartbeat from robot_follow.py for over 1 s: it was closed, or the SSH tunnel or Wi-Fi dropped.",
        hint: "Check the tunnel and the D1 terminals. Keep the physical remote stop ready until it reconnects.",
      });
    } else if (m.online && !wasOnline)
      notify("success", { title: "D1 robot bridge connected", reason: `robot_follow.py is reporting (${m.selected_mode || m.mode}, ${m.state}).` });
    else if (m.online && m.state !== wasState) {
      if (m.state === "FAULT")
        notify("error", { title: "D1 bridge FAULT", reason: m.error || "The robot bridge reported a fault.", hint: "Read the D1 terminal (robot_follow.py output); use the physical remote stop if the robot moves." });
      else if (m.state === "STOPPED") notify("info", { title: "D1 bridge stopped", reason: "robot_follow.py was closed on the D1 (it sends zero velocity as it closes)." });
      else if (m.state === "WAITING" && m.error)
        notify("warning", { title: "D1 bridge waiting", reason: m.error, hint: "It retries by itself; check the tunnel and the SDK connection on the D1." });
    }
  }, [active, target, notify]);

  // new events (red / orange / blue) - only ones that appear after the page opened
  useEffect(() => {
    if (!active || !events) return;
    const s = seen.current;
    const ids = new Set(events.events.map((e) => e.id));
    if (s.events) {
      for (const e of events.events) {
        if (s.events.has(e.id)) continue;
        const t = D1_TIER[e.tier] ?? D1_TIER.red;
        notify(t.kind, { title: e.tier === "blue" ? t.title : `${t.title} (${e.label})`, reason: e.reason, hint: "Review it in D1 → Events (confirm or false alarm)." });
      }
    }
    s.events = ids;
  }, [active, events, notify]);
}

/** Visitor screening: a toast when someone rises to orange (face mostly hidden) - only events that appear after the
 *  page opened. Yellow is only noted on the Screening page; red rings the banner (RedAlertBanner) instead. */
export function useScreeningAlerts() {
  const { state, notify } = useApp();
  const seen = useRef<Set<string> | null>(null);
  const recent = state?.screening?.recent;
  useEffect(() => {
    if (!recent) return;
    if (seen.current) {
      for (const e of recent) {
        if (seen.current.has(e.id) || e.tier !== "orange") continue;
        notify("warning", {
          title: "Screening: orange - face mostly hidden",
          reason: `Wearing: ${e.items.join(", ") || "-"}`,
          hint: "Ask a staff member to check. The picture is in D1 → Screening → Events.",
        });
      }
    }
    seen.current = new Set([...(seen.current ?? []), ...recent.map((e) => e.id)]);
  }, [recent, notify]);
}
