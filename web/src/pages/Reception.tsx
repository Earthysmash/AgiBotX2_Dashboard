import { Badge, Card, CardHeader, Checklist, PageHeader } from "../components/ui";
import { OnPremFrame } from "../components/OnPremFrame";
import { OnPremGo } from "../components/OnPremGo";
import { useApp } from "../context";

/** Guide a visitor: readiness, Go to a waypoint (X2 On-Prem's own way-finding), and the map with the robot on it. */
export function Reception() {
  const { state } = useApp();
  if (!state) return <PageHeader title="Reception" />;
  return (
    <>
      <PageHeader title="Reception" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-5">
          <OnPremGo />
          <Card className="p-5 sm:p-6">
            <CardHeader title="Readiness" subtitle="All must pass before Go" right={<Badge tone={state.ready ? "success" : "warning"}>{state.ready ? "Ready" : "Not ready"}</Badge>} />
            <Checklist items={state.readiness} />
          </Card>
        </div>
        <div className="col-span-12 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Map" subtitle={state.working.name ? `${state.working.name} · the robot, its way and the waypoints` : "No map open - Maps page, Localization"} />
            <OnPremFrame view="map" height="62vh" />
          </Card>
        </div>
      </div>
    </>
  );
}
