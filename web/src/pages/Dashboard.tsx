import { Footprints, Map as MapIcon, Radar, Wifi } from "lucide-react";
import type { ReactNode } from "react";
import { MapCanvas } from "../components/MapCanvas";
import { Alert, Badge, Card, CardHeader, Checklist, PageHeader, type Tone } from "../components/ui";
import { useApp } from "../context";
import { cx, fmt } from "../util";

export function Metric({ icon, label, value, badge, tone }: { icon: ReactNode; label: string; value: ReactNode; badge: ReactNode; tone: Tone }) {
  return (
    <Card className="p-5 md:p-6">
      <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-white/90">{icon}</div>
      <div className="mt-5 flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
        <div className="min-w-0 max-w-full">
          <span className="text-sm text-gray-500 dark:text-gray-400">{label}</span>
          <h4
            title={typeof value === "string" ? value : undefined}
            className={cx(
              "mt-2 truncate font-bold text-gray-800 dark:text-white/90",
              typeof value === "string" && value.length > 7 ? "text-2xl leading-[38px]" : "text-title-sm",
            )}
          >
            {value}
          </h4>
        </div>
        <Badge tone={tone}>{badge}</Badge>
      </div>
    </Card>
  );
}

export function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="divide-y divide-gray-100 dark:divide-gray-800">
      {rows.map(([k, v]) => (
        <div key={k} className="flex items-start justify-between gap-4 py-2.5">
          <dt className="text-theme-sm text-gray-500 dark:text-gray-400">{k}</dt>
          <dd className="min-w-0 text-right text-theme-sm font-medium break-words text-gray-800 dark:text-white/90">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const MODE: Record<string, string> = { idle: "Idle", mapping: "Mapping", localizing: "Localizing" };

export function Dashboard() {
  const { state } = useApp();
  if (!state) return <PageHeader title="Dashboard" />;
  const b = state.bridge;
  const live = b.status === "connected" && b.lidar_hz > 0 && b.odom_hz > 0;
  const linkTone: Tone = live ? "success" : b.status === "connected" ? "warning" : "error";
  const loc = state.localizing;
  const full = !b.lidar_topic.endsWith("down_sampling");
  return (
    <>
      <PageHeader title="Dashboard" />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:gap-6 xl:grid-cols-4">
        <Metric icon={<Wifi className="h-6 w-6" />} label="Robot link" value={live ? "Live" : b.status === "connected" ? "Waiting" : "Offline"}
          badge={b.status === "connected" ? `${b.topics} topics` : "Not reached"} tone={linkTone} />
        <Metric icon={<Radar className="h-6 w-6" />} label="LiDAR" value={b.lidar_hz > 0 ? `${fmt(b.lidar_hz)}/s` : "—"}
          badge={full ? "Full rate" : "Down-sampled"} tone={b.lidar_hz > 0 ? "success" : "light"} />
        <Metric icon={<Footprints className="h-6 w-6" />} label="Leg odometry" value={b.odom_hz > 0 ? `${fmt(b.odom_hz, 0)}/s` : "—"}
          badge={state.counters.no_odometry_recent ? `${state.counters.no_odometry_recent} sweeps unpaired` : b.odom_hz > 0 ? "In step" : "—"}
          tone={state.counters.no_odometry_recent ? "warning" : b.odom_hz > 0 ? "success" : "light"} />
        <Metric icon={<MapIcon className="h-6 w-6" />} label={state.mode === "localizing" && loc ? `Map ${loc.map}` : "Mode"}
          value={state.mode === "localizing" && loc ? loc.status[0].toUpperCase() + loc.status.slice(1) : MODE[state.mode]}
          badge={state.mode === "mapping" ? state.name : `${state.maps.length} map${state.maps.length === 1 ? "" : "s"} saved`}
          tone={state.mode === "mapping" ? "error" : loc ? (loc.status === "tracking" ? "success" : "warning") : "light"} />
      </div>

      <div className="mt-6 grid grid-cols-12 gap-4 md:gap-6">
        <Card className="col-span-12 p-5 sm:p-6 xl:col-span-8">
          <CardHeader
            title="Live view"
            subtitle={state.mode === "idle" ? "The newest LiDAR sweep around the robot (nothing running)" : state.mode === "mapping" ? `Building "${state.name}"` : `Following the robot on "${loc?.map}"`}
            right={<Badge tone={state.sweep_age !== null && state.sweep_age < 3 ? "success" : "light"} dot>{state.sweep_age !== null && state.sweep_age < 3 ? "Sweeps arriving" : "No sweeps"}</Badge>}
          />
          <MapCanvas height="56vh" />
        </Card>
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-4">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Sensor checks" subtitle="What mapping needs from the robot" />
            <Checklist
              items={[
                { ok: b.lidar_hz > 0, text: b.lidar_hz > 0 ? `LiDAR sweeps arriving (${fmt(b.lidar_hz)} a second)` : "No LiDAR sweeps yet" },
                { ok: b.odom_hz > 0, text: b.odom_hz > 0 ? `Leg odometry arriving (${fmt(b.odom_hz, 0)} a second)` : "No leg odometry yet" },
                { ok: state.frames === "read from the robot", text: state.frames === "read from the robot" ? "LiDAR mounting read from the robot" : "LiDAR mounting: built-in values (the robot's not read yet)" },
                { ok: state.sensor_h !== null, text: state.sensor_h !== null ? `Floor found: LiDAR ${fmt(state.sensor_h, 2)} m above it` : "Floor not seen yet" },
              ]}
            />
            {(state.clock_note || state.counters.no_odometry_recent > 0 || state.counters.last_error || Object.keys(b.errors).length > 0) && (
              <div className="mt-4 space-y-2 text-theme-xs text-warning-700 dark:text-orange-400">
                {state.clock_note && <p>{state.clock_note}</p>}
                {state.counters.no_odometry_recent > 0 && <p>{state.counters.no_odometry_recent} sweeps in the last 10 s had no leg odometry for their time.</p>}
                {state.counters.last_error && <p>Last problem: {state.counters.last_error}</p>}
                {Object.entries(b.errors).map(([t, e]) => (
                  <p key={t} className="break-all">{t}: {e}</p>
                ))}
              </div>
            )}
          </Card>
          <Card className="p-5 sm:p-6">
            <CardHeader title="Robot link" subtitle={b.url} />
            <Rows
              rows={[
                ["Bridge", b.status === "connected" ? "Connected" : `${b.status}${b.detail && b.status !== "connected" ? ` - ${b.detail}` : ""}`],
                ["LiDAR topic", <span className="font-mono text-theme-xs">{b.lidar_topic.split("/").slice(-1)[0]}</span>],
                ["Time per sweep", state.counters.ms ? `${fmt(state.counters.ms, 0)} ms` : "—"],
                ["Sweeps handled", String(state.counters.sweeps)],
                ["Skipped (busy)", String(state.counters.dropped)],
                ["Reconnects", b.connects > 1 ? `${b.connects - 1} (last: ${b.last_drop})` : "none"],
                ["Version", state.version],
              ]}
            />
          </Card>
          <Alert variant="info" title="Read-only by design">
            It subscribes to the LiDAR, the leg odometry and the LiDAR mounting - nothing is ever sent to the robot. Drive the robot with its own remote while mapping.
          </Alert>
        </div>
      </div>
    </>
  );
}
