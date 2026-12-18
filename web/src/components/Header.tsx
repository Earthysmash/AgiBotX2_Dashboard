import { ArrowLeftRight, Bell, Check, ChevronDown, Menu, Moon, OctagonX, Settings, Sun, Wrench } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { getJSON, send } from "../api";
import { errorToast, useApp } from "../context";
import { d1Stop, useD1 } from "../d1";
import { ROBOT_IDS, ROBOTS, useSwitchRobot } from "../robots";
import { cx, parseLog } from "../util";
import { StatusDot, type Tone } from "./ui";

function useOutside(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const f = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && close();
    document.addEventListener("mousedown", f);
    return () => document.removeEventListener("mousedown", f);
  }, [open, close]);
  return ref;
}

function Pill({ tone, label, value, pulse }: { tone: Tone; label: string; value: ReactNode; pulse?: boolean }) {
  return (
    <span className="flex items-center gap-2 rounded-lg border border-gray-200 bg-white px-3 py-2 text-theme-sm dark:border-gray-800 dark:bg-gray-900">
      <StatusDot tone={tone} pulse={pulse} />
      <span className="text-gray-500 dark:text-gray-400">{label}</span>
      <span className="max-w-[160px] truncate font-medium text-gray-800 dark:text-white/90">{value}</span>
    </span>
  );
}

const LINK_TABS: { id: "lan" | "wifi"; label: string; name: string }[] = [
  { id: "lan", label: "LAN", name: "LAN cable (10.0.1.x)" },
  { id: "wifi", label: "AP", name: "robot Wi-Fi hotspot (192.168.88.x)" },
];

/** The console uses the robot's hotspot but this PC's Wi-Fi is not on it: nothing on the robot can answer. */
const offRobotAp = (s: { link?: string; pc_wifi?: { on_robot_ap: boolean } | null }) => s.link === "wifi" && !!s.pc_wifi && !s.pc_wifi.on_robot_ap;

/** The console's trip / tour job states in which it may still send the robot somewhere (navigator.busy()). */
const JOB_BUSY = ["planning", "running", "paused", "dwell"];
const STALE = "The console server is not answering - these are the last values it sent";

/** LAN / AP: which way the console reaches the robot. One click switches the addresses (no Save needed). */
function LinkSwitch() {
  const { state, offline, notify, refresh } = useApp();
  const [busy, setBusy] = useState(false);
  if (!state) return null;
  const cur = state.link ?? "custom";
  const up = state.links_up ?? {};
  const wifi = state.pc_wifi;
  // the robot hotspot needs this PC's Wi-Fi on it; Windows often goes back to a network with internet by itself
  const offAp = wifi && !wifi.on_robot_ap
    ? wifi.ssid ? `this PC's Wi-Fi is on "${wifi.ssid}", not the robot's hotspot` : "this PC's Wi-Fi is not connected to the robot's hotspot"
    : null;
  const pick = async (id: "lan" | "wifi") => {
    if (id === cur || busy) return;
    setBusy(true);
    try {
      const r = await send("POST", "/api/link", { link: id });
      const unreachable = r.reachable === false;
      notify(unreachable ? "warning" : "success", {
        title: r.message,
        reason: unreachable
          ? id === "wifi"
            ? `This PC does not reach the robot's hotspot${offAp ? ` - ${offAp}` : ""}: connect its Wi-Fi to the robot's own network (named after its serial number).`
            : "This PC does not reach the robot on the LAN: check the cable (this PC must be 10.0.1.100/24)."
          : "Live state and the robot API reconnect within a few seconds.",
      });
      refresh();
    } catch (e) {
      notify("error", errorToast(e, "Couldn't switch the robot link"));
    }
    setBusy(false);
  };
  return (
    <span className="flex items-center gap-0.5 rounded-lg border border-gray-200 bg-white p-0.5 dark:border-gray-800 dark:bg-gray-900" role="tablist" aria-label="Robot link">
      {LINK_TABS.map((t) => {
        const on = cur === t.id;
        const reach = up[t.id];
        return (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={on}
            disabled={busy || offline}
            onClick={() => pick(t.id)}
            title={`${t.name}: ${reach ? "the robot answers from this PC" : reach === false ? "the robot does not answer from this PC" : "checking…"}${t.id === "wifi" && offAp ? ` - ${offAp}` : ""}${on ? " (in use)" : " - click to switch"}`}
            className={cx(
              "flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-theme-sm font-medium transition",
              on ? "bg-brand-500 text-white" : "text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/5",
            )}
          >
            <span className={cx("h-1.5 w-1.5 rounded-full", reach ? "bg-success-500" : reach === false ? (on ? "bg-white/60" : "bg-gray-300 dark:bg-gray-600") : "bg-gray-300")} />
            {t.label}
          </button>
        );
      })}
      {cur === "custom" && <span className="px-2 text-theme-xs text-gray-500 dark:text-gray-400">Custom</span>}
    </span>
  );
}

const KIND_TONE: Record<string, string> = {
  COMMAND: "bg-brand-500", OK: "bg-success-500", FAILED: "bg-error-500", DECLINED: "bg-warning-500",
};

export function Header({ onToggle }: { onToggle: () => void }) {
  const { state, offline, dark, toggleDark, run, notify } = useApp();
  const d1 = useD1();
  const switchTo = useSwitchRobot();
  const robot = state?.robot ?? "x2";
  const R = ROBOTS[robot];
  const [bellOpen, setBellOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [seenLast, setSeenLast] = useState<string | null>(null);     // the newest log line when the bell was last looked at
  const bellRef = useOutside(bellOpen, () => setBellOpen(false));
  const menuRef = useOutside(menuOpen, () => setMenuOpen(false));

  useEffect(() => {
    const load = () => getJSON<{ lines: string[] }>("/api/log").then((d) => setLines(d.lines)).catch(() => {});
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);

  // STOP shows while anything may still move the robot: the console's trip / tour (also while it plans a leg or waits
  // at a stop - the robot's own state then reads SUCCESS / IDLE), a trip leg the robot was given, or the robot's
  // navigation itself (read every 2 s, so it lags at the start of each leg)
  const navigating =
    robot === "x2" &&
    !!state &&
    ((!!state.job && JOB_BUSY.includes(state.job.state)) || (!!state.trip && !state.trip.ended) || ["RUNNING", "PAUSED"].includes(state.nav.state));
  const m = d1.target?.motion;
  const d1Stoppable = robot === "d1" && d1.up && (m?.online || m?.requested);
  const stopD1 = async () => {
    try {
      await d1Stop();
      notify("success", { title: "D1 STOP sent", reason: "Motion permission is off: follow and teleop now send zero velocity.", hint: "Enable again from D1 Control when it is safe." });
    } catch (e) {
      notify("error", errorToast(e, "Couldn't send STOP to the D1"));
    }
  };
  // unread = the lines after the newest one already seen; the log keeps only its last 300 lines, so its length stops
  // growing and can't be used as a counter
  const newest = lines.length ? lines[lines.length - 1] : null;
  const seenAt = seenLast === null ? -1 : lines.lastIndexOf(seenLast);
  const unread = seenAt < 0 ? lines.length : lines.length - 1 - seenAt;
  useEffect(() => {
    if (bellOpen) setSeenLast(newest);         // lines that arrive while the list is open are seen too
  }, [bellOpen, newest]);
  const loc = state?.localized;
  const onWorking = !!loc?.id && loc.id === state?.working.id;

  return (
    <header className="sticky top-0 z-40 flex w-full border-b border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900">
      <div className="flex grow items-center justify-between gap-3 px-3 py-3 lg:px-6 lg:py-4">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onToggle}
            aria-label="Toggle sidebar"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-gray-200 text-gray-500 hover:bg-gray-100 lg:h-11 lg:w-11 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5"
          >
            <Menu className="h-5 w-5" />
          </button>
          {state && robot === "d1" && (
            <div className={cx("hidden min-w-0 items-center gap-2 lg:flex", offline && "opacity-50 grayscale")} title={offline ? STALE : undefined}>
              <Pill tone={d1.up ? "success" : "light"} label="D1 server" value={d1.service?.running ? "Running" : d1.service?.external ? "External" : d1.up ? "Running" : "Stopped"} />
              <Pill tone={!d1.health ? "light" : d1.health.stale ? "warning" : "success"} label="Camera" value={!d1.health ? "—" : d1.health.stale ? "Stale" : "Live"} />
              <Pill
                tone={!m?.online ? "light" : m.state === "FAULT" ? "error" : m.requested ? "warning" : "success"}
                label="Bridge"
                value={m?.online ? `${m.state}${m.requested ? " · armed" : ""}` : "Offline"}
                pulse={!!m?.requested}
              />
            </div>
          )}
          {state && robot === "x2" && (
            <div className={cx("hidden min-w-0 items-center gap-2 lg:flex", offline && "opacity-50 grayscale")} title={offline ? STALE : undefined}>
              <LinkSwitch />
              <Pill
                tone={state.api.ok ? "success" : state.api.ok === false ? (state.api.short && !offRobotAp(state) ? "warning" : "error") : "light"}
                label="API"
                value={state.api.ok ? "Online" : state.api.ok === false ? (offRobotAp(state) ? "Offline" : state.api.short ? "Map service off" : "Offline") : "…"}
              />
              <Pill tone={state.live.status === "online" ? "success" : "error"} label="Live" value={state.live.status === "online" ? "Online" : "Offline"} />
              <Pill
                tone={onWorking ? "success" : loc?.id ? "warning" : "light"}
                label="Localized"
                value={onWorking ? state.working.name : loc?.id ? "Other map" : "No"}
              />
            </div>
          )}
        </div>

        <div className="flex items-center gap-2 lg:gap-3">
          {navigating && (
            <button
              type="button"
              onClick={() => run("nav-cancel")}
              className="pulse-ring flex items-center gap-2 rounded-lg bg-error-500 px-4 py-2.5 text-sm font-semibold text-white shadow-theme-xs hover:bg-error-600"
            >
              <OctagonX className="h-5 w-5" />
              <span className="hidden sm:inline">STOP NAVIGATION</span>
              <span className="sm:hidden">STOP</span>
            </button>
          )}
          {d1Stoppable && (
            <button
              type="button"
              onClick={stopD1}
              title="Motion permission off - follow and teleop send zero velocity"
              className={cx(
                "flex items-center gap-2 rounded-lg bg-error-500 px-4 py-2.5 text-sm font-semibold text-white shadow-theme-xs hover:bg-error-600",
                m?.requested && "pulse-ring",
              )}
            >
              <OctagonX className="h-5 w-5" />
              <span className="hidden sm:inline">STOP D1</span>
              <span className="sm:hidden">STOP</span>
            </button>
          )}
          {robot === "x2" && state?.read_only && (
            <span className="hidden rounded-full bg-warning-50 px-3 py-1.5 text-theme-xs font-semibold text-warning-700 sm:inline dark:bg-warning-500/15 dark:text-orange-400">
              READ-ONLY
            </span>
          )}
          <button
            type="button"
            onClick={toggleDark}
            aria-label="Toggle dark mode"
            className="flex h-11 w-11 items-center justify-center rounded-full border border-gray-200 bg-white text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
          >
            {dark ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
          </button>

          <div className="relative" ref={bellRef}>
            <button
              type="button"
              aria-label="Recent commands"
              onClick={() => {
                setBellOpen((o) => !o);
                setSeenLast(newest);
              }}
              className="relative flex h-11 w-11 items-center justify-center rounded-full border border-gray-200 bg-white text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
            >
              {unread > 0 && (
                <span className="absolute right-0 top-0.5 z-10 flex h-2 w-2">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-orange-400 opacity-75" />
                  <span className="relative inline-flex h-2 w-2 rounded-full bg-orange-400" />
                </span>
              )}
              <Bell className="h-5 w-5" />
            </button>
            {bellOpen && (
              <div className="absolute right-0 mt-3 w-[340px] max-w-[calc(100vw-2rem)] rounded-2xl border border-gray-200 bg-white p-3 shadow-theme-lg dark:border-gray-800 dark:bg-gray-900">
                <div className="mb-3 flex items-center justify-between border-b border-gray-100 px-2 pb-3 dark:border-gray-800">
                  <h5 className="text-lg font-semibold text-gray-800 dark:text-white/90">Commands</h5>
                  <span className="text-theme-xs text-gray-500 dark:text-gray-400">this session</span>
                </div>
                <ul className="custom-scrollbar max-h-[320px] overflow-y-auto">
                  {lines.length === 0 && <li className="px-2 py-6 text-center text-sm text-gray-500 dark:text-gray-400">No commands sent yet</li>}
                  {lines
                    .slice(-8)
                    .reverse()
                    .map((l, i) => {
                      const p = parseLog(l);
                      return (
                        <li key={i} className="flex gap-3 rounded-lg px-2 py-2.5 hover:bg-gray-100 dark:hover:bg-white/5">
                          <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", KIND_TONE[p.kind] ?? "bg-gray-400")} />
                          <span className="min-w-0">
                            <span className="block truncate text-theme-sm text-gray-800 dark:text-white/90">{p.text}</span>
                            <span className="text-theme-xs text-gray-500 dark:text-gray-400">
                              {p.kind} · {p.time}
                            </span>
                          </span>
                        </li>
                      );
                    })}
                </ul>
                <a
                  href="#/activity"
                  onClick={() => setBellOpen(false)}
                  className="mt-3 flex justify-center rounded-lg border border-gray-300 bg-white p-3 text-theme-sm font-medium text-gray-700 shadow-theme-xs hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400 dark:hover:bg-gray-700"
                >
                  View activity log
                </a>
              </div>
            )}
          </div>

          <div className="relative" ref={menuRef}>
            <button type="button" onClick={() => setMenuOpen((o) => !o)} className="flex items-center gap-3 text-gray-700 dark:text-gray-400">
              <span className="flex h-11 w-11 items-center justify-center overflow-hidden rounded-full bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400">
                <R.Icon className="h-6 w-6" />
              </span>
              <span className="hidden text-theme-sm font-medium sm:block">{R.short}</span>
              <ChevronDown className={cx("hidden h-4 w-4 transition sm:block", menuOpen && "rotate-180")} />
            </button>
            {menuOpen && state && (
              <div className="absolute right-0 mt-4 w-[300px] rounded-2xl border border-gray-200 bg-white p-3 shadow-theme-lg dark:border-gray-800 dark:bg-gray-900">
                <p className="flex items-center gap-2 px-2 pb-2 text-theme-xs font-medium uppercase text-gray-400">
                  <ArrowLeftRight className="h-3.5 w-3.5" /> Robot
                </p>
                <div className="space-y-1">
                  {ROBOT_IDS.map((id) => {
                    const r = ROBOTS[id];
                    const on = id === robot;
                    return (
                      <button
                        key={id}
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          switchTo(id);
                        }}
                        className={cx(
                          "flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left transition",
                          on ? "bg-brand-50 dark:bg-brand-500/[0.12]" : "hover:bg-gray-100 dark:hover:bg-white/5",
                        )}
                      >
                        <span className={cx("flex h-9 w-9 shrink-0 items-center justify-center rounded-full", on ? "bg-brand-500 text-white" : "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400")}>
                          <r.Icon className="h-5 w-5" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block text-theme-sm font-medium text-gray-800 dark:text-white/90">{r.name}</span>
                          <span className="block truncate text-theme-xs text-gray-500 dark:text-gray-400">{r.role}</span>
                        </span>
                        {on && <Check className="h-4 w-4 shrink-0 text-brand-500" />}
                      </button>
                    );
                  })}
                </div>
                <div className="mt-3 space-y-1 border-y border-gray-200 py-3 text-theme-sm dark:border-gray-800">
                  {(robot === "x2"
                    ? [
                        ["Mode", state.mode || "—"],
                        ["Battery", state.battery !== null ? `${Math.round(state.battery)}%` : "—"],
                        ["Working map", state.working.name || "none"],
                      ]
                    : [
                        ["D1 server", d1.up ? d1.url.replace(/^https?:[/][/]/, "") : "stopped"],
                        ["Bridge", m?.online ? `${m.selected_mode || m.mode} · ${m.state}` : "offline"],
                        ["SDK mode", m?.robot_mode != null ? String(m.robot_mode) : "—"],
                      ]
                  )
                    .concat([["Console", `v${state.version}`]])
                    .map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-3 px-2 py-1">
                        <span className="text-gray-500 dark:text-gray-400">{k}</span>
                        <span className="truncate font-medium text-gray-700 dark:text-gray-300">{v}</span>
                      </div>
                    ))}
                </div>
                <a
                  href={robot === "x2" ? "#/settings" : "#/d1-setup"}
                  onClick={() => setMenuOpen(false)}
                  className="mt-3 flex items-center gap-3 rounded-lg px-3 py-2 text-theme-sm font-medium text-gray-700 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-white/5 dark:hover:text-gray-300"
                >
                  {robot === "x2" ? <Settings className="h-5 w-5 text-gray-500" /> : <Wrench className="h-5 w-5 text-gray-500" />}
                  {robot === "x2" ? "Settings" : "D1 Setup"}
                </a>
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
