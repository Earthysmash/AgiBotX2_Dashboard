import { Maximize2, Minus, Plus } from "lucide-react";
import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { getJSON, mToPx, pxToM, type Gap, type LiveOverlay, type MapMeta, type Pose, type Room, type Via, type Wall } from "../api";
import { useApp } from "../context";
import { cx } from "../util";

/** Where the operator pressed on the map; yaw is set by dragging (null = just a click). */
export type PoseInput = { u: number; v: number; x: number; y: number; yaw: number | null };
export type RoutePreview = { path: [number, number][]; via: Via[]; narrow?: Gap | null } | null;

type Props = {
  /** a saved map id, "live" for the robot's map while mapping, or null */
  source: string | null;
  rooms?: Room[];
  target?: string | null;
  /** pose input: press = position, drag = heading */
  picking?: boolean;
  onPose?: (p: PoseInput) => void;
  pending?: { u: number; v: number; yaw: number | null } | null;
  /** route preview in metres (from /api/plan) */
  preview?: RoutePreview;
  maxH?: string;
  empty?: ReactNode;
  footer?: (meta: MapMeta) => ReactNode;
  /** LiDAR scan (level body frame, metres) drawn as red dots at a pose: the robot's estimate or the operator's. from:
   *  where the robot was when the sweep came - the dots go there, the arrow stays at x / y / yaw */
  scan?: { x: number; y: number; yaw: number; points: [number, number][]; manual?: boolean; from?: { x: number; y: number; yaw: number } } | null;
  /** virtual walls to draw; left out = this saved map's walls are fetched */
  walls?: Wall[];
  /** drawing a virtual wall: its corners so far (metres). A click adds a corner (onAdd), a straight line follows the
   *  mouse from the last one; Shift keeps it to 15° steps. */
  draw?: { points: [number, number][]; onAdd: (x: number, y: number) => void } | null;
};

export const COLORS = {
  room: "#EE46BC", target: "#F79009", robot: "#465FFF", path: "#FD853A", points: "#F04438", origin: "#12B76A",
  route: "#0BA5EC", estimate: "#465FFF", scan: "#E11D48", manual: "#F79009", gap: "#D92D20", wall: "#B42318",
};

function Arrow({ u, v, yaw, len, color, width }: { u: number; v: number; yaw: number; len: number; color: string; width: number }) {
  const x2 = u + Math.cos(yaw) * len;
  const y2 = v - Math.sin(yaw) * len;
  const head = len * 0.35;
  const a1 = yaw + Math.PI - 0.45;
  const a2 = yaw + Math.PI + 0.45;
  return (
    <g stroke={color} strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" fill="none">
      <line x1={u} y1={v} x2={x2} y2={y2} />
      <polyline points={`${x2 + Math.cos(a1) * head},${y2 - Math.sin(a1) * head} ${x2},${y2} ${x2 + Math.cos(a2) * head},${y2 - Math.sin(a2) * head}`} />
    </g>
  );
}

/** Robot map (saved or live) with waypoints, robot pose, routes and path. Press-and-drag gives a pose with heading. */
export function MapView({ source, rooms = [], target, picking = false, onPose, pending, preview, maxH = "62vh", empty, footer, scan, walls, draw }: Props) {
  const { state, dark } = useApp();
  const theme = dark ? "dark" : "light";
  const [meta, setMeta] = useState<MapMeta | null>(null);
  const [err, setErr] = useState("");
  const [live, setLive] = useState<LiveOverlay | null>(null);
  const [zoom, setZoom] = useState(1);
  const [baseW, setBaseW] = useState(0);
  const [retry, setRetry] = useState(0);
  const [drag, setDrag] = useState<{ u: number; v: number; yaw: number | null; cx: number; cy: number } | null>(null);
  const img = useRef<HTMLImageElement>(null);
  const press = useRef<{ cx: number; cy: number } | null>(null);       // drawing: where the button went down
  const [hover, setHover] = useState<{ u: number; v: number } | null>(null);   // drawing: the mouse, for the live line
  const [ownWalls, setOwnWalls] = useState<Wall[]>([]);
  const rtAt = state?.realtime?.at ?? 0;
  const hasRealtime = !!state?.realtime;
  // the map fills the card: measure the space it has (the image itself is only a few hundred pixels)
  const [frame, setFrame] = useState<HTMLDivElement | null>(null);
  const [frameW, setFrameW] = useState(0);
  useEffect(() => {
    if (!frame) return;
    const ro = new ResizeObserver(() => setFrameW(frame.clientWidth));
    ro.observe(frame);
    setFrameW(frame.clientWidth);
    return () => ro.disconnect();
  }, [frame]);

  useEffect(() => setZoom(1), [source]);
  // this map's virtual walls, unless the page passes them (it does while editing)
  useEffect(() => {
    if (walls !== undefined || !source || source === "live") {
      setOwnWalls([]);
      return;
    }
    let gone = false;
    const load = () => getJSON<{ walls: Wall[] }>(`/api/walls?map_id=${source}`).then((d) => !gone && setOwnWalls(d.walls ?? [])).catch(() => {});
    load();
    const t = setInterval(load, 10000);
    return () => {
      gone = true;
      clearInterval(t);
    };
  }, [source, walls === undefined]);
  useEffect(() => {
    if (!draw) setHover(null);
  }, [draw]);
  // another map (or the live one while mapping): an error about the previous map no longer applies. Not on each retry
  // below, so a map that stays unavailable doesn't flicker between the error and the loading placeholder.
  useEffect(() => setErr(""), [source]);
  useEffect(() => {
    if (!source || source === "live") {
      setMeta(null);
      return;
    }
    let gone = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    getJSON<MapMeta>(`/api/maps/${source}/meta?fit=1`)
      .then((m) => {
        if (gone) return;
        setMeta(m);
        setErr("");
      })
      .catch((e) => {
        if (gone) return;
        setErr(e.message);
        timer = setTimeout(() => setRetry((r) => r + 1), 4000); // robot busy or console restarting: try again
      });
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [source, retry]);

  // live overlay: the live map itself, or the robot marker on a saved map (only while the robot sends it)
  useEffect(() => {
    if (source !== "live" && !hasRealtime) {
      setLive(null);
      return;
    }
    getJSON<LiveOverlay>("/api/live/overlay").then(setLive).catch(() => setLive(null));
  }, [source, rtAt, hasRealtime]);

  const isLive = source === "live";
  const m: MapMeta | null = isLive ? (live?.live ? live.meta ?? null : null) : meta;
  const src = !m ? "" : isLive ? `/api/live/image?theme=${theme}&t=${Math.round(rtAt)}` : `/api/maps/${source}/image?theme=${theme}&fit=1`;

  if (!source || (isLive && !m)) {
    return <div className="map-canvas flex min-h-[260px] items-center justify-center rounded-xl">{empty}</div>;
  }
  if (err) {
    return (
      <div className="map-canvas flex min-h-[260px] items-center justify-center rounded-xl p-6 text-center text-sm text-gray-500 dark:text-gray-400">
        Map not available: {err}
      </div>
    );
  }
  if (!m) {
    return <div className="map-canvas min-h-[260px] animate-pulse rounded-xl" />;
  }

  // robot pose: on the live map directly; on a saved map converted via metres
  let robot: Pose | null = null;
  if (live?.live && live.robot && live.meta) {
    if (isLive) robot = live.robot;
    else {
      const [x, y] = pxToM(live.robot[0], live.robot[1], live.meta);
      const [u, v] = mToPx(x, y, m);
      robot = [u, v, live.robot[2]];
    }
  }
  const onWorking = !isLive && source === state?.working.id;
  const est = onWorking && !robot && state?.pose ? state.pose : null;
  const job = onWorking && state?.job && !state.job.ended ? state.job : null;
  const jobLeg = job?.leg && job.leg.via.length ? job.leg : null;
  const failed = onWorking && state?.job?.ended && state.job.state === "failed" ? state.job : null;
  // gaps narrower than the robot: on the previewed route, on the leg being walked, where a failed trip got stuck
  const gaps = [preview?.narrow, jobLeg?.narrow, failed?.blocked_at].filter((g, i, all): g is Gap =>
    !!g && all.findIndex((o) => o && Math.hypot(o.x - g.x, o.y - g.y) < 0.3) === i);
  const wallList = walls ?? ownWalls;
  const wallHit = failed?.wall_hit ?? null;

  const s = Math.max(m.w, m.h) / 600;
  const r = 5 * s;
  const sw = 2 * s;
  const fs = 13 * s;
  const px = (x: number, y: number) => mToPx(x, y, m);
  const line = (pts: [number, number][]) =>
    pts
      .map(([x, y]) => px(x, y))
      .map(([u, v]) => `${u.toFixed(1)},${v.toFixed(1)}`)
      .join(" ");

  const toMap = (e: PointerEvent<HTMLImageElement>) => {
    const b = e.currentTarget.getBoundingClientRect();
    return { u: ((e.clientX - b.left) / b.width) * m.w, v: ((e.clientY - b.top) / b.height) * m.h };
  };
  // drawing: snap the point to 15° steps from the last corner while Shift is held
  const snap = (p: { u: number; v: number }, shift: boolean) => {
    const last = draw?.points.length ? px(...draw.points[draw.points.length - 1]) : null;
    if (!shift || !last) return p;
    const d = Math.hypot(p.u - last[0], p.v - last[1]);
    const a = Math.round(Math.atan2(p.v - last[1], p.u - last[0]) / (Math.PI / 12)) * (Math.PI / 12);
    return { u: last[0] + Math.cos(a) * d, v: last[1] + Math.sin(a) * d };
  };
  const down = (e: PointerEvent<HTMLImageElement>) => {
    if (draw) {
      if (e.button === 0) press.current = { cx: e.clientX, cy: e.clientY };
      return;
    }
    if (!picking || !onPose || e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = toMap(e);
    setDrag({ ...p, yaw: null, cx: e.clientX, cy: e.clientY });
  };
  const move = (e: PointerEvent<HTMLImageElement>) => {
    if (draw) {
      setHover(snap(toMap(e), e.shiftKey));
      return;
    }
    if (!drag) return;
    if (Math.hypot(e.clientX - drag.cx, e.clientY - drag.cy) < 8) return setDrag({ ...drag, yaw: null });
    const p = toMap(e);
    setDrag({ ...drag, yaw: Math.atan2(-(p.v - drag.v), p.u - drag.u) });
  };
  const up = (e: PointerEvent<HTMLImageElement>) => {
    if (draw) {
      const p0 = press.current;
      press.current = null;
      if (!p0 || Math.hypot(e.clientX - p0.cx, e.clientY - p0.cy) > 6) return;      // a drag, not a click
      const p = snap(toMap(e), e.shiftKey);
      const [x, y] = pxToM(p.u, p.v, m);
      draw.onAdd(Math.round(x * 1000) / 1000, Math.round(y * 1000) / 1000);
      return;
    }
    if (!drag || !onPose) return;
    const [x, y] = pxToM(drag.u, drag.v, m);
    onPose({ u: drag.u, v: drag.v, x, y, yaw: drag.yaw });
    setDrag(null);
  };
  const ghost = drag ?? pending ?? null;

  const maxHpx = maxH.endsWith("vh") ? (parseFloat(maxH) * window.innerHeight) / 100 : parseFloat(maxH) || 500;
  const fitW = frameW > 0 ? Math.max(120, Math.min(frameW - 24, maxHpx * (m.w / m.h))) : 0;   // p-3 = 12 px each side
  const zoomed = zoom > 1 && (fitW > 0 || baseW > 0);
  return (
    <div>
      <div ref={setFrame} className="map-canvas relative overflow-auto rounded-xl custom-scrollbar" style={{ maxHeight: `calc(${maxH} + 24px)` }}>
        <div className={cx("flex p-3", zoomed ? "w-max" : "justify-center")}>
          <div className="relative inline-block shrink-0">
            <img
              ref={img}
              src={src}
              alt="Robot map"
              draggable={false}
              onLoad={(e) => zoom === 1 && setBaseW(e.currentTarget.clientWidth)}
              onPointerDown={down}
              onPointerMove={move}
              onPointerUp={up}
              onPointerCancel={() => setDrag(null)}
              onPointerLeave={() => setHover(null)}
              className={cx("block h-auto touch-none select-none rounded-md", (picking || draw) && "cursor-crosshair")}
              style={
                zoomed
                  ? { width: (fitW || baseW) * zoom, maxWidth: "none" }
                  : fitW
                    ? { width: fitW, maxWidth: "none" }
                    : { maxHeight: maxH, maxWidth: "100%" }
              }
            />
            <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 ${m.w} ${m.h}`} preserveAspectRatio="none">
              {isLive && live?.path && live.path.length > 1 && (
                <polyline points={live.path.map(([u, v]) => `${u.toFixed(1)},${v.toFixed(1)}`).join(" ")} fill="none" stroke={COLORS.path} strokeWidth={sw} strokeLinejoin="round" />
              )}
              {isLive && live?.points?.map(([u, v], i) => <rect key={i} x={u - sw} y={v - sw} width={2 * sw} height={2 * sw} fill={COLORS.points} />)}
              <circle cx={m.ox} cy={m.oy} r={r} fill="none" stroke={COLORS.origin} strokeWidth={sw} />

              {/* planned route: the preview, or the leg the robot is on */}
              {[preview, jobLeg].map((leg, k) =>
                leg && leg.path.length > 1 ? (
                  <polyline key={k} points={line(leg.path)} fill="none" stroke={COLORS.route} strokeWidth={sw * 1.4} strokeDasharray={`${sw * 3} ${sw * 2}`} strokeLinejoin="round" opacity={0.9} />
                ) : null,
              )}
              {[preview, jobLeg].map((leg, k) =>
                leg?.via.slice(0, -1).map(([x, y], i) => {
                  const [u, v] = px(x, y);
                  const current = k === 1 && job?.via_i === i;
                  return <circle key={`${k}-${i}`} cx={u} cy={v} r={r * (current ? 1.3 : 0.9)} fill={current ? COLORS.route : "white"} stroke={COLORS.route} strokeWidth={sw} />;
                }),
              )}

              {/* virtual walls (kept on this PC) */}
              {wallList.map((w) => {
                const pts = w.points.map(([x, y]) => px(x, y));
                const line = pts.map(([u, v]) => `${u.toFixed(1)},${v.toFixed(1)}`).join(" ");
                return (
                  <g key={`wall-${w.id}`}>
                    <polyline points={line} fill="none" stroke={COLORS.wall} strokeWidth={sw * 4} strokeLinecap="round" strokeLinejoin="round" opacity={0.16} />
                    <polyline points={line} fill="none" stroke={COLORS.wall} strokeWidth={sw * 1.4} strokeLinecap="round" strokeLinejoin="round" />
                    <text x={pts[0][0] + r * 1.4} y={pts[0][1] - r * 1.4} fontSize={fs * 0.9} fontWeight={600} fill={COLORS.wall} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.1} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                      {w.name}
                    </text>
                  </g>
                );
              })}
              {/* the wall being drawn: its corners, and a straight line from the last corner to the mouse */}
              {draw && draw.points.length > 0 && (() => {
                const pts = draw.points.map(([x, y]) => px(x, y));
                const last = pts[pts.length - 1];
                const lenM = hover ? Math.hypot(hover.u - last[0], hover.v - last[1]) / m.res : 0;
                return (
                  <g>
                    {pts.length > 1 && (
                      <polyline points={pts.map(([u, v]) => `${u.toFixed(1)},${v.toFixed(1)}`).join(" ")} fill="none" stroke={COLORS.manual} strokeWidth={sw * 1.4} strokeLinecap="round" strokeLinejoin="round" />
                    )}
                    {hover && <line x1={last[0]} y1={last[1]} x2={hover.u} y2={hover.v} stroke={COLORS.manual} strokeWidth={sw * 1.2} strokeDasharray={`${sw * 2.5} ${sw * 1.5}`} />}
                    {pts.map(([u, v], i) => <circle key={i} cx={u} cy={v} r={r * 0.9} fill="white" stroke={COLORS.manual} strokeWidth={sw} />)}
                    {hover && (
                      <text x={hover.u + r * 1.6} y={hover.v - r * 1.2} fontSize={fs * 0.9} fontWeight={600} fill={COLORS.manual} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.1} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                        {`${lenM.toFixed(2)} m`}
                      </text>
                    )}
                  </g>
                );
              })()}
              {draw && hover && <circle cx={hover.u} cy={hover.v} r={r * 0.7} fill={COLORS.manual} opacity={0.8} />}
              {/* where a trip was stopped at a virtual wall */}
              {wallHit && (() => {
                const [u, v] = px(wallHit.x, wallHit.y);
                return (
                  <g>
                    <circle cx={u} cy={v} r={r * 3.4} fill={COLORS.wall} opacity={0.14} />
                    <circle cx={u} cy={v} r={r * 2.2} fill="none" stroke={COLORS.wall} strokeWidth={sw * 1.3} />
                    <text x={u + r * 3} y={v + r * 4.4} fontSize={fs} fontWeight={600} fill={COLORS.wall} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.2} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                      {`stopped: ${wallHit.name}`}
                    </text>
                  </g>
                );
              })()}

              {gaps.map((g) => {
                const [u, v] = px(g.x, g.y);
                return (
                  <g key={`gap-${g.x}-${g.y}`}>
                    <circle cx={u} cy={v} r={r * 3.4} fill={COLORS.gap} opacity={0.14} />
                    <circle cx={u} cy={v} r={r * 2.2} fill="none" stroke={COLORS.gap} strokeWidth={sw * 1.3} />
                    <text x={u + r * 3} y={v + r * 4.4} fontSize={fs} fontWeight={600} fill={COLORS.gap} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.2} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                      {`gap ${g.width.toFixed(2)} m`}
                    </text>
                  </g>
                );
              })}

              {rooms.map((room) => {
                const [u, v] = px(room.x, room.y);
                const hl = !!target && room.name === target;
                const c = hl ? COLORS.target : COLORS.room;
                return (
                  <g key={room.name}>
                    {hl && <circle cx={u} cy={v} r={r * 3} fill={c} opacity={0.18} />}
                    <Arrow u={u} v={v} yaw={room.yaw ?? 0} len={r * 3.4} color={c} width={sw} />
                    <circle cx={u} cy={v} r={r * (hl ? 1.6 : 1.25)} fill={c} stroke="white" strokeWidth={sw * 0.6} />
                    <text x={u + r * 1.9} y={v - r * 1.2} fontSize={fs} fontWeight={600} fill={c} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.2} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                      {room.name}
                    </text>
                  </g>
                );
              })}

              {est &&
                (() => {
                  const [u, v] = px(est.x, est.y);
                  return (
                    <g opacity={0.95}>
                      <circle cx={u} cy={v} r={r * 3} fill={COLORS.estimate} opacity={0.1} />
                      <Arrow u={u} v={v} yaw={est.yaw} len={r * 4} color={COLORS.estimate} width={sw * 1.3} />
                      {est.source?.startsWith("robot") ? (
                        <circle cx={u} cy={v} r={r * 1.5} fill={COLORS.robot} stroke="white" strokeWidth={sw} />
                      ) : (
                        <circle cx={u} cy={v} r={r * 1.4} fill="white" stroke={COLORS.estimate} strokeWidth={sw * 1.3} strokeDasharray={`${sw * 1.5} ${sw}`} />
                      )}
                      <text x={u + r * 2.2} y={v + r * 3.4} fontSize={fs} fontWeight={700} fill={COLORS.robot} stroke={dark ? "#0C111D" : "white"} strokeWidth={sw * 1.2} paintOrder="stroke" fontFamily="Outfit, sans-serif">
                        Robot
                      </text>
                    </g>
                  );
                })()}
              {robot && (
                <g>
                  <circle cx={robot[0]} cy={robot[1]} r={r * 3.2} fill={COLORS.robot} opacity={0.16} />
                  <Arrow u={robot[0]} v={robot[1]} yaw={robot[2]} len={r * 4} color={COLORS.robot} width={sw * 1.5} />
                  <circle cx={robot[0]} cy={robot[1]} r={r * 1.5} fill={COLORS.robot} stroke="white" strokeWidth={sw} />
                </g>
              )}
              {scan &&
                (() => {
                  const at = scan.from ?? scan;
                  const c = Math.cos(at.yaw);
                  const sn = Math.sin(at.yaw);
                  const [pu, pv] = px(scan.x, scan.y);
                  const mark = scan.manual ? COLORS.manual : COLORS.estimate;
                  return (
                    <g>
                      {scan.points.map(([bx, by], i) => {
                        const [u, v] = px(at.x + c * bx - sn * by, at.y + sn * bx + c * by);
                        return <circle key={i} cx={u} cy={v} r={sw * 0.9} fill={COLORS.scan} opacity={0.85} />;
                      })}
                      <circle cx={pu} cy={pv} r={r * 2.6} fill={mark} opacity={0.15} />
                      <Arrow u={pu} v={pv} yaw={scan.yaw} len={r * 4.2} color={mark} width={sw * 1.4} />
                      <circle cx={pu} cy={pv} r={r * 1.3} fill={mark} stroke="white" strokeWidth={sw} />
                    </g>
                  );
                })()}
              {ghost && (
                <g>
                  <circle cx={ghost.u} cy={ghost.v} r={r * 1.8} fill="none" stroke={COLORS.target} strokeWidth={sw} strokeDasharray={`${sw * 2}`} />
                  {ghost.yaw !== null && <Arrow u={ghost.u} v={ghost.v} yaw={ghost.yaw} len={r * 5} color={COLORS.target} width={sw * 1.4} />}
                </g>
              )}
            </svg>
          </div>
        </div>
        {m.saved && (
          <span className="pointer-events-none absolute left-3 top-3 rounded-full bg-gray-900/80 px-3 py-1 text-theme-xs font-medium text-white">
            Copy saved on this PC
          </span>
        )}
        <div className="absolute right-3 top-3 flex flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <button type="button" title="Zoom in" className="flex h-8 w-8 items-center justify-center text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => setZoom((z) => Math.min(4, z * 1.5))}>
            <Plus className="h-4 w-4" />
          </button>
          <button type="button" title="Zoom out" className="flex h-8 w-8 items-center justify-center border-t border-gray-200 text-gray-500 hover:bg-gray-100 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => setZoom((z) => Math.max(1, z / 1.5))}>
            <Minus className="h-4 w-4" />
          </button>
          <button type="button" title="Fit" className="flex h-8 w-8 items-center justify-center border-t border-gray-200 text-gray-500 hover:bg-gray-100 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => setZoom(1)}>
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>
        {picking && (
          <div className="pointer-events-none sticky bottom-3 left-0 flex justify-center">
            <span className="rounded-full bg-gray-900/85 px-4 py-1.5 text-theme-xs font-medium text-white shadow-theme-md">
              Press the spot · drag towards the heading · release
            </span>
          </div>
        )}
      </div>
      {onWorking && (
        <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
          {est
            ? `Robot: x ${est.x.toFixed(2)} m · y ${est.y.toFixed(2)} m · facing ${Math.round((est.yaw * 180) / Math.PI)}° · ${
                est.source?.startsWith("robot") ? "live from the robot" : est.source
              }${state ? ` · ${Math.max(0, state.now - est.at).toFixed(1)} s ago` : ""}`
            : "Robot position unknown - Relocalize (Mapping), or set it on the map (Navigation)."}
        </p>
      )}
      {footer?.(m)}
    </div>
  );
}

export function Legend({ items }: { items: { color: string; label: string; ring?: boolean }[] }) {
  return (
    <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
      {items.map((it) => (
        <span key={it.label} className="flex items-center gap-2 text-theme-xs text-gray-500 dark:text-gray-400">
          <span className="h-2.5 w-2.5 rounded-full" style={it.ring ? { border: `2px solid ${it.color}` } : { background: it.color }} />
          {it.label}
        </span>
      ))}
    </div>
  );
}

export const LEGEND = {
  robot: { color: COLORS.robot, label: "Robot" },
  estimate: { color: COLORS.estimate, label: "Robot (estimated)", ring: true },
  room: { color: COLORS.room, label: "Waypoints" },
  target: { color: COLORS.target, label: "Current goal" },
  route: { color: COLORS.route, label: "Planned route" },
  path: { color: COLORS.path, label: "Path walked" },
  points: { color: COLORS.points, label: "Obstacles" },
  origin: { color: COLORS.origin, label: "Map origin", ring: true },
  scan: { color: COLORS.scan, label: "LiDAR now" },
  manual: { color: COLORS.manual, label: "Your alignment" },
};
