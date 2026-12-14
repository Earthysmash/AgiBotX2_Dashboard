import { Activity, Bot, Camera, Crosshair, Footprints, Server, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Badge, Button, Card, CardHeader, Empty, PageHeader, type Tone } from "../../components/ui";
import { useD1 } from "../../d1";
import { D1Camera } from "./D1Camera";

function Metric({ icon, label, value, badge, tone }: { icon: ReactNode; label: string; value: ReactNode; badge: ReactNode; tone: Tone }) {
  return (
    <Card className="p-5 md:p-6">
      <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-white/90">{icon}</div>
      <div className="mt-5 flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
        <div className="min-w-0 max-w-full">
          <span className="text-sm text-gray-500 dark:text-gray-400">{label}</span>
          <h4 className="mt-2 truncate text-2xl leading-[38px] font-bold text-gray-800 dark:text-white/90">{value}</h4>
        </div>
        <Badge tone={tone}>{badge}</Badge>
      </div>
    </Card>
  );
}

export function bridgeTone(state?: string, online?: boolean): Tone {
  if (!online) return "light";
  if (state === "ACTIVE") return "success";
  if (state === "FAULT") return "error";
  if (state === "WAITING" || state === "STANDING") return "warning";
  return "primary";
}

export function D1Dashboard() {
  const { service, health, target, events, up, url } = useD1();
  const m = target?.motion;
  const stale = health?.stale ?? true;

  if (!up) {
    return (
      <>
        <PageHeader title="D1 Dashboard" />
        <Card className="p-6">
          <Empty icon={<Server className="h-6 w-6" />} title="The D1 server is not running">
            It runs your D1 software (camera, detection, robot bridge). Start it in Setup, then open the SSH tunnel and the bridge on the D1.
          </Empty>
          <div className="flex justify-center pb-4">
            <a href="#/d1-setup" className="inline-flex items-center gap-2 rounded-lg bg-brand-500 px-5 py-3 text-sm font-medium text-white shadow-theme-xs hover:bg-brand-600">
              Go to Setup
            </a>
          </div>
        </Card>
      </>
    );
  }

  return (
    <>
      <PageHeader title="D1 Dashboard" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 grid grid-cols-1 gap-4 sm:grid-cols-2 md:gap-6 xl:grid-cols-4">
          <Metric
            icon={<Camera className="h-6 w-6" />}
            label="Camera"
            value={stale ? "No fresh frame" : "Live"}
            tone={stale ? "warning" : "success"}
            badge={health?.frame_age_seconds != null ? `frame ${health.frame_age_seconds}s ago` : stale ? "no frame yet" : "—"}
          />
          <Metric
            icon={<Activity className="h-6 w-6" />}
            label="Detector"
            value={health?.detector === "preview" || health?.detection_enabled === false ? "Camera only" : health?.detector ?? "—"}
            tone={health?.detector === "running" ? "success" : health?.detector?.startsWith("error") ? "error" : "light"}
            badge={service?.mode ? service.mode : service?.external ? "external" : "—"}
          />
          <Metric
            icon={<Bot className="h-6 w-6" />}
            label="Robot bridge"
            value={m?.online ? m.state : "Offline"}
            tone={bridgeTone(m?.state, m?.online)}
            badge={m?.online ? `${m.selected_mode || m.mode} · ${m.requested ? "armed" : "disarmed"}` : "run robot_follow.py"}
          />
          <Metric
            icon={<Crosshair className="h-6 w-6" />}
            label="Target"
            value={target?.suggestion ?? "—"}
            tone={target && !target.stale && target.target ? "primary" : "light"}
            badge={`${target?.people?.length ?? 0} people`}
          />
        </div>

        <div className="col-span-12 xl:col-span-8">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Live camera"
              subtitle={`${health?.camera ?? "connecting"} · ${health?.detector ?? "—"} · boxes update with each detection round`}
              right={<Badge tone={stale ? "warning" : "success"} dot>{stale ? "STALE" : "LIVE"}</Badge>}
            />
            <D1Camera url={url} stale={stale} />
            <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
              {target?.target ? `Auto-selected person · ${Math.round(target.target.confidence * 100)}% · nearest the image centre` : target?.status ?? ""}
            </p>
          </Card>
        </div>

        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-4">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Motion" subtitle="From the robot bridge (SDK reports)" right={<Badge tone={bridgeTone(m?.state, m?.online)} dot>{m?.online ? m.state : "OFFLINE"}</Badge>} />
            <dl className="divide-y divide-gray-100 text-theme-sm dark:divide-gray-800">
              {(
                [
                  ["Mode", m?.online ? `${m.selected_mode || m.mode}${m.selectable ? " (selectable)" : ""}` : "—"],
                  ["Permission", m?.requested ? "ENABLED" : "disabled"],
                  ["Robot control mode", m?.robot_mode ?? "—"],
                  ["Last vx / vy / yaw", m?.command?.join(" / ") ?? "—"],
                  ["Special action", m?.special_action ?? "—"],
                ] as [string, ReactNode][]
              ).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4 py-2.5">
                  <dt className="text-gray-500 dark:text-gray-400">{k}</dt>
                  <dd className="font-medium text-gray-800 dark:text-white/90">{v}</dd>
                </div>
              ))}
            </dl>
            {m?.error && <p className="mt-2 text-theme-xs text-error-600 dark:text-error-500">{m.error}</p>}
            <a href="#/d1-control" className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-brand-500 px-4 py-2.5 text-sm font-medium text-white hover:bg-brand-600">
              <Footprints className="h-4 w-4" /> Open D1 Control
            </a>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Events" subtitle="This session" right={<a href="#/d1-events" className="text-theme-sm font-medium text-brand-500">Review</a>} />
            <div className="grid grid-cols-2 gap-3">
              {(
                [
                  ["Red (weapon-like)", events?.tiers?.red ?? 0, "text-error-500"],
                  ["Orange", events?.tiers?.orange ?? 0, "text-warning-500"],
                  ["Visitor alerts", events?.tiers?.blue ?? 0, "text-blue-light-500"],
                  ["Awaiting review", events?.pending ?? 0, "text-gray-800 dark:text-white/90"],
                ] as [string, number, string][]
              ).map(([k, v, c]) => (
                <div key={k} className="rounded-xl bg-gray-50 p-3 dark:bg-white/[0.03]">
                  <p className="text-theme-xs text-gray-500 dark:text-gray-400">{k}</p>
                  <p className={`mt-1 text-2xl font-bold ${c}`}>{v}</p>
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Objects" subtitle="In view now · tracks this session" right={<ShieldAlert className="h-5 w-5 text-gray-400" />} />
            <p className="text-theme-sm text-gray-700 dark:text-gray-300">
              Now: {stale ? "waiting for a new frame" : Object.entries(health?.current_by_class ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ") || "nothing"}
            </p>
            <p className="mt-2 text-theme-sm text-gray-500 dark:text-gray-400">
              Tracks: {Object.entries(health?.total_by_class ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}
            </p>
            {health?.capabilities && <pre className="mt-3 whitespace-pre-wrap rounded-lg bg-gray-50 p-3 font-outfit text-theme-xs text-gray-600 dark:bg-white/[0.03] dark:text-gray-400">{health.capabilities}</pre>}
          </Card>
        </div>
      </div>
      {!m?.online && (
        <div className="mt-6 flex justify-end">
          <a href="#/d1-setup">
            <Button variant="outline" size="sm">How to connect the robot bridge</Button>
          </a>
        </div>
      )}
    </>
  );
}
