import { Flag, MapPin, Navigation, Square, Trash2 } from "lucide-react";
import { useState } from "react";
import type { NavJob, State } from "../api";
import { useApp } from "../context";
import { fmt } from "../util";
import { Badge, Button, Card, CardHeader, type Tone } from "./ui";

const RUNNING: NavJob["state"][] = ["planning", "turning", "walking", "aligning", "blocked", "waiting"];
const LABEL: Record<NavJob["state"], { text: string; tone: Tone }> = {
  planning: { text: "Planning", tone: "primary" },
  turning: { text: "Turning", tone: "primary" },
  walking: { text: "Walking", tone: "primary" },
  aligning: { text: "Turning to its heading", tone: "primary" },
  blocked: { text: "Stopped: something in the way", tone: "warning" },
  waiting: { text: "Waiting", tone: "warning" },
  done: { text: "Arrived", tone: "success" },
  failed: { text: "Failed", tone: "error" },
  stopped: { text: "Stopped", tone: "light" },
};

/** Waypoints of the map in use and Go: our own way-finding (onprem/nav.py), driven through the console's Teleop. */
export function NavPanel({ state }: { state: State }) {
  const { act, confirm } = useApp();
  const [name, setName] = useState("");
  const loc = state.localizing;
  const job = state.nav;
  const running = !!job && RUNNING.includes(job.state);
  const sure = loc?.status === "tracking";

  const save = () => {
    if (!name.trim()) return;
    act("/api/nav/waypoints", { name }, { title: `Waypoint "${name.trim()}" saved`, reason: "The robot's place and heading now." }, "Couldn't save the waypoint").then((r) => r && setName(""));
  };
  const go = async (wp: string) => {
    const ok = await confirm({
      title: `Walk to "${wp}"?`,
      lines: [
        "The robot WALKS by itself along the blue way. LAN cable out, the way clear, someone holding the remote - it takes over at once.",
        "Forward only, at most 0.3 m/s. It stops for anything about 0.65 m ahead (people too), but sees nothing behind or beside it, nor anything lower than 25 cm.",
        "It drives through the console's Teleop: enable Teleop there first.",
      ],
      ok: "Walk",
      danger: true,
    });
    if (ok) act("/api/nav/go", { name: wp }, { title: `Walking to "${wp}"` , reason: "STOP here or the remote stops it." }, "Couldn't start the trip");
  };
  const remove = async (wp: string) => {
    if (await confirm({ title: `Delete waypoint "${wp}"?`, ok: "Delete", danger: true }))
      act("/api/nav/waypoints/remove", { name: wp }, `Waypoint "${wp}" deleted`, "Couldn't delete it");
  };
  const stop = () => act("/api/nav/stop", {}, "Stopped", "Couldn't stop");

  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title="Go to a waypoint"
        subtitle="Our own way-finding on this map - no AgiBot licence needed"
        right={job ? <Badge tone={LABEL[job.state].tone} dot>{LABEL[job.state].text}</Badge> : undefined}
      />
      {job && (
        <div className="mb-4 rounded-xl bg-gray-50 p-3 text-theme-sm dark:bg-white/[0.03]">
          <p className="font-medium text-gray-800 dark:text-white/90">
            <Flag className="mr-1.5 inline h-4 w-4" />
            {job.target} · {running ? `${fmt(job.remaining, 1)} m to go of ${fmt(job.length, 1)} m` : `${fmt(job.length, 1)} m way`} · {fmt(job.elapsed, 0)} s
          </p>
          {(job.note || job.reason) && <p className="mt-1 text-theme-xs text-gray-500 dark:text-gray-400">{job.note || job.reason}</p>}
        </div>
      )}
      {running && (
        <Button variant="danger" className="mb-4 w-full" onClick={stop}>
          <Square className="h-4 w-4" /> STOP
        </Button>
      )}
      {state.waypoints.length === 0 ? (
        <p className="mb-4 text-theme-sm text-gray-500 dark:text-gray-400">No waypoints on this map yet: drive the robot to a spot (remote or Teleop), then save it below.</p>
      ) : (
        <ul className="mb-4 divide-y divide-gray-100 dark:divide-gray-800">
          {state.waypoints.map((w) => (
            <li key={w.name} className="flex items-center gap-2 py-2.5">
              <MapPin className="h-4 w-4 shrink-0 text-[#EE46BC]" />
              <span className="min-w-0 flex-1 truncate text-theme-sm text-gray-800 dark:text-white/90">{w.name}</span>
              <Button size="sm" onClick={() => go(w.name)} disabled={running || !sure}>
                <Navigation className="h-3.5 w-3.5" /> Go
              </Button>
              <button type="button" title="Delete" onClick={() => remove(w.name)} disabled={running} className="flex h-8 w-8 items-center justify-center rounded-lg text-gray-400 hover:bg-gray-100 hover:text-error-500 disabled:opacity-40 dark:hover:bg-white/5">
                <Trash2 className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && save()}
          placeholder="Name, e.g. Reception desk"
          className="h-10 min-w-0 flex-1 rounded-lg border border-gray-300 bg-transparent px-3 text-sm text-gray-800 shadow-theme-xs focus:border-brand-300 focus:outline-hidden dark:border-gray-700 dark:text-white/90"
        />
        <Button variant="outline" onClick={save} disabled={!sure || !name.trim()} title={sure ? "Save the robot's place now" : "The robot must be tracking on the map"}>
          <MapPin className="h-4 w-4" /> Save here
        </Button>
      </div>
      {!sure && <p className="mt-3 text-theme-xs text-warning-700 dark:text-orange-400">Go and Save need the robot tracking on this map.</p>}
    </Card>
  );
}
