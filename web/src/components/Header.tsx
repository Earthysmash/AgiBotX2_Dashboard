import { Menu, Moon, Sun } from "lucide-react";
import type { ReactNode } from "react";
import { useApp } from "../context";
import { cx, fmt } from "../util";
import { Badge, StatusDot, type Tone } from "./ui";

function Pill({ tone, label, value, pulse }: { tone: Tone; label: string; value: ReactNode; pulse?: boolean }) {
  return (
    <span className="flex items-center gap-2 rounded-lg border border-gray-200 bg-white px-3 py-2 text-theme-sm dark:border-gray-800 dark:bg-gray-900">
      <StatusDot tone={tone} pulse={pulse} />
      <span className="text-gray-500 dark:text-gray-400">{label}</span>
      <span className="max-w-[180px] truncate font-medium text-gray-800 dark:text-white/90">{value}</span>
    </span>
  );
}

const MODE: Record<string, string> = { idle: "Idle", mapping: "Mapping", localizing: "Localizing" };

export function Header({ onToggle }: { onToggle: () => void }) {
  const { state, offline, dark, toggleDark } = useApp();
  const b = state?.bridge;
  const loc = state?.localizing;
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
          {state && b && (
            <div className={cx("hidden min-w-0 items-center gap-2 lg:flex", offline && "opacity-50 grayscale")}>
              <Pill
                tone={b.status === "connected" ? "success" : b.status === "connecting" || b.status === "starting" ? "light" : "error"}
                label="Bridge"
                value={b.status === "connected" ? "Online" : b.status === "connecting" || b.status === "starting" ? "Connecting…" : "Offline"}
              />
              <Pill tone={b.lidar_hz > 0 ? "success" : "light"} label="LiDAR" value={b.lidar_hz > 0 ? `${fmt(b.lidar_hz)} /s` : "—"} />
              <Pill tone={b.odom_hz > 0 ? "success" : "light"} label="Odometry" value={b.odom_hz > 0 ? `${fmt(b.odom_hz, 0)} /s` : "—"} />
              <Pill
                tone={state.mode === "mapping" ? "error" : loc ? (loc.status === "tracking" ? "success" : loc.status === "lost" ? "error" : "warning") : "light"}
                label={state.mode === "localizing" ? (loc?.map ?? "Map") : "Mode"}
                value={state.mode === "localizing" && loc ? loc.status : MODE[state.mode]}
                pulse={state.mode === "mapping"}
              />
            </div>
          )}
        </div>
        <div className="flex items-center gap-2 lg:gap-3">
          <Badge tone="primary" className="hidden sm:inline-flex">Read-only</Badge>
          <button
            type="button"
            onClick={toggleDark}
            aria-label="Toggle dark mode"
            className="flex h-10 w-10 items-center justify-center rounded-full border border-gray-200 text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 lg:h-11 lg:w-11 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5 dark:hover:text-white"
          >
            {dark ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
          </button>
        </div>
      </div>
    </header>
  );
}
