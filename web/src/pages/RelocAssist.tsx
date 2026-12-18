// Relocalization help: the robot's chest LiDAR drawn as red dots on the working map, at the robot's own pose
// estimate or at a pose the operator sets (press + drag on the map, rotate, "Snap"). The PC can also search the
// whole map ("Auto-align"). "Send" hands the pose to the robot the way AgiBot documents it (through the bridge).
import { Crosshair, RotateCcw, RotateCw, ScanSearch, Send, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getJSON, send, type MatchResult, type Pose2, type RelocScan } from "../api";
import type { PoseInput } from "../components/MapView";
import { Alert, Badge, Button, type Tone } from "../components/ui";
import { errorToast, useApp } from "../context";

const pct = (v: number) => `${Math.round(v * 100)}%`;
const degOf = (r: number) => {
  let d = Math.round((r * 180) / Math.PI) % 360;
  if (d > 180) d -= 360;
  if (d <= -180) d += 360;
  return d;
};
const cxBox = (manual: boolean) =>
  `flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3 ${manual ? "bg-warning-50 dark:bg-warning-500/10" : "bg-brand-50 dark:bg-brand-500/10"}`;

export const matchTone = (on: number | null | undefined): Tone =>
  on == null ? "light" : on >= 0.6 ? "success" : on >= 0.35 ? "warning" : "error";

export function useRelocAssist(active: boolean) {
  const { notify, confirm, run } = useApp();
  const [scan, setScan] = useState<RelocScan | null>(null);
  const [manual, setManual] = useState<Pose2 | null>(null);
  const [manualOn, setManualOn] = useState<number | null>(null);
  const [busy, setBusy] = useState<"" | "auto" | "snap" | "send">("");

  useEffect(() => {
    if (!active) {
      setScan(null);        // a scan kept from the trip that just ended stayed on the map where the robot was then
      return;
    }
    let gone = false;
    const load = () =>
      getJSON<RelocScan>("/api/reloc/scan")
        .then((v) => !gone && setScan(v))
        .catch(() => !gone && setScan(null));
    load();
    const id = setInterval(load, 1000);
    return () => {
      gone = true;
      clearInterval(id);
    };
  }, [active]);

  // how well the operator's pose fits: measured on the PC against the map, again with every new scan
  const scanAge = scan?.scan_age != null ? Math.floor(scan.scan_age) : null;
  useEffect(() => {
    if (!active || !manual || !scan?.points.length) {
      setManualOn(null);
      return;
    }
    let gone = false;
    send("POST", "/api/reloc/match", { mode: "score", ...manual })
      .then((r) => !gone && setManualOn((r as unknown as MatchResult).on))
      .catch(() => !gone && setManualOn(null));
    return () => {
      gone = true;
    };
  }, [active, manual, scan?.points.length, scanAge]);

  const start = manual ?? (scan?.slam ? { x: scan.slam.x, y: scan.slam.y, yaw: scan.slam.yaw } : null);

  const match = useCallback(
    async (mode: "global" | "local") => {
      if (mode === "local" && !start) return;
      setBusy(mode === "global" ? "auto" : "snap");
      try {
        const r = (await send("POST", "/api/reloc/match", mode === "global" ? { mode } : { mode, ...start })) as unknown as MatchResult;
        setManual({ x: r.x, y: r.y, yaw: r.yaw });
        notify(r.on >= 0.6 ? "success" : "warning", {
          title: mode === "global" ? `Best fit on the map: ${pct(r.on)} of the LiDAR on walls` : `Snapped: ${pct(r.on)} of the LiDAR on walls`,
          reason: r.on >= 0.6 ? "The red dots line up with the walls - check by eye, then send the position." : "Not a clear fit yet.",
          hint: r.on >= 0.6 ? undefined : "Press roughly where the robot stands and drag toward where it faces, then Snap again.",
        });
      } catch (e) {
        notify("error", errorToast(e, "Couldn't align the LiDAR with the map"));
      }
      setBusy("");
    },
    [start, notify],
  );

  const rotate = (deg: number) => start && setManual({ ...start, yaw: start.yaw + (deg * Math.PI) / 180 });
  const pick = (p: PoseInput) => setManual({ x: p.x, y: p.y, yaw: p.yaw ?? start?.yaw ?? 0 });

  // what "Send to robot" sends: the operator's alignment, else the robot's own estimate (often already right)
  const sendable = start;
  const sendableOn = manual ? manualOn : scan?.match?.on ?? null;

  const sendPose = async () => {
    const pose = sendable;
    if (!pose) return;
    const ok = await confirm({
      title: manual ? "Send your aligned position to the robot?" : "Send the robot's own estimate back as its position?",
      lines: [
        `x ${pose.x.toFixed(2)} m · y ${pose.y.toFixed(2)} m · facing ${degOf(pose.yaw)}°${sendableOn != null ? ` · ${pct(sendableOn)} of the LiDAR on walls` : ""}.`,
        "The robot restarts its localization from it: it stops, then matches its LiDAR within a few metres of this spot.",
        "Sent through the camera bridge as AgiBot's start_relocalization + /relocalization_pose (the spot as a map pixel).",
        "Keep the robot standing still until it has found itself.",
      ],
      ok: "Send position",
    });
    if (!ok) return;
    setBusy("send");
    if (await run("relocalize-pose", pose)) setManual(null);
    setBusy("");
  };

  // the dots are drawn from where the robot was when the sweep came (one a second: a walking, turning robot's sweep
  // drawn at its newest pose showed "obstacles" in open space - robot test 2026-12-16); the arrow at its newest pose
  const overlay = scan?.points.length
    ? manual
      ? { ...manual, points: scan.points, manual: true }
      : scan.slam
        ? { x: scan.slam.x, y: scan.slam.y, yaw: scan.slam.yaw, points: scan.points, from: scan.scan_pose ?? undefined }
        : null
    : null;

  return { scan, manual, manualOn, sendable, sendableOn, busy, overlay, match, rotate, pick, sendPose, clear: () => setManual(null) };
}

export function RelocPanel({
  a,
  timedOut,
  slamRunning = null,
}: {
  a: ReturnType<typeof useRelocAssist>;
  timedOut: boolean;
  /** the robot SLAM's own state: localization running (null = unknown) */
  slamRunning?: boolean | null;
}) {
  const s = a.scan;
  const robotOn = s?.match?.on ?? null;
  return (
    <div className="mt-6 border-t border-gray-100 pt-5 dark:border-gray-800">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-base font-semibold text-gray-800 dark:text-white/90">LiDAR check</h4>
        <span className="flex flex-wrap gap-2">
          {slamRunning != null && (
            <Badge tone={slamRunning ? "success" : "warning"} dot>
              Robot's SLAM: {slamRunning ? "localizing" : "stopped"}
            </Badge>
          )}
          {robotOn != null && (
            <Badge tone={matchTone(robotOn)} dot>
              Robot's estimate: {pct(robotOn)} on walls
            </Badge>
          )}
        </span>
      </div>


      {!s || s.bridge !== "live" ? (
        <Alert variant="warning" title="No camera bridge">
          The LiDAR reaches the console through foxglove_bridge on the robot. Start it on soc0 (Sensors page shows the command).
        </Alert>
      ) : s.lidar_empty ? (
        <Alert variant="error" title="The robot's LiDAR sends empty frames">
          The robot can't relocalize without LiDAR points. Check that nothing covers the chest LiDAR; if it stays empty, restart the robot.
        </Alert>
      ) : !s.points.length ? (
        <p className="text-theme-sm text-gray-500 dark:text-gray-400">Waiting for a LiDAR scan…</p>
      ) : (
        <p className="text-theme-sm text-gray-500 dark:text-gray-400">
          {s.points.length} LiDAR points{s.scan_age != null ? ` · ${s.scan_age.toFixed(1)} s ago` : ""} · red dots on the map
          {s.slam ? ", placed at the robot's own estimate" : " - the robot has no position estimate yet"}.
        </p>
      )}

      {timedOut && (
        <Alert variant="info" title="The robot didn't confirm its position within a minute" className="mt-3">
          {robotOn != null && robotOn >= 0.6
            ? `Its own estimate already fits the walls (${pct(robotOn)}): press "Send to robot" below so it takes that position and confirms.`
            : "Line the red dots up with the walls yourself: press on the map where the robot stands and drag toward where it faces, then rotate or Snap, and send the position."}
        </Alert>
      )}

      <div className="mt-4 space-y-3">
        <p className="text-theme-xs text-gray-500 dark:text-gray-400">
          Align by hand: press on the map where the robot stands, drag toward where it faces. Then rotate or Snap until the red dots sit on the walls.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" disabled={!!a.busy || !s?.points.length} onClick={() => a.match("global")}>
            <ScanSearch className="h-4 w-4" /> {a.busy === "auto" ? "Searching the map…" : "Auto-align"}
          </Button>
          <Button size="sm" variant="outline" disabled={!!a.busy || !s?.points.length || !(a.manual || s?.slam)} onClick={() => a.match("local")}>
            <Crosshair className="h-4 w-4" /> {a.busy === "snap" ? "Snapping…" : "Snap to walls"}
          </Button>
          <Button size="sm" variant="ghost" disabled={!(a.manual || s?.slam)} onClick={() => a.rotate(10)} title="Turn left 10°">
            <RotateCcw className="h-4 w-4" /> 10°
          </Button>
          <Button size="sm" variant="ghost" disabled={!(a.manual || s?.slam)} onClick={() => a.rotate(2)} title="Turn left 2°">
            <RotateCcw className="h-4 w-4" /> 2°
          </Button>
          <Button size="sm" variant="ghost" disabled={!(a.manual || s?.slam)} onClick={() => a.rotate(-2)} title="Turn right 2°">
            <RotateCw className="h-4 w-4" /> 2°
          </Button>
          <Button size="sm" variant="ghost" disabled={!(a.manual || s?.slam)} onClick={() => a.rotate(-10)} title="Turn right 10°">
            <RotateCw className="h-4 w-4" /> 10°
          </Button>
        </div>
        {a.sendable && (
          <div className={cxBox(!!a.manual)}>
            <span className="text-theme-sm text-gray-700 dark:text-gray-300">
              {a.manual ? "Your pose" : "Robot's estimate"}: x {a.sendable.x.toFixed(2)} m · y {a.sendable.y.toFixed(2)} m · facing {degOf(a.sendable.yaw)}°
              {a.sendableOn != null && (
                <Badge tone={matchTone(a.sendableOn)} className="ml-2">
                  {pct(a.sendableOn)} on walls
                </Badge>
              )}
            </span>
            <span className="flex gap-2">
              {a.manual && (
                <Button size="sm" variant="ghost" onClick={a.clear} title="Back to the robot's estimate">
                  <X className="h-4 w-4" />
                </Button>
              )}
              <Button size="sm" onClick={a.sendPose} disabled={!!a.busy}>
                <Send className="h-4 w-4" /> {a.busy === "send" ? "Sending…" : "Send to robot"}
              </Button>
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
