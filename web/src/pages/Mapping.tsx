import { Check, LocateFixed, Play, Save, Trash2 } from "lucide-react";
import { useState } from "react";
import { MapCanvas } from "../components/MapCanvas";
import { Badge, Button, Card, CardHeader, Empty, IconButton, Input, Label, PageHeader } from "../components/ui";
import { useApp } from "../context";
import { cx, fmt, pct } from "../util";
import { Rows } from "./Dashboard";

type Step = "prepare" | "drive" | "save" | "use";
const STEPS: { id: Step; title: string; hint: string }[] = [
  { id: "prepare", title: "Prepare", hint: "Robot standing" },
  { id: "drive", title: "Drive", hint: "Build the map" },
  { id: "save", title: "Save", hint: "Keep it on this PC" },
  { id: "use", title: "Use", hint: "Find the robot" },
];

/** open the Localization page with this map chosen */
export function openOnLocalization(name: string) {
  try {
    sessionStorage.setItem("x2-onprem-map", name);
  } catch {
    /* storage blocked: the page opens with its own choice */
  }
  window.location.hash = "#/localization";
}

export function Mapping() {
  const { state, act, confirm } = useApp();
  const [name, setName] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  if (!state) return <PageHeader title="Mapping" />;
  const m = state.mapping;
  const mapping = state.mode === "mapping";
  const step: Step = mapping ? (m && m.sweeps > 20 ? "save" : "drive") : saved ? "use" : "prepare";
  const idx = STEPS.findIndex((s) => s.id === step);
  const live = state.bridge.lidar_hz > 0 && state.bridge.odom_hz > 0;

  const start = () =>
    act<{ name: string }>("/api/mapping/start", { name }, (r) => ({ title: `Mapping "${r.name}"`, reason: "Drive the robot slowly with its remote." }), "Couldn't start mapping").then((r) => {
      if (r) setSaved(null);
    });
  const stop = () =>
    act<{ saved: boolean; name: string; reason?: string }>("/api/mapping/stop", { save: true },
      (r) => (r.saved ? { title: `Saved the map "${r.name}"`, reason: "It is kept on this PC with its recording." } : { title: "Nothing saved", reason: r.reason }),
      "Couldn't save the map").then((r) => {
      if (r?.saved) {
        setSaved(r.name);
        setName("");
      }
    });
  const discard = async () => {
    if (await confirm({ title: "Discard this mapping run?", lines: ["The map built so far and its recording are deleted."], ok: "Discard", danger: true }))
      act("/api/mapping/stop", { save: false }, "Mapping run discarded", "Couldn't discard the mapping run");
  };

  return (
    <>
      <PageHeader title="Mapping" />

      <Card className="mb-6 p-5 sm:p-6">
        <ol className="flex items-center overflow-x-auto no-scrollbar">
          {STEPS.map((s, i) => {
            const done = i < idx;
            const active = i === idx;
            return (
              <li key={s.id} className={cx("flex items-center", i < STEPS.length - 1 && "flex-1")}>
                <span className="flex shrink-0 items-center gap-3 text-left">
                  <span
                    className={cx(
                      "flex h-10 w-10 items-center justify-center rounded-full text-sm font-semibold transition",
                      done && "bg-success-500 text-white",
                      active && "bg-brand-500 text-white ring-4 ring-brand-500/15",
                      !done && !active && "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400",
                    )}
                  >
                    {done ? <Check className="h-5 w-5" /> : i + 1}
                  </span>
                  <span className="hidden md:block">
                    <span className={cx("block text-theme-sm font-semibold", active ? "text-gray-800 dark:text-white/90" : "text-gray-500 dark:text-gray-400")}>{s.title}</span>
                    <span className="block text-theme-xs text-gray-400">{s.hint}</span>
                  </span>
                </span>
                {i < STEPS.length - 1 && <span className={cx("mx-3 h-0.5 min-w-6 flex-1 rounded", i < idx ? "bg-success-500" : "bg-gray-200 dark:bg-gray-800")} />}
              </li>
            );
          })}
        </ol>
      </Card>

      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <Card className="col-span-12 p-5 sm:p-6 xl:col-span-4">
          {!mapping ? (
            <>
              <CardHeader title={saved ? "4 · Use" : "1 · Prepare"} subtitle={saved ? `"${saved}" is saved on this PC` : "Before the robot starts building a map"} />
              {saved ? (
                <div className="space-y-4">
                  {(() => {
                    const job = state.jobs.find((j) => j.map === saved && j.kind === "clean");
                    if (!job || job.state === "done") return <Badge tone="success" dot>Cleaned: people voted off, 3D map saved</Badge>;
                    if (job.state === "failed") return <Badge tone="error">Cleaning failed: {job.error}</Badge>;
                    return <Badge tone="warning" dot>Cleaning the map ({job.step === "3D" ? "building the 3D map" : "voting over the run"})…</Badge>;
                  })()}
                  <p className="text-sm text-gray-500 dark:text-gray-400">Open it on the Localization page to see where the robot is on it - placed by hand or found automatically.</p>
                  <Button onClick={() => openOnLocalization(saved)}>
                    <LocateFixed className="h-4 w-4" /> Find the robot on "{saved}"
                  </Button>
                  <Button variant="outline" onClick={() => setSaved(null)}>
                    Make another map
                  </Button>
                </div>
              ) : (
                <>
                  <ul className="space-y-2 text-sm text-gray-600 dark:text-gray-400">
                    <li>• Robot standing (<b className="text-gray-800 dark:text-white/90">STAND_DEFAULT</b>), operator with its remote and the emergency stop ready.</li>
                    <li>• Start where the robot usually stands, for example the reception desk.</li>
                    <li>• Drive at walking pace and turn gently: the chest LiDAR looks <b className="text-gray-800 dark:text-white/90">forward</b>, so face every wall once.</li>
                    <li>• Go round the area and come back past where you started.</li>
                  </ul>
                  <div className="mt-5">
                    <Label htmlFor="map-name">Map name</Label>
                    <Input id="map-name" placeholder="e.g. Lobby" maxLength={40} value={name} onChange={(e) => setName(e.target.value)} />
                  </div>
                  <div className="mt-5 flex items-center justify-between gap-3">
                    <Badge tone={live ? "success" : "warning"} dot>{live ? "LiDAR and odometry live" : "Waiting for the robot"}</Badge>
                    <Button onClick={start} disabled={state.mode !== "idle"}>
                      <Play className="h-4 w-4" /> Start mapping
                    </Button>
                  </div>
                  {state.mode === "localizing" && <p className="mt-3 text-theme-xs text-warning-700 dark:text-orange-400">Stop localization first (Localization page).</p>}
                </>
              )}
            </>
          ) : (
            <>
              <CardHeader title={step === "save" ? "3 · Save" : "2 · Drive"} subtitle={`Mapping "${m?.name}"`} right={<Badge tone="error" dot>Recording</Badge>} />
              {m && (
                <Rows
                  rows={[
                    ["Sweeps", `${m.sweeps} (${m.added} added to the map)`],
                    ["Fitted to the map", m.matched_share === null ? "—" : pct(m.matched_share)],
                    ["Last fit", pct(m.score)],
                    ["Refused by the filter", `${m.refused} (fits the odometry says cannot be right)`],
                    ["People / moving now", m.changed === null ? "—" : pct(m.changed)],
                    ["Walked", `${fmt(m.path_m)} m`],
                    ["Recorded", `${m.recorded} sweeps`],
                  ]}
                />
              )}
              {m && m.matched_share !== null && m.matched_share < 0.8 && m.sweeps > 30 && (
                <p className="mt-3 text-theme-xs text-warning-700 dark:text-orange-400">Many sweeps do not fit the map: drive slower and turn more gently.</p>
              )}
              <div className="mt-6 flex flex-wrap justify-end gap-3">
                <Button variant="outline" onClick={discard}>
                  <Trash2 className="h-4 w-4" /> Discard
                </Button>
                <Button onClick={stop}>
                  <Save className="h-4 w-4" /> Stop and save
                </Button>
              </div>
            </>
          )}
        </Card>

        <Card className="col-span-12 p-5 sm:p-6 xl:col-span-8">
          <CardHeader title={mapping ? "Live map" : "Live LiDAR"} subtitle={mapping ? "The map grows as the robot drives" : "The newest sweep around the robot"} />
          <MapCanvas height="52vh" />
        </Card>

        <Card className="col-span-12 p-5 sm:p-6">
          <CardHeader title="Map library" subtitle={`${state.maps.length} map${state.maps.length === 1 ? "" : "s"} saved on this PC`} />
          {state.maps.length === 0 ? (
            <Empty icon={<Save className="h-6 w-6" />} title="No maps yet">Maps you save here are kept on this PC, with the recording they were made from.</Empty>
          ) : (
            <div className="overflow-x-auto custom-scrollbar">
              <table className="min-w-full">
                <thead className="border-y border-gray-100 dark:border-gray-800">
                  <tr>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Map</th>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Size</th>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Made</th>
                    <th className="py-3 text-right text-theme-xs font-medium text-gray-500 dark:text-gray-400">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
                  {state.maps.map((mp) => {
                    const inUse = state.localizing?.map === mp.name;
                    return (
                      <tr key={mp.name} className={cx(inUse && "bg-brand-25 dark:bg-brand-500/[0.06]")}>
                        <td className="py-3 pr-3">
                          <p className="text-theme-sm font-medium text-gray-800 dark:text-white/90">{mp.name}</p>
                          <p className="text-theme-xs text-gray-500 dark:text-gray-400">{mp.saved ?? ""}</p>
                        </td>
                        <td className="py-3 pr-3 text-theme-sm text-gray-600 dark:text-gray-400">{mp.size_m ? `${mp.size_m[0]} × ${mp.size_m[1]} m` : "—"}</td>
                        <td className="py-3 pr-3">
                          <div className="flex flex-wrap gap-1.5">
                            {inUse ? <Badge tone="primary">In use</Badge> : <Badge>{mp.built === "live" ? "Mapped live" : mp.built ? "Rebuilt" : "Saved"}</Badge>}
                            {mp.cleaned && <Badge tone="success">Cleaned{mp.points3d ? ` · 3D` : ""}</Badge>}
                          </div>
                        </td>
                        <td className="py-3">
                          <div className="flex justify-end gap-2">
                            <IconButton title={state.mode === "mapping" ? "Stop mapping first" : "Find the robot on this map"} disabled={state.mode === "mapping"} onClick={() => openOnLocalization(mp.name)}>
                              <LocateFixed className="h-4 w-4" />
                            </IconButton>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
