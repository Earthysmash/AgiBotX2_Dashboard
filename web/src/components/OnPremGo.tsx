import { Flag, MapPin, Navigation, Radar, Square } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getJSON, send, type State } from "../api";
import { errorToast, useApp } from "../context";
import { Badge, Button, Card, CardHeader, type Tone } from "./ui";

/** GET /api/onprem/nav (x2console/onprem.py, from X2 On-Prem) */
type Job = {
  state: string; target: string; map: string; length: number; remaining: number; elapsed: number;
  ended: number | null; note: string; reason: string;
};
type Nav = {
  running: boolean; map: string | null; status: string | null; waypoints: { name: string }[]; job: Job | null; teleop: string | null;
};
const RUNNING = ["planning", "turning", "walking", "aligning", "blocked", "waiting"];
const LABEL: Record<string, [string, Tone]> = {
  planning: ["Planning", "primary"], turning: ["Turning", "primary"], walking: ["Walking", "primary"],
  aligning: ["Turning to its heading", "primary"], blocked: ["Stopped: something in the way", "warning"],
  waiting: ["Waiting", "warning"], done: ["Arrived", "success"], failed: ["Failed", "error"], stopped: ["Stopped", "light"],
};

/** AgiBot's map service isn't usable (licence refused, or not answering): Go uses X2 On-Prem instead - our own maps,
 *  way-finding and walking, which need no map service. */
export const mapServiceOff = (s: State | null) => !!s && s.api.ok === false;

export function OnPremGo() {
  const { confirm, notify } = useApp();
  const [nav, setNav] = useState<Nav | null>(null);
  const load = useCallback(() => {
    getJSON<Nav>("/api/onprem/nav").then(setNav).catch(() => {});
  }, []);
  const running = !!nav?.job && RUNNING.includes(nav.job.state) && nav.job.ended === null;
  useEffect(() => {
    load();
    const id = setInterval(load, running ? 700 : 2000);
    return () => clearInterval(id);
  }, [load, running]);

  const go = async (name: string) => {
    const ok = await confirm({
      title: `Walk to "${name}"?`,
      lines: [
        "The robot WALKS by itself (X2 On-Prem: our own map and way-finding - AgiBot's map service isn't used).",
        "LAN cable out, the way clear, someone holding the remote - it takes over at once.",
        "Forward only, at most 0.3 m/s; it stops for anything about 0.65 m ahead, but sees nothing behind or beside it, nor below 25 cm.",
        "Teleop is switched on for the trip (the console's own input source on the robot).",
      ],
      ok: "Walk",
      danger: true,
    });
    if (!ok) return;
    try {
      const r = await send("POST", "/api/onprem/nav/go", { name }, true);
      notify("success", r.message);
    } catch (e) {
      notify("error", errorToast(e, `Couldn't walk to ${name}`));
    }
    load();
  };
  const stop = async () => {
    try {
      await send("POST", "/api/onprem/nav/stop");
    } catch (e) {
      notify("error", errorToast(e, "Couldn't stop"));
    }
    load();
  };

  const job = nav?.job;
  const sure = nav?.status === "tracking";
  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title="Go with On-Prem"
        subtitle="AgiBot's map service isn't usable: our own map and way-finding instead"
        right={job ? <Badge tone={(LABEL[job.state] ?? ["", "light"])[1]} dot>{(LABEL[job.state] ?? [job.state])[0]}</Badge> : undefined}
      />
      {!nav ? (
        <p className="text-theme-sm text-gray-500 dark:text-gray-400">…</p>
      ) : !nav.running || !nav.map ? (
        <div className="flex flex-wrap items-center gap-3">
          <p className="flex-1 text-theme-sm text-gray-600 dark:text-gray-400">
            {!nav.running ? "X2 On-Prem isn't running." : "No map open in On-Prem."} Open a map there (Localization) and let it find the robot.
          </p>
          <a href="#/onprem" className="inline-flex items-center gap-1.5 rounded-lg bg-brand-500 px-3 py-2 text-theme-sm font-medium text-white hover:bg-brand-600">
            <Radar className="h-4 w-4" /> On-Prem
          </a>
        </div>
      ) : (
        <>
          <p className="mb-3 text-theme-xs text-gray-500 dark:text-gray-400">
            Map "{nav.map}" · robot {sure ? "found on it" : nav.status} · Teleop {nav.teleop ?? "—"}
          </p>
          {job && (
            <div className="mb-3 rounded-xl bg-gray-50 p-3 text-theme-sm dark:bg-white/[0.03]">
              <p className="font-medium text-gray-800 dark:text-white/90">
                <Flag className="mr-1.5 inline h-4 w-4" />
                {job.target} · {running ? `${job.remaining.toFixed(1)} m to go` : `${job.length.toFixed(1)} m`} · {Math.round(job.elapsed)} s
              </p>
              {(job.note || job.reason) && <p className="mt-1 text-theme-xs text-gray-500 dark:text-gray-400">{job.note || job.reason}</p>}
            </div>
          )}
          {running && (
            <Button variant="danger" className="mb-3 w-full" onClick={stop}>
              <Square className="h-4 w-4" /> STOP
            </Button>
          )}
          {nav.waypoints.length === 0 ? (
            <p className="text-theme-sm text-gray-500 dark:text-gray-400">No waypoints on "{nav.map}" yet - save them in On-Prem (Localization, "Save here").</p>
          ) : (
            <ul className="divide-y divide-gray-100 dark:divide-gray-800">
              {nav.waypoints.map((w) => (
                <li key={w.name} className="flex items-center gap-2 py-2.5">
                  <MapPin className="h-4 w-4 shrink-0 text-[#EE46BC]" />
                  <span className="min-w-0 flex-1 truncate text-theme-sm text-gray-800 dark:text-white/90">{w.name}</span>
                  <Button size="sm" onClick={() => go(w.name)} disabled={running || !sure}>
                    <Navigation className="h-3.5 w-3.5" /> Go
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {!sure && <p className="mt-3 text-theme-xs text-warning-700 dark:text-orange-400">Go needs the robot found on the map (On-Prem, Localization).</p>}
        </>
      )}
    </Card>
  );
}
