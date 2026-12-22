import { Camera } from "lucide-react";
import { lazy, Suspense, useEffect } from "react";
import { getJSON } from "../api";
import { TeleopPanel } from "../components/TeleopPanel";
import { Alert, Badge, Card, CardHeader, Empty, PageHeader } from "../components/ui";
import { useApp } from "../context";

const SlamMap3D = lazy(() => import("../components/SlamMap3D"));   // three.js loads after the page

/** Drive the X2 from this PC (x2console/teleop.py), with the head camera and the LiDAR in 3D to see where it goes. */
export function Teleop() {
  const { state } = useApp();
  // the cameras stay subscribed while this page is open (one still frame a second, like the Sensors page)
  useEffect(() => {
    const watch = () => getJSON("/api/cameras/watch").catch(() => {});
    watch();
    const id = setInterval(watch, 3000);
    return () => clearInterval(id);
  }, []);
  if (!state) return <PageHeader title="Teleop" />;
  const cam = state.bridge.cameras.find((c) => c.name.startsWith("Head front")) ?? state.bridge.cameras[0];
  const fresh = cam && cam.age !== null && cam.age < 5;
  const t = Math.floor(state.now);

  return (
    <>
      <PageHeader title="Teleop" />
      <Alert variant="warning" title="The robot walks while you hold a key - it does not avoid obstacles" className="mb-6">
        Unplug the LAN cable and use the robot Wi-Fi, clear the area, and keep the remote in hand: it overrides this PC and has the emergency stop.
        This also works while the robot builds a map (the Mapping page has the same controls).
      </Alert>
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 xl:col-span-5">
          <TeleopPanel />
        </div>
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Head camera"
              subtitle="One still frame a second through the bridge - look at the robot itself when it moves"
              right={<Badge tone={fresh ? "success" : "light"} dot>{fresh ? "Live" : "No frames"}</Badge>}
            />
            <div className="map-canvas flex aspect-video items-center justify-center overflow-hidden rounded-xl">
              {cam && fresh ? (
                <img src={`/api/camera/${cam.id}?t=${t}`} alt={cam.name} className="h-full w-full object-contain" />
              ) : (
                <Empty icon={<Camera className="h-6 w-6" />} title="No camera frames">
                  They come through the robot's bridge (Sensors page).
                </Empty>
              )}
            </div>
          </Card>
          <Card className="p-5 sm:p-6">
            <CardHeader title="Around the robot" subtitle="The LiDAR now, on the robot's own 3D map when its SLAM sends it" />
            <Suspense fallback={<div className="map-canvas animate-pulse rounded-xl" style={{ height: "40vh" }} />}>
              <SlamMap3D height="40vh" />
            </Suspense>
          </Card>
        </div>
      </div>
    </>
  );
}
