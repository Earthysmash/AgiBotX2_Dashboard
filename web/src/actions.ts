// Shared operator actions: guide a visitor to a waypoint, run a tour, and the data hooks they need.
import { useCallback, useEffect, useState } from "react";
import { deg, getJSON, type Plan, type Room, type Route, type RouteCheck, type Wall } from "./api";
import type { RoutePreview } from "./components/MapView";
import { errorToast, useApp, type ToastInput, type ToastKind } from "./context";

const SPEED = "The robot avoids obstacles on the way. Speed is set by the robot: max 0.5 m/s forward (overall limit 0.8 m/s).";
const CLEAR = "Make sure the path is clear. STOP NAVIGATION is in the top bar.";

/** Virtual walls of a map (stored on this PC); refreshed every 5 s and whenever `bump` changes. */
export function useWalls(mapId: string | null | undefined, bump = 0) {
  return useList<Wall>(mapId ? `/api/walls?map_id=${mapId}` : null, "walls", bump);
}

/** Waypoints of a map (stored on this PC); refreshed every 5 s and whenever `bump` changes. */
export function useRooms(mapId: string | null | undefined, bump = 0) {
  return useList<Room>(mapId ? `/api/rooms?map_id=${mapId}` : null, "rooms", bump);
}

export function useRoutes(mapId: string | null | undefined, bump = 0) {
  return useList<Route>(mapId ? `/api/routes?map_id=${mapId}` : null, "routes", bump);
}

function useList<T>(url: string | null, key: string, bump: number) {
  const [items, setItems] = useState<T[]>([]);
  useEffect(() => {
    if (!url) {
      setItems([]);
      return;
    }
    let gone = false;
    const load = () =>
      getJSON<Record<string, T[]>>(url)
        .then((d) => !gone && setItems(d[key] ?? []))
        .catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => {
      gone = true;
      clearInterval(t);
    };
  }, [url, key, bump]);
  return items;
}

/** "set by operator" -> "the position you set", "reached Lounge" -> "where it arrived (Lounge)" */
export function startLabel(source: string) {
  if (source === "set by operator") return "the robot position you set";
  if (source.startsWith("reached ")) return `where it arrived (${source.slice(8)})`;
  if (source.startsWith("robot")) return "the robot's live position";
  return source;
}

/** Describe how the console will route to a waypoint (text, plus a warning if the start is too tight or the way
 *  squeezes through a gap narrower than the robot); null = do not go (a message was shown). */
async function routeLine(name: string, planner: string, poseKnown: boolean, notify: (k: ToastKind, t: ToastInput) => void,
  onPlan?: (p: RoutePreview) => void): Promise<{ text: string; warning?: string } | null> {
  if (planner !== "console") {
    // the robot plans: the console only checks the map has a way the robot fits through (and marks the gap if not)
    const c = await getJSON<RouteCheck>(`/api/route-check?to=${encodeURIComponent(name)}`).catch(() => null);
    if (c?.walled) {
      notify("error", { title: `Can't go to ${name}`, reason: c.warning ?? "It is behind a virtual wall.", hint: "Move the waypoint, or change the virtual walls (Navigation → Virtual wall)." });
      return null;
    }
    if (c?.narrow) onPlan?.({ path: [], via: [], narrow: c.narrow });
    const wallNote = c?.walls
      ? `This map has ${c.walls} virtual wall${c.walls === 1 ? "" : "s"}. The robot plans its own route and doesn't know them: the console stops the trip if the robot's route or position reaches one. Console plans route around them (Settings → Route planning).`
      : "";
    return { text: "The robot plans the route itself (Settings → Planner).", warning: [c?.warning, wallNote].filter(Boolean).join(" ") || undefined };
  }
  try {
    const p = await getJSON<Plan>(`/api/plan?to=${encodeURIComponent(name)}`);
    onPlan?.(p);
    const n = p.via.length - 1;
    return {
      text: `Route planned by the console: ${p.length?.toFixed(1)} m, ${n} via-point${n === 1 ? "" : "s"}, starting from ${startLabel(p.start.source)}.`,
      warning: p.warning,
    };
  } catch (e) {
    if (poseKnown) {
      notify("error", errorToast(e, `No route to ${name}`));
      return null;
    }
    return { text: "Robot position unknown, so the robot plans the route itself. Set the robot position (Navigation) to use the console route." };
  }
}

/** The console server stopped answering: the page shows its last state, so nothing may be started from it. */
const SERVER_DOWN: ToastInput = {
  title: "The console server is not answering",
  reason: "The page shows the last state it received, so it can't start a trip now.",
  hint: "Start it again with Start-AgiBot-Console.bat - this page reconnects by itself.",
};

function notReady(failing: string[]): ToastInput {
  return {
    title: "Not ready to guide a visitor",
    reason: failing.length ? `These checks failed: ${failing.join("; ")}.` : "Another trip or tour is still running.",
    hint: failing.length ? "Fix them in order - the Readiness checklist (Reception) shows each one." : "Wait for it, or stop it with STOP NAVIGATION.",
  };
}

/** Go to a waypoint. onPlan shows the console's planned route on the map while the operator confirms. */
export function useGuide(onPlan?: (p: RoutePreview) => void) {
  const { state, offline, confirm, run, notify } = useApp();
  return useCallback(
    async (room: Room) => {
      if (!state) return;
      if (offline) return notify("error", SERVER_DOWN);
      if (!state.ready) {
        notify("warning", notReady(state.readiness.filter((r) => !r.ok).map((r) => r.text)));
        return;
      }
      const route = await routeLine(room.name, state.planner, !!state.pose, notify, onPlan);
      if (route === null) return;
      const ok = await confirm({
        title: `Guide the visitor to "${room.name}"?`,
        lines: [
          `The robot walks to ${room.x.toFixed(2)} m, ${room.y.toFixed(2)} m on ${state.working.name} and turns to ${deg(room.yaw ?? 0)}°.`,
          route.text,
          ...(route.warning ? [`⚠ ${route.warning}`] : []),
          "Obstacles: the robot's own controller avoids them with its LiDAR and cameras on every leg; the console only gives the via-points.",
          SPEED,
          CLEAR,
        ],
        ok: "Go",
        danger: true,
      });
      onPlan?.(null);
      if (ok) await run("navigate", { room: room.name });
    },
    [state, offline, confirm, run, notify, onPlan],
  );
}

export function useTour() {
  const { state, offline, confirm, run, notify } = useApp();
  return useCallback(
    async (route: Route) => {
      if (!state) return;
      if (offline) return notify("error", SERVER_DOWN);
      if (!state.ready) {
        notify("warning", notReady(state.readiness.filter((r) => !r.ok).map((r) => r.text)));
        return;
      }
      const first = await routeLine(route.stops[0]?.waypoint ?? "", state.planner, !!state.pose, notify);
      if (first === null) return;
      const ok = await confirm({
        title: `Start the tour "${route.name}"?`,
        lines: [
          `Stops in order: ${route.stops.map((s) => s.waypoint + (s.dwell ? ` (wait ${s.dwell} s)` : "")).join(" → ")}.`,
          `First leg - ${first.text}`,
          ...(first.warning ? [`⚠ ${first.warning}`] : []),
          "Each next leg is planned when the robot arrives.",
          SPEED,
          CLEAR,
        ],
        ok: "Start tour",
        danger: true,
      });
      if (ok) await run("tour", { route: route.name });
    },
    [state, offline, confirm, run, notify],
  );
}
