import { Bot, Cctv, ConciergeBell, Gamepad2, Gauge, Images, LayoutGrid, Map as MapIcon, MessageSquareText, MoreHorizontal, Radar, Route, ScanFace, ScrollText, Settings, ShieldAlert, Wrench } from "lucide-react";
import type { RobotId } from "../api";
import { useApp } from "../context";
import { useD1 } from "../d1";
import { ROBOT_IDS, ROBOTS, useSwitchRobot } from "../robots";
import { cx } from "../util";

export type PageId =
  | "dashboard" | "mapping" | "onprem" | "navigation" | "teleop" | "reception" | "assistant" | "sensors" | "joints" | "activity" | "settings"
  | "d1" | "d1-control" | "d1-events" | "d1-screening" | "d1-survey" | "d1-setup";

type NavGroup = { group: string; items: { id: PageId; label: string; Icon: typeof Bot }[] }[];

export const NAV: Record<RobotId, NavGroup> = {
  x2: [
    {
      group: "Menu",
      items: [
        { id: "dashboard", label: "Dashboard", Icon: LayoutGrid },
        { id: "mapping", label: "Mapping", Icon: MapIcon },
        { id: "onprem", label: "On-Prem", Icon: Radar },
        { id: "navigation", label: "Navigation", Icon: Route },
        { id: "teleop", label: "Teleop", Icon: Gamepad2 },
        { id: "reception", label: "Reception", Icon: ConciergeBell },
        { id: "assistant", label: "Assistant", Icon: MessageSquareText },
        { id: "sensors", label: "Sensors", Icon: Cctv },
        { id: "joints", label: "Joints", Icon: Gauge },
      ],
    },
    {
      group: "System",
      items: [
        { id: "activity", label: "Activity log", Icon: ScrollText },
        { id: "settings", label: "Settings", Icon: Settings },
      ],
    },
  ],
  d1: [
    {
      group: "Menu",
      items: [
        { id: "d1", label: "Dashboard", Icon: LayoutGrid },
        { id: "d1-control", label: "Teleop", Icon: Gamepad2 },
        { id: "d1-events", label: "Events", Icon: ShieldAlert },
        { id: "d1-screening", label: "Screening", Icon: ScanFace },
        { id: "d1-survey", label: "Survey", Icon: Images },
      ],
    },
    {
      group: "System",
      items: [
        { id: "d1-setup", label: "Setup", Icon: Wrench },
        { id: "activity", label: "Activity log", Icon: ScrollText },
      ],
    },
  ],
};

export const pagesOf = (robot: RobotId) => NAV[robot].flatMap((g) => g.items.map((i) => i.id));
export const ALL_PAGES = [...new Set(ROBOT_IDS.flatMap(pagesOf))];

const TONE = {
  red: "bg-error-50 text-error-600 dark:bg-error-500/15 dark:text-error-500",
  green: "bg-success-50 text-success-600 dark:bg-success-500/15 dark:text-success-500",
  blue: "bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400",
  amber: "bg-warning-50 text-warning-700 dark:bg-warning-500/15 dark:text-orange-400",
};

/** X2 Ultra / D1 EDU - which robot the whole console works with. */
function RobotSwitch({ wide }: { wide: boolean }) {
  const { state } = useApp();
  const switchTo = useSwitchRobot();
  const current = state?.robot;
  return (
    <div className={cx("mb-6 flex gap-1 rounded-xl bg-gray-100 p-1 dark:bg-gray-800/60", !wide && "xl:flex-col")}>
      {ROBOT_IDS.map((id) => {
        const r = ROBOTS[id];
        const on = current === id;
        return (
          <button
            key={id}
            type="button"
            title={`${r.name} - ${r.role}`}
            onClick={() => switchTo(id)}
            disabled={!state}
            className={cx(
              "flex flex-1 items-center justify-center gap-2 rounded-lg px-2 py-2 text-theme-sm font-medium transition",
              on
                ? "bg-white text-brand-500 shadow-theme-xs dark:bg-gray-900 dark:text-brand-400"
                : "text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-white",
            )}
          >
            <r.Icon className="h-5 w-5 shrink-0" strokeWidth={1.75} />
            {wide && <span className="whitespace-nowrap">{r.short}</span>}
          </button>
        );
      })}
    </div>
  );
}

export function Sidebar({ page, open, mobileOpen, onHover, onNavigate }: {
  page: PageId; open: boolean; mobileOpen: boolean; onHover: (v: boolean) => void; onNavigate: () => void;
}) {
  const { state, offline } = useApp();
  const d1 = useD1();
  const robot: RobotId = state?.robot ?? "x2";
  const wide = open || mobileOpen;
  const m = d1.target?.motion;

  const badge = (id: PageId) => {
    if (!state) return null;
    if (robot === "d1") {
      if (id === "d1-control" && m?.requested) return { text: "Armed", cls: TONE.red };
      if (id === "d1-events" && (d1.events?.pending ?? 0) > 0) return { text: String(d1.events?.pending), cls: TONE.amber };
      if (id === "d1-screening") {
        const sc = state.screening;
        if (sc?.alerts.length) return { text: "Red", cls: TONE.red };
        const flagged = (sc?.now.yellow ?? 0) + (sc?.now.orange ?? 0);
        if (sc?.on && flagged) return { text: String(flagged), cls: TONE.amber };
        if (sc?.on) return { text: "On", cls: TONE.green };
        return null;
      }
      if (id === "d1-setup" && d1.service?.running) return { text: "On", cls: TONE.green };
      if (id === "d1" && d1.health && !d1.health.stale) return { text: "Live", cls: TONE.green };
      return null;
    }
    if (id === "mapping" && state.main_state === "MAPPING") return { text: "Live", cls: TONE.red };
    if (id === "mapping" && state.reloc && !state.reloc.ended) return { text: "Reloc", cls: TONE.blue };
    if (id === "navigation" && state.job && !state.job.ended) return { text: state.job.kind === "tour" ? "Tour" : "Trip", cls: TONE.green };
    if (id === "reception" && state.trip && !state.trip.ended) return { text: "Guiding", cls: TONE.green };
    if (id === "sensors" && state.bridge.status === "live") return { text: "Live", cls: TONE.green };
    return null;
  };

  const R = ROBOTS[robot];
  let dotCls = "bg-gray-400";
  let statusText = "Connecting…";
  if (robot === "x2") {
    const apiOk = state?.api.ok;
    const mapOff = apiOk === false && !!state?.api.short;
    dotCls = apiOk ? "bg-success-500" : mapOff ? "bg-warning-500" : apiOk === false ? "bg-error-500" : "bg-gray-400";
    statusText = (apiOk ? "Connected" : mapOff ? "Map service off" : apiOk === false ? "API offline" : "Connecting…") + (state && state.battery !== null ? ` · ${Math.round(state.battery)}%` : "");
  } else {
    dotCls = !d1.up ? "bg-gray-400" : m?.online ? (m.state === "FAULT" ? "bg-error-500" : "bg-success-500") : "bg-warning-500";
    statusText = !d1.up ? "D1 server stopped" : m?.online ? `Bridge ${m.state}${m.requested ? " · armed" : ""}` : "Bridge offline";
  }
  if (offline) {                          // the last state shown would look live: say what is known
    dotCls = "bg-gray-400";
    statusText = "Console server not answering";
  }

  return (
    <aside
      onMouseEnter={() => onHover(true)}
      onMouseLeave={() => onHover(false)}
      className={cx(
        "fixed left-0 top-0 z-50 flex h-screen flex-col border-r border-gray-200 bg-white px-5 text-gray-900 transition-all duration-300 ease-in-out dark:border-gray-800 dark:bg-gray-900",
        wide ? "w-[290px]" : "w-[90px]",
        mobileOpen ? "translate-x-0" : "-translate-x-full xl:translate-x-0",
      )}
    >
      <a href={`#/${R.home}`} onClick={onNavigate} className={cx("flex items-center gap-3 pb-6 pt-8", !wide && "xl:justify-center")}>
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-white shadow-theme-xs">
          <R.Icon className="h-6 w-6" />
        </span>
        {wide && (
          <span className="leading-tight">
            <span className="block text-xl font-semibold text-gray-900 dark:text-white">AgiBot Console</span>
            <span className="block text-theme-xs text-gray-500 dark:text-gray-400">{R.short} · {R.tagline}</span>
          </span>
        )}
      </a>

      <RobotSwitch wide={wide} />

      <nav className="no-scrollbar flex-1 overflow-y-auto">
        {NAV[robot].map((g) => (
          <div key={g.group} className="mb-6">
            <h2 className={cx("mb-4 flex text-xs uppercase leading-5 text-gray-400", !wide && "xl:justify-center")}>
              {wide ? g.group : <MoreHorizontal className="h-5 w-5" />}
            </h2>
            <ul className="flex flex-col gap-1">
              {g.items.map(({ id, label, Icon }) => {
                const active = page === id;
                const b = badge(id);
                return (
                  <li key={id}>
                    <a
                      href={`#/${id}`}
                      onClick={onNavigate}
                      title={wide ? undefined : label}
                      className={cx(
                        "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-theme-sm font-medium transition",
                        active
                          ? "bg-brand-50 text-brand-500 dark:bg-brand-500/[0.12] dark:text-brand-400"
                          : "text-gray-700 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-300 dark:hover:bg-white/5 dark:hover:text-gray-300",
                        !wide && "xl:justify-center",
                      )}
                    >
                      <Icon
                        className={cx(
                          "h-6 w-6 shrink-0",
                          active ? "text-brand-500 dark:text-brand-400" : "text-gray-500 group-hover:text-gray-700 dark:text-gray-400 dark:group-hover:text-gray-300",
                        )}
                        strokeWidth={1.75}
                      />
                      {wide && <span className="flex-1">{label}</span>}
                      {wide && b && <span className={cx("rounded-full px-2 py-0.5 text-[11px] font-medium uppercase", b.cls)}>{b.text}</span>}
                      {!wide && b && <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-error-500" />}
                    </a>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      {wide && (
        <div className="mb-8 rounded-2xl bg-gray-50 px-4 py-5 dark:bg-white/[0.03]">
          <div className="flex items-center gap-3">
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-white text-brand-500 shadow-theme-xs dark:bg-gray-800 dark:text-brand-400">
              <R.Icon className="h-6 w-6" />
            </span>
            <div className="min-w-0">
              <p className="text-sm font-semibold text-gray-800 dark:text-white/90">{R.name}</p>
              <p className="flex items-center gap-1.5 text-theme-xs text-gray-500 dark:text-gray-400">
                <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", dotCls)} />
                <span className="truncate">{statusText}</span>
              </p>
            </div>
          </div>
          {robot === "x2" && state?.read_only && (
            <p className="mt-3 rounded-lg bg-warning-50 px-3 py-2 text-theme-xs font-medium text-warning-700 dark:bg-warning-500/15 dark:text-orange-400">
              Read-only mode: commands are blocked
            </p>
          )}
        </div>
      )}
    </aside>
  );
}
