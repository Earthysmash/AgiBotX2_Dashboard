// Face greeting - structure only, not switched on: which of the robot's 5 head cameras it would rely on (scored by
// x2console/greeter.py from the frames the bridge brings) and the greeting rules. "Check the cameras" keeps the
// cameras subscribed while it runs, like the Sensors page. Nothing is sent to the robot; nobody is greeted yet.
import { Camera, CheckCircle2 } from "lucide-react";
import { useEffect, useState } from "react";
import { getJSON } from "../api";
import { Badge, Button, Card, CardHeader } from "../components/ui";
import { cx } from "../util";

type Row = {
  camera: string; facing: string; kind: string; note: string; score: number; sending: number; fps: number; quality: number;
  faces_seen: number; why: string; picture: { width: number; height: number; brightness: number; sharpness: number; colour: boolean } | null;
};
type Rules = { max_distance_m: number; min_face_frac: number; dwell_s: number; cooldown_s: number; lost_s: number; hours: [string, string] };
type GreeterState = { chosen: string | null; cameras: Row[]; rules: Rules; detector: string; bridge: string; connected: boolean };

export function GreetCameras() {
  const [watch, setWatch] = useState(false);
  const [g, setG] = useState<GreeterState | null>(null);

  useEffect(() => {
    let gone = false;
    const load = () => getJSON<GreeterState>(`/api/greeter?watch=${watch ? 1 : 0}`).then((d) => !gone && setG(d)).catch(() => {});
    load();
    const t = watch ? setInterval(load, 2000) : undefined;
    return () => {
      gone = true;
      if (t) clearInterval(t);
    };
  }, [watch]);

  const r = g?.rules;
  const anyFrames = (g?.cameras ?? []).some((c) => c.why !== "no frames yet");
  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title="Face greeting - which camera to rely on"
        subtitle="Structure only, not switched on yet: scores the 5 head cameras from what they send now. Nobody is greeted, nothing is sent to the robot."
        right={
          <Button variant={watch ? "outline" : "primary"} size="sm" onClick={() => setWatch((w) => !w)}>
            <Camera className="h-4 w-4" /> {watch ? "Stop checking" : "Check the cameras"}
          </Button>
        }
      />
      {watch && !anyFrames && (
        <p className="mb-3 text-theme-sm text-gray-500 dark:text-gray-400">
          {g?.connected ? "Waiting for camera frames from the bridge…" : "No camera frames - the bridge to the robot isn't connected."}
        </p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-left text-theme-sm">
          <thead>
            <tr className="text-theme-xs text-gray-500 dark:text-gray-400">
              <th className="py-2 pr-3 font-medium">Camera</th>
              <th className="py-2 pr-3 font-medium">Score</th>
              <th className="py-2 pr-3 font-medium">Frames/s</th>
              <th className="py-2 font-medium">Picture</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
            {(g?.cameras ?? []).map((c) => (
              <tr key={c.camera} className={cx(c.camera === g?.chosen && "bg-success-50/60 dark:bg-success-500/10")}>
                <td className="py-2 pr-3">
                  <div className="flex items-center gap-2 font-medium text-gray-800 dark:text-white/90">
                    {c.camera}
                    {c.camera === g?.chosen && (
                      <Badge tone="success">
                        <CheckCircle2 className="h-3.5 w-3.5" /> relies on this
                      </Badge>
                    )}
                  </div>
                  <div className="text-theme-xs text-gray-500 dark:text-gray-400">
                    {c.facing}, {c.kind} - {c.note}
                  </div>
                </td>
                <td className="py-2 pr-3">
                  <div className="flex items-center gap-2">
                    <div className="h-2 w-20 overflow-hidden rounded-full bg-gray-200 dark:bg-gray-800">
                      <div className="h-full rounded-full bg-brand-500" style={{ width: `${Math.round(c.score * 100)}%` }} />
                    </div>
                    <span className="tabular-nums text-theme-xs text-gray-600 dark:text-gray-300">{c.score.toFixed(2)}</span>
                  </div>
                </td>
                <td className="py-2 pr-3 tabular-nums text-theme-xs text-gray-600 dark:text-gray-300">{c.fps.toFixed(1)}</td>
                <td className="py-2 text-theme-xs text-gray-600 dark:text-gray-300">
                  {c.why}
                  {c.picture && (
                    <span className="text-gray-400">
                      {" "}
                      · {c.picture.width}x{c.picture.height}, brightness {Math.round(c.picture.brightness)}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {r && (
        <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
          Greeting rules (for later): someone looking at the robot, within {r.max_distance_m} m (or a face at least {Math.round(r.min_face_frac * 100)}% of
          the picture tall), who stays {r.dwell_s} s; each person once; at most once every {r.cooldown_s} s; {r.hours[0]}–{r.hours[1]}; never during a trip or
          while speaking. Score = what the camera is by design × is it sending × picture quality × faces it sees. Face detector: {g?.detector}.
        </p>
      )}
    </Card>
  );
}
