// AgiBot D1 EDU: types and a shared poller for the user's D1 server (relayed by the console at /api/d1/x/...).
// Motion goes through the D1 server's own interlock: the console's Teleop page arms, picks Follow/Teleop, stands the D1
// up and sends hold-to-drive commands (components/D1TeleopPanel.tsx); special actions stay in the D1's own panel.
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { getJSON, send } from "./api";
import { useApp } from "./context";

export type D1Motion = {
  online: boolean; state: string; requested: boolean; mode: string; selected_mode: string; selectable: boolean;
  robot_mode: number | null; command: number[]; error: string; special_action: string; teleop_active: boolean;
};
export type D1Health = {
  camera?: string; detector?: string; capabilities?: string; stale?: boolean; detection_stale?: boolean;
  detection_enabled?: boolean; current_count?: number; total_tracks?: number; frame_age_seconds?: number | null;
  current_by_class?: Record<string, number>; total_by_class?: Record<string, number>;
};
export type D1Target = {
  status: string; stale: boolean; suggestion: string; people: unknown[];
  target: { confidence: number; box: number[] } | null; motion?: D1Motion; motion_requested?: boolean;
};
export type D1Event = { id: string; tier: "red" | "orange" | "blue"; label: string; track_id: number; reason: string; time: string; confidence: number; review: string };
export type D1Events = { events: D1Event[]; tiers: Record<string, number>; pending: number; total: number };
export type D1Service = {
  running: boolean; pid: number | null; mode: string | null; started: number | null; exit_code: number | null; url: string;
  reachable: boolean; external: boolean; user_stopped: boolean; python: string; log: string[];
  defaults: { d1_mode: string; d1_imgsz: number; d1_source: string; d1_ssh: string };
};

type D1Ctx = {
  service: D1Service | null; health: D1Health | null; target: D1Target | null; events: D1Events | null;
  up: boolean; url: string; refresh: () => void;
};
const Ctx = createContext<D1Ctx | null>(null);

export function useD1() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useD1 outside D1Provider");
  return c;
}

/** Polls the D1 only while the D1 is the selected robot. */
export function D1Provider({ children }: { children: ReactNode }) {
  const { state } = useApp();
  const active = state?.robot === "d1";
  const [service, setService] = useState<D1Service | null>(null);
  const [health, setHealth] = useState<D1Health | null>(null);
  const [target, setTarget] = useState<D1Target | null>(null);
  const [events, setEvents] = useState<D1Events | null>(null);
  const tick = useRef(0);
  // One request per resource at a time, and never an older answer over a newer one: a call to a stopped
  // D1 server takes ~1-2 s to fail on Windows, so overlapping polls could otherwise land out of order.
  const pending = useRef<Record<string, boolean>>({});
  const sent = useRef<Record<string, number>>({});
  const shown = useRef<Record<string, number>>({});

  const load = useCallback(<T,>(key: string, path: string, set: (v: T | null) => void, force = false) => {
    if (pending.current[key] && !force) return Promise.resolve();
    pending.current[key] = true;
    const n = (sent.current[key] = (sent.current[key] ?? 0) + 1);
    const apply = (v: T | null) => {
      if (n <= (shown.current[key] ?? 0)) return;
      shown.current[key] = n;
      set(v);
    };
    return getJSON<T>(path)
      .then(apply, () => apply(null))
      .finally(() => {
        if (sent.current[key] === n) pending.current[key] = false;
      });
  }, []);

  const refresh = useCallback(() => {
    load<D1Service>("service", "/api/d1/service", setService, true);
  }, [load]);

  useEffect(() => {
    if (!active) return;
    const run = () => {
      tick.current += 1;
      const t = tick.current;
      load<D1Target>("target", "/api/d1/x/api/target", setTarget);
      if (t % 2 === 0) {
        load<D1Health>("health", "/api/d1/x/health", setHealth);
        load<D1Events>("events", "/api/d1/x/api/events", setEvents);
      }
      if (t % 4 === 1) load<D1Service>("service", "/api/d1/service", setService);
    };
    run();
    const id = setInterval(run, 500);
    return () => clearInterval(id);
  }, [active, load]);

  const up = !!service?.reachable || !!health;
  return (
    <Ctx.Provider value={{ service, health, target, events, up, url: state?.d1_url ?? "http://127.0.0.1:8080", refresh }}>
      {children}
    </Ctx.Provider>
  );
}

/** STOP for the D1: drops the dashboard's motion permission; the robot bridge then sends zero velocity. */
export function d1Stop() {
  return send("POST", "/api/d1/x/api/motion", { action: "stop" });
}

export const D1_MODES: { value: "full" | "follow" | "preview"; label: string; hint: string }[] = [
  { value: "full", label: "Detection + events", hint: "People/objects + the weapon model (models/best.pt) - python live_demo.py" },
  { value: "follow", label: "Person follow (fast)", hint: "Person-only, one model, lower latency for robot_follow.py - live_demo.py --follow" },
  { value: "preview", label: "Camera only (Teleop)", hint: "No YOLO - detect_web.py --preview-only, as in the Teleop instructions" },
];
