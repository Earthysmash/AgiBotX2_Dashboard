/** The X2 On-Prem server's API (onprem/server.py). */

export type Pose = [number, number, number];

export type Bridge = {
  url: string; status: string; detail: string; topics: number; lidar_topic: string;
  lidar_hz: number; odom_hz: number; errors: Record<string, string>; connects: number; last_drop: string;
};

export type MappingState = {
  name: string; sweeps: number; added: number; matched: number; weak: number; matched_share: number | null;
  path_m: number; score: number | null; inliers: number | null; recorded: number; changed: number | null;
};

export type LocateResult = {
  state: "waiting for a sweep" | "searching" | "done"; found?: boolean; confident?: boolean; pose?: Pose;
  score?: number; inliers?: number; runner_up?: number; seconds?: number; reason?: string;
};

export type LocalizingState = {
  map: string; status: "not placed" | "checking" | "tracking" | "uncertain" | "lost"; score: number | null;
  inliers: number | null; changed: number | null; pose: Pose | null; placing: boolean; locate: LocateResult | null;
};

export type SavedMap = { name: string; saved: string | null; size_m: [number, number] | null; built: string | null };
export type Session = { name: string; sweeps: number; started?: string; ended?: string; lidar_topic?: string };
export type Job = { session: string; map: string; state: "running" | "done" | "failed"; done: number; total: number; error?: string };

export type State = {
  version: string;
  bridge: Bridge;
  frames: string;
  sensor_h: number | null;
  mode: "idle" | "mapping" | "localizing";
  name: string | null;
  counters: { sweeps: number; no_odometry: number; no_odometry_recent: number; replayed: number; dropped: number; ms: number; last_error: string };
  sweep_age: number | null;
  clock_note: string;
  map_key: string | null;
  jobs: Job[];
  mapping?: MappingState;
  localizing?: LocalizingState;
  maps: SavedMap[];
  sessions: Session[];
};

export type View = {
  pose: Pose | null;
  status: string;
  frame: "map" | "robot";
  path: Pose[];
  scan: [number, number][];
};

export type MapMeta = { key: string; res: number; ox: number; oy: number; w: number; h: number };

export class ApiError extends Error {}

export async function getJSON<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new ApiError(await reason(r));
  return r.json() as Promise<T>;
}

export async function post<T = Record<string, unknown>>(path: string, body: object = {}): Promise<T> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new ApiError(await reason(r));
  return r.json() as Promise<T>;
}

async function reason(r: Response) {
  try {
    const d = await r.json();
    return typeof d.detail === "string" ? d.detail : r.statusText;
  } catch {
    return r.statusText || `HTTP ${r.status}`;
  }
}

/** The current map picture and where it sits (headers of /api/map.png). */
export async function fetchMap(): Promise<{ bitmap: ImageBitmap; meta: MapMeta } | null> {
  const r = await fetch("/api/map.png", { cache: "no-store" });
  if (!r.ok) return null;
  const n = (k: string) => parseFloat(r.headers.get(k) ?? "NaN");
  const meta: MapMeta = {
    key: r.headers.get("X-Map-Key") ?? "", res: n("X-Map-Res"), ox: n("X-Map-Origin-X"), oy: n("X-Map-Origin-Y"),
    w: n("X-Map-Width"), h: n("X-Map-Height"),
  };
  return { bitmap: await createImageBitmap(await r.blob()), meta };
}
