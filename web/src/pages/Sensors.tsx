import { Camera, Radar } from "lucide-react";
import { useEffect } from "react";
import { getJSON } from "../api";
import { BridgeCommands, soc0Host } from "../components/BridgeCommands";
import { Alert, Badge, Card, CardHeader, Empty, PageHeader, type Tone } from "../components/ui";
import { useApp } from "../context";

/** The robot's cameras and LiDAR through foxglove_bridge on soc0. The start command below runs it with AgiBot's message
 *  types (aimdk_msgs), so the same bridge also carries joints, speaker volume, speech and gestures. */
export function Sensors() {
  const { state } = useApp();
  // the console subscribes to the cameras only while this page is open (keeps the robot's network quiet otherwise)
  useEffect(() => {
    const watch = () => getJSON("/api/cameras/watch").catch(() => {});
    watch();
    const id = setInterval(watch, 3000);
    return () => clearInterval(id);
  }, []);
  if (!state) return <PageHeader title="Sensors" />;
  const b = state.bridge;
  const tone: Tone = b.status === "live" ? "success" : b.status === "off" ? "light" : b.status === "connecting" ? "primary" : "warning";
  const t = Math.floor(state.now);

  return (
    <>
      <PageHeader title="Sensors" />
      {b.status !== "live" && (
        <Alert variant="warning" title="Live cameras and LiDAR need a bridge on the robot" className="mb-6">
          <p>
            The robot's HTTP API and MQTT do not carry them. Start <code className="rounded bg-white/60 px-1 dark:bg-white/10">foxglove_bridge</code> on soc0 once after
            the robot is switched on (here for {state?.link === "wifi" ? "the robot Wi-Fi" : "the LAN"}; the same bridge answers on both). This console connects within
            15 s, only subscribes, and takes one still frame per camera per second.
          </p>
          <div className="mt-3">
            <BridgeCommands host={soc0Host(state?.link, null)} />
          </div>
        </Alert>
      )}

      <Card className="mb-6 p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h3 className="text-lg font-semibold text-gray-800 dark:text-white/90">Foxglove bridge</h3>
            <p className="mt-1 break-all text-theme-sm text-gray-500 dark:text-gray-400">{b.detail || "Set the bridge URL in Settings"}</p>
          </div>
          <div className="flex items-center gap-3">
            <Badge tone="light">{b.robot_topics} robot topics</Badge>
            <Badge tone={tone} dot>
              {b.status}
            </Badge>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 md:gap-6 2xl:grid-cols-3">
        {b.cameras.map((c) => (
          <Card key={c.id} className="overflow-hidden">
            <div className="aspect-video bg-gray-100 dark:bg-gray-900">
              {c.age !== null ? (
                <img src={`/api/camera/${c.id}?t=${t}`} alt={c.name} className="h-full w-full object-contain" />
              ) : (
                <Empty icon={<Camera className="h-6 w-6" />} title="No video" />
              )}
            </div>
            <div className="flex items-center justify-between px-5 py-4">
              <span className="text-theme-sm font-medium text-gray-800 dark:text-white/90">{c.name}</span>
              <Badge tone={c.age === null ? "light" : c.age < 3 ? "success" : "warning"} dot>
                {c.age === null ? "waiting" : `${c.age.toFixed(1)} s ago`}
              </Badge>
            </div>
          </Card>
        ))}
        <Card className="overflow-hidden">
          <div className="aspect-video bg-gray-950">
            {b.lidar ? (
              <img src={`/api/lidar.png?t=${t}`} alt="LiDAR" className="h-full w-full object-contain" />
            ) : (
              <Empty icon={<Radar className="h-6 w-6" />} title="No LiDAR data" />
            )}
          </div>
          <div className="px-5 py-4">
            <CardHeader
              title={<span className="text-theme-sm">LiDAR · top view ±8 m</span>}
              subtitle="Sensor frame: up = forward, coloured by height"
              right={b.lidar ? <Badge tone="success" dot>{b.lidar.points} pts</Badge> : <Badge dot>waiting</Badge>}
            />
          </div>
        </Card>
      </div>
    </>
  );
}
