import { Bot, Database, LayoutGrid, LocateFixed, Map as MapIcon, MoreHorizontal } from "lucide-react";
import { useApp } from "../context";
import { cx } from "../util";

export type PageId = "dashboard" | "mapping" | "localization" | "recordings";

const NAV: { group: string; items: { id: PageId; label: string; Icon: typeof Bot }[] }[] = [
  {
    group: "Menu",
    items: [
      { id: "dashboard", label: "Dashboard", Icon: LayoutGrid },
      { id: "mapping", label: "Mapping", Icon: MapIcon },
      { id: "localization", label: "Localization", Icon: LocateFixed },
      { id: "recordings", label: "Recordings", Icon: Database },
    ],
  },
];
export const PAGES: PageId[] = NAV.flatMap((g) => g.items.map((i) => i.id));

const TONE = {
  red: "bg-error-50 text-error-600 dark:bg-error-500/15 dark:text-error-500",
  green: "bg-success-50 text-success-600 dark:bg-success-500/15 dark:text-success-500",
  blue: "bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400",
  amber: "bg-warning-50 text-warning-700 dark:bg-warning-500/15 dark:text-orange-400",
};

export function Sidebar({ page, open, mobileOpen, onHover, onNavigate }: {
  page: PageId; open: boolean; mobileOpen: boolean; onHover: (v: boolean) => void; onNavigate: () => void;
}) {
  const { state, offline } = useApp();
  const wide = open || mobileOpen;

  const badge = (id: PageId) => {
    if (!state) return null;
    if (id === "mapping" && state.mode === "mapping") return { text: "Live", cls: TONE.red };
    if (id === "localization" && state.localizing) {
      const st = state.localizing.status;
      return { text: st === "not placed" ? "Place" : st, cls: st === "tracking" ? TONE.green : st === "lost" ? TONE.red : TONE.amber };
    }
    if (id === "recordings" && state.jobs.some((j) => j.state === "running")) return { text: "Building", cls: TONE.blue };
    if (id === "dashboard" && state.bridge.lidar_hz > 0) return { text: "Live", cls: TONE.green };
    return null;
  };

  const b = state?.bridge;
  const live = !!b && b.status === "connected" && b.lidar_hz > 0 && b.odom_hz > 0;
  const dotCls = offline || !b ? "bg-gray-400" : live ? "bg-success-500" : b.status === "connected" ? "bg-warning-500" : "bg-error-500";
  const statusText = offline ? "X2 On-Prem not answering" : !b ? "Connecting…" : live ? "Sensors live" : b.status === "connected" ? "Waiting for data" : "Robot not reached";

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
      <a href="#/dashboard" onClick={onNavigate} className={cx("flex items-center gap-3 pb-8 pt-8", !wide && "xl:justify-center")}>
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-white shadow-theme-xs">
          <Bot className="h-6 w-6" />
        </span>
        {wide && (
          <span className="leading-tight">
            <span className="block text-xl font-semibold text-gray-900 dark:text-white">X2 On-Prem</span>
            <span className="block text-theme-xs text-gray-500 dark:text-gray-400">X2 Ultra · mapping on this PC</span>
          </span>
        )}
      </a>

      <nav className="no-scrollbar flex-1 overflow-y-auto">
        {NAV.map((g) => (
          <div key={g.group} className="mb-6">
            <h2 className={cx("mb-4 flex text-xs uppercase leading-5 text-gray-400", !wide && "xl:justify-center")}>
              {wide ? g.group : <MoreHorizontal className="h-5 w-5" />}
            </h2>
            <ul className="flex flex-col gap-1">
              {g.items.map(({ id, label, Icon }) => {
                const active = page === id;
                const bd = badge(id);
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
                      {wide && bd && <span className={cx("rounded-full px-2 py-0.5 text-[11px] font-medium uppercase", bd.cls)}>{bd.text}</span>}
                      {!wide && bd && <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-error-500" />}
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
              <Bot className="h-6 w-6" />
            </span>
            <div className="min-w-0">
              <p className="text-sm font-semibold text-gray-800 dark:text-white/90">X2 Ultra</p>
              <p className="flex items-center gap-1.5 text-theme-xs text-gray-500 dark:text-gray-400">
                <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", dotCls)} />
                <span className="truncate">{statusText}</span>
              </p>
            </div>
          </div>
          <p className="mt-3 rounded-lg bg-brand-50 px-3 py-2 text-theme-xs font-medium text-brand-600 dark:bg-brand-500/15 dark:text-brand-400">
            Read-only: listens to the robot, never sends it anything
          </p>
        </div>
      )}
    </aside>
  );
}
