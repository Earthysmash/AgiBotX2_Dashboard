import { LocateFixed, Maximize2, Minus, Plus } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from "react";
import { fetchMap, getJSON, type MapMeta, type Pose, type View } from "../api";
import { useApp } from "../context";
import { cx } from "../util";

export const COLORS = { robot: "#465FFF", path: "#FD853A", scan: "#E11D48", moving: "#F79009", manual: "#F79009", warn: "#F79009", lost: "#F04438", plan: "#0BA5EC", waypoint: "#EE46BC" };

type Props = {
  /** press = where the robot stands, drag = where it faces */
  picking?: boolean;
  onPose?: (p: Pose) => void;
  height?: string;
  label?: ReactNode;
  legend?: boolean;
};

/** the AgiBot Console's map colours (x2console/mapview.py): brand-blue walls, white / dark free space, unexplored
 *  transparent so the dot grid shows through */
export const WALL = { light: "#465FFF", dark: "#7592FF" };

/** gray value of the map picture (free 254, unknown 205, walls 0) -> colour, as the AgiBot Console draws maps */
function palette(dark: boolean) {
  const free = dark ? [29, 41, 57] : [255, 255, 255];
  const wall = dark ? [117, 146, 255] : [70, 95, 255];
  const lut = new Uint8ClampedArray(256 * 4);
  for (let v = 0; v < 256; v++) {
    let c = free;
    let a = 0;
    if (v >= 205) {
      a = Math.min(1, (v - 205) / 45);
    } else {
      c = wall;
      a = Math.min(1, ((205 - v) / 205) * 1.4);
    }
    lut.set([c[0], c[1], c[2], Math.round(a * 255)], v * 4);
  }
  return lut;
}

function recolor(bitmap: ImageBitmap, dark: boolean) {
  const c = document.createElement("canvas");
  c.width = bitmap.width;
  c.height = bitmap.height;
  const g = c.getContext("2d")!;
  g.drawImage(bitmap, 0, 0);
  const img = g.getImageData(0, 0, c.width, c.height);
  const d = img.data;
  const lut = palette(dark);
  for (let i = 0; i < d.length; i += 4) {
    const k = d[i] * 4;
    d[i] = lut[k];
    d[i + 1] = lut[k + 1];
    d[i + 2] = lut[k + 2];
    d[i + 3] = lut[k + 3];
  }
  g.putImageData(img, 0, 0);
  return c;
}

const statusColor = (s: string) =>
  ({ tracking: COLORS.robot, mapping: COLORS.robot, idle: COLORS.robot, checking: COLORS.warn, uncertain: COLORS.warn, lost: COLORS.lost })[s] ?? COLORS.robot;

export function MapCanvas({ picking = false, onPose, height = "62vh", label, legend = true }: Props) {
  const { state, dark } = useApp();
  const box = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const view = useRef<View | null>(null);
  const raw = useRef<{ bitmap: ImageBitmap; meta: MapMeta } | null>(null);
  const map = useRef<{ img: HTMLCanvasElement; meta: MapMeta } | null>(null);
  const cam = useRef({ x: 0, y: 0, scale: 40 });
  const keyRef = useRef<string | null>(null);
  const busy = useRef(false);
  const fetchedAt = useRef(0);
  const shownMap = useRef<string | null>(null);
  const drag = useRef<{ mode: "pan" | "place"; last: [number, number]; start?: [number, number] } | null>(null);
  const ghost = useRef<Pose | null>(null);
  const [follow, setFollow] = useState(true);
  const followRef = useRef(true);
  const darkRef = useRef(dark);
  const [chip, setChip] = useState<string>("");

  useEffect(() => {
    followRef.current = follow;
  }, [follow]);
  keyRef.current = state?.map_key ?? null;
  const mode = state?.mode;

  // re-colour the map for the theme
  useEffect(() => {
    darkRef.current = dark;
    if (raw.current) map.current = { img: recolor(raw.current.bitmap, dark), meta: raw.current.meta };
  }, [dark]);

  const size = () => {
    const r = box.current?.getBoundingClientRect();
    return [r?.width ?? 0, r?.height ?? 0] as const;
  };
  const toWorld = (px: number, py: number): [number, number] => {
    const [w, h] = size();
    const c = cam.current;
    return [c.x + (px - w / 2) / c.scale, c.y - (py - h / 2) / c.scale];
  };
  const fit = useCallback(() => {
    const [w, h] = size();
    const m = map.current?.meta;
    if (m && w && h) {
      const mw = m.w * m.res;
      const mh = m.h * m.res;
      cam.current = { x: m.ox + mw / 2, y: m.oy + mh / 2, scale: Math.max(2, Math.min(300, 0.92 * Math.min(w / mw, h / mh))) };
    } else {
      const p = view.current?.pose;
      cam.current = { x: p ? p[0] : 0, y: p ? p[1] : 0, scale: 40 };
    }
  }, []);

  // the robot, its path and the newest sweep
  useEffect(() => {
    let gone = false;
    const load = () =>
      getJSON<View>("/api/view")
        .then((v) => {
          if (gone) return;
          view.current = v;
        })
        .catch(() => {});
    load();
    const t = setInterval(load, 300);
    return () => {
      gone = true;
      clearInterval(t);
    };
  }, []);

  // the map picture: fetched again when it changes (at most about once a second)
  useEffect(() => {
    const t = setInterval(async () => {
      const key = keyRef.current;
      if (!key) {
        raw.current = map.current = null;
        shownMap.current = null;
        return;
      }
      if (busy.current || map.current?.meta.key === key || Date.now() - fetchedAt.current < 900) return;
      busy.current = true;
      try {
        const got = await fetchMap();
        if (got) {
          raw.current = got;
          map.current = { img: recolor(got.bitmap, darkRef.current), meta: got.meta };
          const id = got.meta.key.split(":")[0];
          if (shownMap.current !== id) {          // another map than before: show all of it
            shownMap.current = id;
            if (mode === "localizing") {
              setFollow(false);
              fit();
            }
          }
        }
      } catch {
        /* next round */
      }
      busy.current = false;
      fetchedAt.current = Date.now();
    }, 400);
    return () => clearInterval(t);
  }, [fit, mode]);

  // drawing
  useEffect(() => {
    let raf = 0;
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const c = cv.current;
      if (!c) return;
      const [w, h] = size();
      const dpr = window.devicePixelRatio || 1;
      if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
        c.width = Math.round(w * dpr);
        c.height = Math.round(h * dpr);
      }
      const g = c.getContext("2d")!;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);
      const v = view.current;
      const cm = cam.current;
      if (followRef.current && v?.pose && !drag.current) {
        cm.x = v.pose[0];
        cm.y = v.pose[1];
      }
      const S = (x: number, y: number): [number, number] => [w / 2 + (x - cm.x) * cm.scale, h / 2 - (y - cm.y) * cm.scale];
      const m = map.current;
      if (m && v?.frame === "map") {
        const [sx, sy] = S(m.meta.ox, m.meta.oy + m.meta.h * m.meta.res);
        g.imageSmoothingEnabled = cm.scale < 20;
        g.drawImage(m.img, sx, sy, m.meta.w * m.meta.res * cm.scale, m.meta.h * m.meta.res * cm.scale);
      }
      if (v?.path && v.path.length > 1) {
        g.strokeStyle = COLORS.path;
        g.lineWidth = 2;
        g.lineJoin = "round";
        g.beginPath();
        v.path.forEach((p, i) => {
          const [a, b] = S(p[0], p[1]);
          if (i) g.lineTo(a, b);
          else g.moveTo(a, b);
        });
        g.stroke();
      }
      if (v?.plan && v.plan.length > 1) {                            // the way of a trip to a waypoint
        g.save();
        g.strokeStyle = COLORS.plan;
        g.lineWidth = 3;
        g.setLineDash([8, 6]);
        g.lineJoin = "round";
        g.beginPath();
        v.plan.forEach((p, i) => {
          const [a, b] = S(p[0], p[1]);
          if (i) g.lineTo(a, b);
          else g.moveTo(a, b);
        });
        g.stroke();
        g.restore();
      }
      for (const wp of v?.waypoints ?? []) {
        const [a, b] = S(wp.x, wp.y);
        g.fillStyle = COLORS.waypoint;
        g.beginPath();
        g.arc(a, b, 6, 0, Math.PI * 2);
        g.fill();
        g.strokeStyle = COLORS.waypoint;
        g.lineWidth = 2;
        g.beginPath();
        g.moveTo(a, b);
        g.lineTo(a + Math.cos(wp.yaw) * 16, b - Math.sin(wp.yaw) * 16);
        g.stroke();
        g.font = "600 12px Outfit, sans-serif";
        g.fillText(wp.name, a + 9, b - 8);
      }
      const dots = (pts: [number, number][], colour: string, r: number) => {
        g.fillStyle = colour;
        for (const p of pts) {
          const [a, b] = S(p[0], p[1]);
          g.beginPath();
          g.arc(a, b, r, 0, Math.PI * 2);
          g.fill();
        }
      };
      const r = Math.max(1.2, Math.min(2.4, cm.scale * 0.025));     // small dots: the walls stay readable under them
      if (v?.scan?.length) dots(v.scan, COLORS.scan, r);
      if (v?.moving?.length) dots(v.moving, COLORS.moving, r * 1.4);   // people / moved things: not part of the map
      const robot = (p: Pose, color: string, faint = false) => {
        const [x, y] = S(p[0], p[1]);
        const r = Math.max(7, 0.22 * cm.scale);
        const len = Math.max(20, 0.6 * cm.scale);
        g.save();
        g.globalAlpha = faint ? 0.75 : 1;
        g.lineCap = "round";
        g.lineJoin = "round";
        const x2 = x + Math.cos(p[2]) * len;
        const y2 = y - Math.sin(p[2]) * len;
        const head = len * 0.35;
        g.strokeStyle = color;
        g.lineWidth = 3;
        g.beginPath();
        g.moveTo(x, y);
        g.lineTo(x2, y2);
        g.moveTo(x2 + Math.cos(p[2] + Math.PI - 0.45) * head, y2 - Math.sin(p[2] + Math.PI - 0.45) * head);
        g.lineTo(x2, y2);
        g.lineTo(x2 + Math.cos(p[2] + Math.PI + 0.45) * head, y2 - Math.sin(p[2] + Math.PI + 0.45) * head);
        g.stroke();
        g.beginPath();
        g.arc(x, y, r, 0, Math.PI * 2);
        g.fillStyle = color;
        g.fill();
        g.lineWidth = 2.5;
        g.strokeStyle = darkRef.current ? "#0C111D" : "#FFFFFF";
        g.stroke();
        g.restore();
      };
      if (v?.pose) robot(v.pose, statusColor(v.status));
      if (ghost.current) robot(ghost.current, COLORS.manual, true);
      // scale bar
      let mtr = 1;
      for (const s of [0.5, 1, 2, 5, 10, 20, 50]) {
        mtr = s;
        if (s * cm.scale >= 70) break;
      }
      const px = mtr * cm.scale;
      g.strokeStyle = darkRef.current ? "#E4E7EC" : "#344054";
      g.fillStyle = g.strokeStyle;
      g.lineWidth = 2;
      g.beginPath();
      g.moveTo(16, h - 16);
      g.lineTo(16 + px, h - 16);
      g.moveTo(16, h - 20);
      g.lineTo(16, h - 12);
      g.moveTo(16 + px, h - 20);
      g.lineTo(16 + px, h - 12);
      g.stroke();
      g.font = "500 12px Outfit, sans-serif";
      g.fillText(`${mtr} m`, 16, h - 24);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, []);

  // what the chip at the top says
  useEffect(() => {
    const t = setInterval(() => {
      const v = view.current;
      setChip(
        picking ? "Press where the robot stands, drag toward where it faces"
          : !v ? "" : v.frame === "robot" ? (v.scan.length ? "Live LiDAR around the robot" : "No LiDAR sweep coming in")
          : v.status === "mapping" ? "Building the map" : `Robot ${v.status}`,
      );
    }, 500);
    return () => clearInterval(t);
  }, [picking]);

  // wheel zoom about the cursor (a native listener: React's is passive)
  useEffect(() => {
    const c = cv.current;
    if (!c) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = c.getBoundingClientRect();
      const before = toWorld(e.clientX - r.left, e.clientY - r.top);
      cam.current.scale = Math.min(400, Math.max(2, cam.current.scale * Math.exp(-e.deltaY * 0.0015)));
      if (!followRef.current) {
        const after = toWorld(e.clientX - r.left, e.clientY - r.top);
        cam.current.x += before[0] - after[0];
        cam.current.y += before[1] - after[1];
      }
    };
    c.addEventListener("wheel", onWheel, { passive: false });
    return () => c.removeEventListener("wheel", onWheel);
  }, []);

  const local = (e: RPointerEvent): [number, number] => {
    const r = cv.current!.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const down = (e: RPointerEvent<HTMLCanvasElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = local(e);
    if (picking) {
      const [x, y] = toWorld(...p);
      ghost.current = [x, y, 0];
      drag.current = { mode: "place", last: p, start: [x, y] };
    } else {
      drag.current = { mode: "pan", last: p };
      setFollow(false);
    }
  };
  const move = (e: RPointerEvent<HTMLCanvasElement>) => {
    const d = drag.current;
    if (!d) return;
    const p = local(e);
    if (d.mode === "pan") {
      cam.current.x -= (p[0] - d.last[0]) / cam.current.scale;
      cam.current.y += (p[1] - d.last[1]) / cam.current.scale;
      d.last = p;
    } else if (d.start) {
      const [x, y] = toWorld(...p);
      const dx = x - d.start[0];
      const dy = y - d.start[1];
      if (Math.hypot(dx, dy) * cam.current.scale > 6) ghost.current = [d.start[0], d.start[1], Math.atan2(dy, dx)];
    }
  };
  const up = () => {
    const d = drag.current;
    drag.current = null;
    if (d?.mode === "place" && ghost.current) {
      const g = ghost.current;
      onPose?.(g);
      setTimeout(() => {
        ghost.current = null;
      }, 2500);
    }
  };
  const zoom = (f: number) => {
    cam.current.scale = Math.min(400, Math.max(2, cam.current.scale * f));
  };

  return (
    <div>
      <div ref={box} className="map-canvas relative overflow-hidden rounded-xl" style={{ height }}>
        <canvas
          ref={cv}
          className={cx("absolute inset-0 h-full w-full touch-none select-none", picking ? "cursor-crosshair" : "cursor-grab active:cursor-grabbing")}
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={up}
          onPointerCancel={up}
        />
        {(label || chip) && (
          <span className="pointer-events-none absolute left-3 top-3 rounded-full bg-gray-900/80 px-3 py-1 text-theme-xs font-medium text-white">
            {label ?? chip}
          </span>
        )}
        <div className="absolute right-3 top-3 flex flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <button type="button" title="Zoom in" className="flex h-8 w-8 items-center justify-center text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => zoom(1.5)}>
            <Plus className="h-4 w-4" />
          </button>
          <button type="button" title="Zoom out" className="flex h-8 w-8 items-center justify-center border-t border-gray-200 text-gray-500 hover:bg-gray-100 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => zoom(1 / 1.5)}>
            <Minus className="h-4 w-4" />
          </button>
          <button type="button" title="Show the whole map" className="flex h-8 w-8 items-center justify-center border-t border-gray-200 text-gray-500 hover:bg-gray-100 dark:border-gray-800 dark:text-gray-400 dark:hover:bg-white/5" onClick={() => { setFollow(false); fit(); }}>
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={follow ? "Following the robot - drag the map to stop" : "Follow the robot"}
            className={cx("flex h-8 w-8 items-center justify-center border-t border-gray-200 hover:bg-gray-100 dark:border-gray-800 dark:hover:bg-white/5", follow ? "text-brand-500" : "text-gray-500 dark:text-gray-400")}
            onClick={() => setFollow((f) => !f)}
          >
            <LocateFixed className="h-4 w-4" />
          </button>
        </div>
      </div>
      {legend && (
        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
          {[
            { label: "Robot", color: COLORS.robot },
            { label: "Path", color: COLORS.path },
            { label: "Way to the waypoint", color: COLORS.plan },
            { label: "Waypoints", color: COLORS.waypoint },
            { label: "LiDAR now", color: COLORS.scan },
            { label: "People / moving", color: COLORS.moving },
            { label: "Walls", color: dark ? WALL.dark : WALL.light },
          ].map((it) => (
            <span key={it.label} className="flex items-center gap-2 text-theme-xs text-gray-500 dark:text-gray-400">
              <span className="h-2.5 w-2.5 rounded-full" style={{ background: it.color }} />
              {it.label}
            </span>
          ))}
          <span className="text-theme-xs text-gray-400 sm:ml-auto">Drag to move · wheel to zoom</span>
        </div>
      )}
    </div>
  );
}
