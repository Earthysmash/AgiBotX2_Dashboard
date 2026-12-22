import { Crosshair, LocateFixed, ScanSearch, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Pose } from "../api";
import { MapCanvas } from "../components/MapCanvas";
import { NavPanel } from "../components/NavPanel";
import { Alert, Badge, Button, Card, CardHeader, Empty, Label, PageHeader, type Tone } from "../components/ui";
import { useApp } from "../context";
import { deg, fmt, pct } from "../util";
import { Rows } from "./Dashboard";

const STATUS: Record<string, { tone: Tone; text: string }> = {
  "not placed": { tone: "light", text: "Not placed yet" },
  checking: { tone: "warning", text: "Checking the placement" },
  tracking: { tone: "success", text: "Tracking" },
  uncertain: { tone: "warning", text: "Uncertain" },
  lost: { tone: "error", text: "Lost" },
};

export function Localization() {
  const { state, act } = useApp();
  const [choice, setChoice] = useState<string>(() => {
    try {
      return sessionStorage.getItem("x2-onprem-map") ?? "";
    } catch {
      return "";
    }
  });
  const [placing, setPlacing] = useState(false);
  const picked = useRef(false);                      // the operator chose in the list: leave their choice alone
  const maps = state?.maps ?? [];
  const inUse = state?.localizing?.map;
  useEffect(() => {
    if (!picked.current && inUse && maps.some((m) => m.name === inUse)) setChoice(inUse);   // show the map in use
    else if (maps.length && !maps.some((m) => m.name === choice)) setChoice(maps[0].name);
  }, [maps, choice, inUse]);
  useEffect(() => {
    try {
      sessionStorage.removeItem("x2-onprem-map");
    } catch {
      /* nothing to forget */
    }
  }, []);
  if (!state) return <PageHeader title="Localization" />;
  const loc = state.localizing;
  const st = loc ? STATUS[loc.status] ?? STATUS.checking : null;
  const lr = loc?.locate;

  const use = () => act("/api/localize/start", { map: choice }, { title: `Using "${choice}"`, reason: "Place the robot by hand or let it be found automatically." }, "Couldn't open the map");
  const place = (p: Pose) => {
    setPlacing(false);
    act("/api/localize/pose", { x: p[0], y: p[1], yaw: p[2] }, { title: "Placed", reason: "Checking it against the map with the next sweeps." }, "Couldn't place the robot");
  };
  const auto = () => act("/api/localize/auto", {}, { title: "Searching the whole map", reason: "With the next LiDAR sweep - about a second." }, "Couldn't start the search");
  const stop = () => {
    setPlacing(false);
    act("/api/localize/stop", {}, "Stopped following the robot", "Couldn't stop");
  };

  return (
    <>
      <PageHeader title="Localization" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-4">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Map" subtitle="Which saved map the robot is on" />
            {maps.length === 0 ? (
              <Empty icon={<LocateFixed className="h-6 w-6" />} title="No maps yet">Make and save a map on the Mapping page first.</Empty>
            ) : (
              <>
                <Label htmlFor="map-choice">Saved maps</Label>
                <select
                  id="map-choice"
                  value={choice}
                  onChange={(e) => {
                    picked.current = true;
                    setChoice(e.target.value);
                  }}
                  className="h-11 w-full rounded-lg border border-gray-300 bg-transparent px-4 text-sm text-gray-800 shadow-theme-xs focus:border-brand-300 focus:outline-hidden focus:ring-3 focus:ring-brand-500/10 dark:border-gray-700 dark:bg-gray-900 dark:text-white/90"
                >
                  {maps.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name}{m.size_m ? ` (${m.size_m[0]} × ${m.size_m[1]} m)` : ""}
                    </option>
                  ))}
                </select>
                <div className="mt-5 flex justify-end">
                  <Button onClick={use} disabled={state.mode === "mapping" || (loc?.map === choice)}>
                    <LocateFixed className="h-4 w-4" /> {loc?.map === choice ? "In use" : "Use this map"}
                  </Button>
                </div>
                {state.mode === "mapping" && <p className="mt-3 text-theme-xs text-warning-700 dark:text-orange-400">Stop mapping first (Mapping page).</p>}
              </>
            )}
          </Card>

          {loc && st && (
            <Card className="p-5 sm:p-6">
              <CardHeader title="Robot" subtitle={`On "${loc.map}"`} right={<Badge tone={st.tone} dot>{loc.placing ? "Placing…" : st.text}</Badge>} />
              <Rows
                rows={[
                  ["Fit to the map", pct(loc.score)],
                  ["Not on the map", loc.changed === null ? "—" : `${pct(loc.changed)} of the points (people, moved things)`],
                  ["Uncertainty (filter)", loc.sigma ? `±${fmt(loc.sigma[0] * 100, 1)} cm, ±${fmt(deg(loc.sigma[1]), 1)}°` : "—"],
                  ["Position", loc.pose ? `${fmt(loc.pose[0], 2)}, ${fmt(loc.pose[1], 2)} m` : "—"],
                  ["Heading", loc.pose ? `${fmt(deg(loc.pose[2]), 0)}°` : "—"],
                  [
                    "Automatic search",
                    !lr ? "—" : lr.state !== "done" ? `${lr.state}…` : !lr.found ? (lr.reason ?? "not found")
                      : `${lr.confident ? "found" : "not sure - not used"} (fit ${pct(lr.score)}, next best ${pct(lr.runner_up)}, ${fmt(lr.seconds)} s)`,
                  ],
                ]}
              />
              <div className="mt-6 grid grid-cols-1 gap-3">
                <Button variant={placing ? "primary" : "outline"} onClick={() => setPlacing((p) => !p)}>
                  <Crosshair className="h-4 w-4" /> {placing ? "Placing… (cancel)" : "Place by hand"}
                </Button>
                <Button variant="outline" onClick={auto}>
                  <ScanSearch className="h-4 w-4" /> Find automatically
                </Button>
                <Button variant="outline" onClick={stop}>
                  <Square className="h-4 w-4" /> Stop
                </Button>
              </div>
            </Card>
          )}
          {loc && <NavPanel state={state} />}
          {loc?.status === "lost" && (
            <Alert variant="error" title="The robot is lost on this map">
              Its sweeps no longer fit the map. Place it by hand again or find it automatically - meanwhile its position only follows the leg odometry.
            </Alert>
          )}
        </div>

        <Card className="col-span-12 p-5 sm:p-6 xl:col-span-8">
          <CardHeader title={loc ? `Map "${loc.map}"` : "Live LiDAR"} subtitle={loc ? "The robot, its path and its newest sweep on the map" : "Choose a map to follow the robot on it"} />
          <MapCanvas height="62vh" picking={placing && !!loc} onPose={place} />
        </Card>
      </div>
    </>
  );
}
