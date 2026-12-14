import { Gauge } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import { getJSON } from "../api";
import { BridgeCommands, soc0Host } from "../components/BridgeCommands";
import { Alert, Badge, Card, CardHeader, Empty, PageHeader, Segmented, type Tone } from "../components/ui";
import { useApp } from "../context";
import { cx } from "../util";
import { RobotFigure, type Figure } from "./RobotFigure";

const Robot3D = lazy(() => import("../components/Robot3D"));   // three.js loads only when the 3D view is shown

type Joint = { name: string; position: number | null; velocity: number | null; effort: number | null; error_code: number | null };
type Group = { state: number; joints: Joint[]; age: number };
type Motor = { motor_temp?: number; board_temp?: number; mcu_temp?: number; fan_speed?: number; age: number };
type JointsData = { bridge: string; typed: boolean; groups: Record<string, Group>; motors: Record<string, Motor>; model: Figure | null };
const COPY_URDF = "scp -r agi@10.0.1.41:/agibot/software/aimdk/extra/mc-rl/x2_urdf/X2_URDF-v1.3.0 C:\\X2\\Merging_X2_D1\\data\\robot_model\\";

const GROUPS: [string, string][] = [
  ["leg", "Legs"],
  ["waist", "Waist"],
  ["arm", "Arms"],
  ["head", "Head"],
  ["hand", "Hands"],
];
// aimdk_msgs/DomainErrorState
const STATE: Record<number, [string, Tone]> = {
  0: ["Normal", "success"],
  1: ["Damping", "warning"],
  2: ["Powered down", "error"],
  3: ["Disabled", "warning"],
  4: ["Disconnected", "error"],
};

const deg = (r: number | null) => (r == null ? "–" : ((r * 180) / Math.PI).toFixed(1));
const num = (v: number | null | undefined, d = 1) => (v == null ? "–" : v.toFixed(d));
const tempTone = (t?: number) => (t == null || t <= 0 || t >= 200 ? "" : t >= 85 ? "text-error-500 font-semibold" : t >= 70 ? "text-warning-500 font-semibold" : "");
/** 0, or 200 and up (the robot sends 254 / 255 when it has no reading: left_hip_pitch_joint, head motors, 2026-12-14) = no temperature reading */
function Temp({ t }: { t?: number }) {
  if (t == null) return <>–</>;
  if (t <= 0 || t >= 200) return <span className="text-gray-400" title={`The motor reports ${t}: no temperature reading`}>n/a</span>;
  return <>{t}</>;
}

export function Joints() {
  const { state, dark } = useApp();
  const [data, setData] = useState<JointsData | null>(null);
  const [view, setView] = useState<"3d" | "labels">("3d");
  const [err, setErr] = useState("");
  // asking every second also keeps the joint subscriptions open while this page is shown
  useEffect(() => {
    let gone = false;
    const tick = () =>
      getJSON<JointsData>("/api/joints")
        .then((d) => !gone && (setData(d), setErr("")))
        .catch((e) => !gone && setErr(String(e?.message ?? e)));
    tick();
    const id = setInterval(tick, 1000);
    return () => {
      gone = true;
      clearInterval(id);
    };
  }, []);

  const groups = data ? GROUPS.filter(([g]) => data.groups[g]?.joints.length) : [];   // no hands fitted: no empty table
  const liveJoints = Object.fromEntries(Object.values(data?.groups ?? {}).flatMap((g) => g.joints.map((j) => [j.name, j])));
  return (
    <>
      <PageHeader title="Joints" />
      {err && (
        <Alert variant="error" title="Couldn't read the joints" className="mb-6">
          {err}
        </Alert>
      )}
      {data && (data.bridge !== "live" || !data.typed) && (
        <Alert variant="warning" title={data.bridge !== "live" ? "No camera bridge" : "The bridge was started without the robot's message types"} className="mb-6">
          <p className="mb-3">
            Joint data comes through the bridge on soc0 and needs AgiBot's message types. This (re)starts it with them - it stops the old bridge first:
          </p>
          <BridgeCommands host={soc0Host(state?.link, null)} />
        </Alert>
      )}
      {data && (groups.length > 0 || data.model) && (
        <Card className="mb-4 p-5 sm:p-6 md:mb-6">
          {data.model ? (
            <>
              {/* the URDF figure shows even without live data: standing at zero angles until the joints arrive */}
              <CardHeader
                title={groups.length ? "Where each joint is now" : "Robot model (URDF)"}
                subtitle={
                  groups.length
                    ? `${data.model.file} · ${data.model.matched} of ${data.model.moving} joints live · torque and motor °C per joint · hover a dot for details`
                    : `${data.model.file} · ${data.model.moving} joints · zero pose from the URDF: no live joint data yet - angles, torque and °C fill in once the bridge sends joints`
                }
                right={
                  <div className="flex items-center gap-2">
                    {!groups.length && <Badge tone="light">not live</Badge>}
                    {data.model.url && (
                      <Segmented value={view} onChange={setView} options={[{ value: "3d", label: "3D" }, { value: "labels", label: "Labels" }]} />
                    )}
                  </div>
                }
              />
              {view === "3d" && data.model.url ? (
                <>
                  <Suspense fallback={<div className="flex h-[520px] items-center justify-center text-theme-sm text-gray-500">Loading the 3D view…</div>}>
                    <Robot3D url={data.model.url} joints={liveJoints} motors={data.motors} dark={dark} />
                  </Suspense>
                  <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
                    Joint markers: green ok · orange 70 °C+ · red 85 °C+ · grey no reading. Hover one for its angle, torque and °C; the Labels view lists every joint.
                  </p>
                </>
              ) : (
                <RobotFigure fig={data.model} joints={liveJoints} motors={data.motors} />
              )}
            </>
          ) : (
            <Empty icon={<Gauge className="h-5 w-5" />} title="No robot model on this PC yet">
              Copy the robot's URDF folder (read-only) into the console's data folder, then reload:
              <pre className="mt-2 overflow-x-auto rounded-lg bg-gray-900 p-3 text-left font-mono text-theme-xs text-gray-100">{COPY_URDF}</pre>
            </Empty>
          )}
        </Card>
      )}
      {!groups.length ? (
        <Card className="p-5 sm:p-6">
          <Empty icon={<Gauge className="h-5 w-5" />} title={data?.typed ? "Waiting for joint data…" : "No joint data"}>
            {data?.typed ? "The robot sends joint states continuously; they appear within a few seconds." : "Start the bridge as shown above."}
          </Empty>
        </Card>
      ) : (
        <div className="space-y-4 md:space-y-6">
          {groups.map(([g, title]) => {
            const grp = data!.groups[g];
            const [label, tone] = STATE[grp.state] ?? [`State ${grp.state}`, "warning" as Tone];
            return (
              <Card key={g} className="overflow-hidden px-4 pb-3 pt-4 sm:px-6">
                <CardHeader
                  title={title}
                  subtitle={`${grp.joints.length} joints · ${grp.age < 3 ? "live" : `${grp.age.toFixed(0)} s old`}`}
                  right={<Badge tone={tone} dot>{label}</Badge>}
                />
                <div className="max-w-full overflow-x-auto custom-scrollbar">
                  <table className="min-w-full text-theme-sm">
                    <thead>
                      <tr className="border-y border-gray-100 text-left text-theme-xs text-gray-500 dark:border-gray-800 dark:text-gray-400">
                        <th className="py-2 pr-4 font-medium">Joint</th>
                        <th className="py-2 pr-4 text-right font-medium">Position (°)</th>
                        <th className="py-2 pr-4 text-right font-medium">Speed (°/s)</th>
                        <th className="py-2 pr-4 text-right font-medium">Torque (N·m)</th>
                        <th className="py-2 pr-4 text-right font-medium">Motor °C</th>
                        <th className="py-2 pr-4 text-right font-medium">Board °C</th>
                        <th className="py-2 text-right font-medium">Error</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
                      {grp.joints.map((j) => {
                        const m = data!.motors[j.name];
                        return (
                          <tr key={j.name} className="text-gray-700 dark:text-gray-300">
                            <td className="py-2 pr-4 font-medium text-gray-800 dark:text-white/90">{j.name}</td>
                            <td className="py-2 pr-4 text-right tabular-nums">{deg(j.position)}</td>
                            <td className="py-2 pr-4 text-right tabular-nums">{deg(j.velocity)}</td>
                            <td className="py-2 pr-4 text-right tabular-nums">{num(j.effort)}</td>
                            <td className={cx("py-2 pr-4 text-right tabular-nums", tempTone(m?.motor_temp))}>
                              <Temp t={m?.motor_temp} />
                            </td>
                            <td className={cx("py-2 pr-4 text-right tabular-nums", tempTone(m?.board_temp))}>
                              <Temp t={m?.board_temp} />
                            </td>
                            <td className="py-2 text-right">{j.error_code ? <Badge tone="error">{j.error_code}</Badge> : <span className="text-gray-400">0</span>}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}
