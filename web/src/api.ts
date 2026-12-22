// Types and calls for the console's local JSON API (x2console/server.py).

export type Readiness = { ok: boolean; text: string };
export type Trip = {
  room: string; x: number; y: number; task_id: string; started: number; state: string;
  ended: number | null; elapsed: number;
};
export type Reloc = {
  map_id: string; name: string; started: number; result: string | null; ended: number | null; elapsed: number;
  /** success seen as: "robot" (its task state says localized) or "slam" (its SLAM stopped for the search and runs again) */
  how?: string;
  /** "global" (the robot searched the whole map) or "pose" (Send to robot) */
  via?: string;
};
/** LiDAR at the robot's own pose estimate vs the working map: on = share of scan points on walls */
export type ScanMatch = { on: number; score: number; points: number; at: number; map_id: string };
export type Pose2 = { x: number; y: number; yaw: number };
export type RelocScan = {
  bridge: string; points: [number, number][]; scan_age: number | null; lidar_empty: boolean;
  slam: (Pose2 & { age: number }) | null; match: ScanMatch | null;
  /** where the robot was when this sweep arrived: its points belong there (the robot may have moved since) */
  scan_pose?: Pose2 | null;
};
export type MatchResult = Pose2 & { score: number; on: number; points: number };
/** saved: shown from this PC's copy (the robot's map service could not give it) */
/** crop: [u0, v0, u1, v1] of the full map when the view is cropped to the explored area (?fit=1) */
export type MapMeta = {
  w: number; h: number; res: number; ox: number; oy: number; name?: string; id?: string; saved?: boolean;
  crop?: [number, number, number, number]; full_w?: number; full_h?: number;
};
export type SavedMap = { id: string; name: string; source: string; saved_at: number | null };
export type Pose = [number, number, number];
export type Realtime = MapMeta & { robot: Pose | null; robot_m: [number, number] | null; path_len: number; at: number };
export type Camera = { id: number; name: string; age: number | null };
export type RobotPose = { x: number; y: number; yaw: number; source: string; at: number; map_id: string | null };
export type Via = [number, number, number];
/** the narrowest spot on a route: grid clearance to the nearest wall and the real gap width, metres */
export type Gap = { x: number; y: number; clearance: number; width: number };
export type Leg = { path: [number, number][]; via: Via[]; length: number | null; note?: string; narrow?: Gap | null };
export type Stop = { name: string; x: number; y: number; yaw: number; dwell: number };
export type Job = {
  kind: "trip" | "tour"; name: string; stops: Stop[]; stop_i: number; via_i: number; leg: Leg | null;
  state: "planning" | "running" | "paused" | "dwell" | "done" | "failed" | "cancelled"; message: string;
  started: number; ended: number | null; task_id: string | null; paused: boolean; mode: string; elapsed: number;
  reason?: string; hint?: string;
  /** a failed trip: the gap narrower than the robot on the way (the map marks it) */
  blocked_at?: Gap | null;
  /** a trip stopped at a virtual wall: which one, where, and how it was seen */
  wall_hit?: { name: string; x: number; y: number; how: "route" | "position"; topic?: string } | null;
};
/** warning: the robot stands too close to a wall or an unmapped area for its own planner (start_clearance metres) */
export type Plan = Leg & {
  ok: true; to: Room; start: RobotPose; snapped_start: boolean; snapped_goal: boolean; start_clearance?: number; warning?: string;
};
export type Route = { name: string; stops: { waypoint: string; dwell: number }[] };
/** robot plans: does the map have a way the robot fits through? (known = the console could check) */
export type RouteCheck = { ok: true; to: Room; known: boolean; narrow: Gap | null; closed: boolean; walled?: boolean; warning: string | null; walls?: number };

export type RobotId = "x2" | "d1";
export type ScreeningTier = "green" | "yellow" | "orange" | "red";
export type ScreeningAlert = {
  id: string; source: "d1" | "screening"; label: string; reason: string; confidence: number | null; time: number;
  acked: boolean; verdict: string | null; evidence: string;
};
export type ScreeningBrief = {
  on: boolean; status: string; alerts: ScreeningAlert[]; now: Partial<Record<ScreeningTier, number>>;
  recent: { id: string; tier: ScreeningTier; items: string[]; time: number }[];
};

export type State = {
  version: string;
  now: number;
  read_only: boolean;
  /** which robot addresses are in use, and which links reach the robot from this PC (ping, every 10 s) */
  link?: "lan" | "wifi" | "custom";
  links_up?: Partial<Record<"lan" | "wifi", boolean>>;
  /** this PC's Wi-Fi network (ssid null: not connected or unknown) and whether it has an address on the robot's hotspot */
  pc_wifi?: { ssid: string | null; on_robot_ap: boolean } | null;
  robot: RobotId;
  d1_url: string;
  /** visitor screening: red alerts still ringing (any robot selected), tiers in view now, the newest events */
  screening?: ScreeningBrief;
  api: { ok: boolean | null; error: string } & Explained;
  live: { status: string; error: string; channels: number } & Explained;
  mode: string;
  control: string;
  robot_state: string;
  battery: number | null;
  main_state: string;
  slam_state: string;
  loc_running: boolean | null;
  build_progress: number | null;
  /** id: the map the robot is localized on (its task flag, or its SLAM on the working map); how: "robot" | "slam" */
  localized: { id: string | null; name: string; how?: string | null; flag?: string | null; fit?: number | null; text?: string };
  working: { id: string | null; name: string };
  maps: { id: string; name: string }[];
  nav: { state: string; task: string };
  trip: Trip | null;
  reloc: Reloc | null;
  reloc_timeout: number;
  scan_match: ScanMatch | null;
  /** maps saved on this PC (copies of robot maps, and imported ones) */
  saved_maps: SavedMap[];
  /** the working map, or the last one the robot reported while its map service is down */
  last_working: string | null;
  readiness: Readiness[];
  ready: boolean;
  pose: RobotPose | null;
  pose_note: string;
  job: Job | null;
  planner: "console" | "robot";
  realtime: Realtime | null;
  bridge: {
    status: string; detail: string; robot_topics: number; cameras: Camera[];
    lidar: { points: number; frame: string; age: number } | null;
  };
  history: [number, number][];
};

export type Room = { name: string; x: number; y: number; yaw: number };
/** a virtual wall (on this PC, per map): a polyline in map metres the console's routes and trips don't cross */
export type Wall = { id: number; name: string; points: [number, number][] };
export type LiveOverlay = {
  live: boolean; meta?: MapMeta; robot?: Pose | null; path?: [number, number][]; points?: [number, number][];
};
export type Settings = {
  read_only: boolean; api_host: string; map_port: number; pnc_port: number; loc_state: string; mqtt: string;
  bridge_url: string; planner: "console" | "robot"; plan_inflate_m: number; plan_via_max_m: number;
  version: string; data_dir: string;
};

/** radians -> degrees in -180..180 */
export const deg = (r: number) => {
  let d = Math.round((r * 180) / Math.PI) % 360;
  if (d > 180) d -= 360;
  if (d <= -180) d += 360;
  return d;
};

/** Error from the console API, with the server's explanation (title / why / what to try). */
export class ApiError extends Error {
  title?: string;
  reason?: string;
  hint?: string;
  detail?: string;
  constructor(data: { error?: string; title?: string; reason?: string; hint?: string; detail?: string }, status?: number) {
    super(data.error || `HTTP ${status}`);
    this.title = data.title;
    this.reason = data.reason;
    this.hint = data.hint;
    this.detail = data.detail;
  }
}

async function handle(r: Response) {
  const data = await r.json().catch(() => ({}));
  if (!r.ok || data.ok === false) throw new ApiError(data, r.status);
  return data;
}

/** short: a few words for status labels when the cause is known (e.g. the X2 map service is off: robot license). */
export type Explained = { reason?: string; hint?: string; short?: string };

export function getJSON<T>(path: string): Promise<T> {
  return fetch(path, { cache: "no-store" }).then(handle) as Promise<T>;
}

/** POST/DELETE to the console. confirm=true only after the operator confirmed a dialog. */
export function send(method: "POST" | "DELETE", path: string, body?: unknown, confirm = false) {
  return fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-X2-Console": "1",
      ...(confirm ? { "X-X2-Confirm": "yes" } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).then(handle) as Promise<{ ok: true; message: string; [k: string]: unknown }>;
}

export const command = (action: string, body: object = {}) => send("POST", `/api/cmd/${action}`, body, true);

/** POST a recording (the audio file's bytes, e.g. webm/opus from MediaRecorder) to the console. */
export function upload(path: string, data: Blob) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": data.type || "application/octet-stream", "X-X2-Console": "1" },
    body: data,
  }).then(handle) as Promise<{ ok: true; message: string; [k: string]: unknown }>;
}

// AimDK map convention: u = ox + x*res, v = oy - y*res (pixels down, metres up)
export const pxToM = (u: number, v: number, m: MapMeta): [number, number] => [(u - m.ox) / m.res, (m.oy - v) / m.res];
export const mToPx = (x: number, y: number, m: MapMeta): [number, number] => [m.ox + x * m.res, m.oy - y * m.res];
