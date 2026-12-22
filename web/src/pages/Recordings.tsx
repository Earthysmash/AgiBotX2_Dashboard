import { Database, Hammer } from "lucide-react";
import { Alert, Badge, Card, CardHeader, Empty, IconButton, PageHeader } from "../components/ui";
import { useApp } from "../context";

export function Recordings() {
  const { state, act, ask } = useApp();
  if (!state) return <PageHeader title="Recordings" />;

  const rebuild = async (session: string) => {
    const map = await ask({
      title: `Build a map from "${session}"`,
      lines: ["The recording is mapped again on this PC - the robot is not needed.", "The new map is saved next to the others."],
      label: "New map name",
      value: `${session} rebuilt`.slice(0, 40),
      ok: "Build",
    });
    if (map) act("/api/sessions/rebuild", { session, map }, { title: `Building "${map}"`, reason: "Its progress shows below." }, "Couldn't start the rebuild");
  };

  return (
    <>
      <PageHeader title="Recordings" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <Card className="col-span-12 p-5 sm:p-6 xl:col-span-8">
          <CardHeader title="Mapping runs" subtitle="Every mapping run keeps what the LiDAR saw, so its map can be built again later" />
          {state.sessions.length === 0 ? (
            <Empty icon={<Database className="h-6 w-6" />} title="No recordings yet">They appear here as soon as you start mapping.</Empty>
          ) : (
            <div className="overflow-x-auto custom-scrollbar">
              <table className="min-w-full">
                <thead className="border-y border-gray-100 dark:border-gray-800">
                  <tr>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Recording</th>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Sweeps</th>
                    <th className="py-3 text-left text-theme-xs font-medium text-gray-500 dark:text-gray-400">Status</th>
                    <th className="py-3 text-right text-theme-xs font-medium text-gray-500 dark:text-gray-400">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
                  {state.sessions.map((s) => {
                    const recording = state.mode === "mapping" && state.name === s.name;
                    const jobs = state.jobs.filter((j) => j.session === s.name);
                    return (
                      <tr key={s.name}>
                        <td className="py-3 pr-3">
                          <p className="text-theme-sm font-medium text-gray-800 dark:text-white/90">{s.name}</p>
                          <p className="text-theme-xs text-gray-500 dark:text-gray-400">{s.started}{s.ended ? ` → ${s.ended.slice(11)}` : ""}</p>
                          {jobs.map((j) => (
                            <div key={j.map} className="mt-2 max-w-sm">
                              <p className="text-theme-xs text-gray-500 dark:text-gray-400">
                                {j.kind === "clean" ? "Cleaning" : "Building"} "{j.map}": {j.state === "running" ? (j.step === "mapping" ? `mapping ${j.done}/${j.total}` : j.step === "voting" ? "voting over the run" : "building the 3D map") : j.state}{j.error ? ` - ${j.error}` : ""}
                              </p>
                              {j.state === "running" && (
                                <div className="mt-1 h-1.5 rounded-full bg-gray-100 dark:bg-gray-800">
                                  <div className="h-1.5 rounded-full bg-brand-500 transition-all" style={{ width: `${j.total ? (100 * j.done) / j.total : 0}%` }} />
                                </div>
                              )}
                            </div>
                          ))}
                        </td>
                        <td className="py-3 pr-3 text-theme-sm text-gray-600 dark:text-gray-400">{recording ? state.mapping?.recorded ?? s.sweeps : s.sweeps}</td>
                        <td className="py-3 pr-3">{recording ? <Badge tone="error" dot>Recording</Badge> : <Badge>Saved</Badge>}</td>
                        <td className="py-3">
                          <div className="flex justify-end">
                            <IconButton title={recording ? "Still recording" : "Build a map from this recording"} disabled={recording} onClick={() => rebuild(s.name)}>
                              <Hammer className="h-4 w-4" />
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
        <div className="col-span-12 xl:col-span-4">
          <Alert variant="info" title="What a recording keeps">
            Per LiDAR sweep: its time, the leg odometry pose and the points around the robot with their height above the floor (about 30 kB). Rebuilding with
            other settings or a better algorithm needs no robot. Recordings and maps stay in the data folder on this PC - never in git.
          </Alert>
        </div>
      </div>
    </>
  );
}
