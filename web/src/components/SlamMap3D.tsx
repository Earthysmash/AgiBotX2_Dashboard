import { LocateFixed, Maximize2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { getJSON } from "../api";
import { useApp } from "../context";
import { cx } from "../util";

/** GET /api/slam3d (x2console/slam3d.py). frame "map": the robot's map frame (its SLAM's 3D map and pose);
 *  "robot": around the robot (no SLAM pose - e.g. its map licence is refused). floor: the floor's height there. */
export type Slam3DState = {
  bridge: string;
  frame: "map" | "robot";
  pose: { x: number; y: number; z: number; yaw: number } | null;
  floor: number | null;
  slam: boolean;
  pose_frame: string | null;
  map: { key: string; points: number; frame: string; age: number } | null;
  map_offered: boolean;
  sweep: { key: string; points: number; age: number } | null;
};

async function floats(path: string): Promise<Float32Array | null> {
  const r = await fetch(path, { cache: "no-store" });
  return r.ok ? new Float32Array(await r.arrayBuffer()) : null;
}

/** height above the floor -> colour: light blue low, brand blue at chest height, deep blue near the ceiling (one step
 *  lighter on the dark theme so the high points don't sink into the background) */
const HEIGHTS = [0.0, 1.2, 2.4];
const PALETTE = { light: ["#9CB9FF", "#465FFF", "#252DAE"], dark: ["#D2DEFF", "#7592FF", "#465FFF"] };
const SWEEP = "#E11D48";
type Stops = THREE.Color[];
const stopsFor = (dark: boolean): Stops => PALETTE[dark ? "dark" : "light"].map((c) => new THREE.Color(c));

function heightColour(h: number, out: THREE.Color, stops: Stops) {
  if (h <= HEIGHTS[0]) return out.copy(stops[0]);
  for (let i = 1; i < HEIGHTS.length; i++) {
    if (h <= HEIGHTS[i]) return out.copy(stops[i - 1]).lerp(stops[i], (h - HEIGHTS[i - 1]) / (HEIGHTS[i] - HEIGHTS[i - 1]));
  }
  return out.copy(stops[stops.length - 1]);
}

function setPoints(obj: THREE.Points, pts: Float32Array, colour: { stops: Stops; floor: number } | null) {
  const g = obj.geometry;
  g.setAttribute("position", new THREE.BufferAttribute(pts, 3));
  if (colour) {
    const c = new Float32Array(pts.length);
    const tmp = new THREE.Color();
    for (let i = 0; i < pts.length; i += 3) {
      heightColour(pts[i + 2] - colour.floor, tmp, colour.stops);
      c[i] = tmp.r;
      c[i + 1] = tmp.g;
      c[i + 2] = tmp.b;
    }
    g.setAttribute("color", new THREE.BufferAttribute(c, 3));
  }
  g.computeBoundingSphere();
}

const TORSO_H = 0.78; // torso above the floor when standing (slam3d.TORSO_H): where to draw the robot with no floor yet

/** The robot's SLAM in 3D: AgiBot's own 3D map (when its SLAM sends it) and the LiDAR now, with the robot where its
 *  SLAM puts it. Drag to turn, right-drag to move, wheel to zoom. z is up, as on the robot. */
export default function SlamMap3D({ height = "56vh" }: { height?: string }) {
  const { dark } = useApp();
  const box = useRef<HTMLDivElement>(null);
  const three = useRef<{
    renderer: THREE.WebGLRenderer; camera: THREE.PerspectiveCamera; controls: OrbitControls;
    map: THREE.Points; sweep: THREE.Points; robot: THREE.Group; grid: THREE.GridHelper;
  } | null>(null);
  const [st, setSt] = useState<Slam3DState | null>(null);
  const [follow, setFollow] = useState(false);
  const followRef = useRef(false);
  const shown = useRef({ map: null as string | null, sweep: null as string | null, frame: null as string | null, floor: NaN });
  const fitted = useRef<string | null>(null);
  const mapPts = useRef<Float32Array>(new Float32Array(0));
  const stops = useRef<Stops>(stopsFor(dark));
  const floorRef = useRef(0);
  useEffect(() => {
    followRef.current = follow;
  }, [follow]);

  // the scene, once
  useEffect(() => {
    const el = box.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    el.appendChild(renderer.domElement);
    renderer.domElement.className = "absolute inset-0 h-full w-full";
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 0.05, 800);
    camera.up.set(0, 0, 1);
    camera.position.set(-6, -8, 7);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(0, 0, 0);
    const map = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ size: 0.06, vertexColors: true, sizeAttenuation: true }));
    const sweep = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ size: 0.05, color: SWEEP, sizeAttenuation: true }));
    const robot = new THREE.Group();
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.18, 1.3, 20), new THREE.MeshBasicMaterial({ color: "#465FFF", transparent: true, opacity: 0.55 }));
    body.rotation.x = Math.PI / 2;
    body.position.z = 0.65;                                    // the group sits on the floor
    const nose = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 0, 1.0), 0.6, 0x465fff, 0.2, 0.12);
    robot.add(body, nose);
    robot.visible = false;
    const grid = new THREE.GridHelper(80, 40, 0xffffff, 0xffffff);   // 2 m squares; white lines, tinted by the theme below
    grid.rotation.x = Math.PI / 2;
    scene.add(grid, map, sweep, robot);
    three.current = { renderer, camera, controls, map, sweep, robot, grid };

    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      renderer.setSize(w, h, false);
      camera.aspect = w / Math.max(1, h);
      camera.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();
    let raf = 0;
    const mapMat = map.material as THREE.PointsMaterial, sweepMat = sweep.material as THREE.PointsMaterial;
    const loop = () => {
      raf = requestAnimationFrame(loop);
      controls.update();
      // points grow with the viewing distance: a whole building seen from afar stays visible, a room up close stays fine
      const d = camera.position.distanceTo(controls.target);
      mapMat.size = Math.max(0.05, d * 0.004);
      sweepMat.size = Math.max(0.05, d * 0.005);
      renderer.render(scene, camera);
    };
    loop();
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      [map, sweep].forEach((o) => o.geometry.dispose());
      renderer.dispose();
      el.removeChild(renderer.domElement);
      three.current = null;
    };
  }, []);

  const recolourMap = () => {
    const t = three.current;
    if (t && mapPts.current.length) setPoints(t.map, mapPts.current, { stops: stops.current, floor: floorRef.current });
  };

  // theme: point colours and the floor grid
  useEffect(() => {
    stops.current = stopsFor(dark);
    recolourMap();
    const t = three.current;
    if (!t) return;
    const m = t.grid.material as THREE.LineBasicMaterial;
    m.color.set(dark ? "#1D2939" : "#E4E7EC");
    m.transparent = true;
    m.opacity = dark ? 0.8 : 0.6;
  }, [dark]);

  /** frame the map (or, with only the LiDAR, the robot and what it sees - from behind the robot) */
  const fit = () => {
    const t = three.current;
    if (!t) return;
    if (!mapPts.current.length) {
      const { x, y } = t.robot.position, yaw = t.robot.rotation.z, f = floorRef.current;
      const c = Math.cos(yaw), s = Math.sin(yaw);
      t.controls.target.set(x + 3 * c, y + 3 * s, f + 0.6);
      t.camera.position.set(x - 4.5 * c + 3 * s, y - 4.5 * s - 3 * c, f + 4.5);
      t.grid.position.set(Math.round(x), Math.round(y), f);
      setFollow(false);
      return;
    }
    const g = t.map.geometry;
    g.computeBoundingSphere();
    const s = g.boundingSphere;
    const f = floorRef.current;
    const c = s && s.radius > 0 ? s.center : new THREE.Vector3(t.robot.position.x, t.robot.position.y, f);
    const r = Math.max(3, s && s.radius > 0 ? s.radius : 6);
    t.controls.target.set(c.x, c.y, f + 0.8);
    t.camera.position.set(c.x - r * 0.6, c.y - r * 1.1, f + r * 1.0 + 1.5);
    t.grid.position.set(Math.round(c.x), Math.round(c.y), f);
    setFollow(false);
  };

  // poll what to show (asking keeps the robot's 3D map subscribed); fetch the map and the sweep when they change
  useEffect(() => {
    let gone = false;
    const tick = async () => {
      const t = three.current;
      const s = await getJSON<Slam3DState>("/api/slam3d").catch(() => null);
      if (gone || !t || !s) return;
      setSt(s);
      const sh = shown.current;
      const floor = s.floor ?? (s.pose ? s.pose.z - TORSO_H : s.frame === "robot" ? -TORSO_H : 0);
      const frameChanged = sh.frame !== s.frame;
      if (frameChanged) {                                       // map <-> around the robot: start the view over
        sh.frame = s.frame;
        sh.sweep = null;
        fitted.current = null;
      }
      floorRef.current = floor;
      const mapKey = s.map?.key ?? null;
      if (mapKey !== sh.map) {
        const pts = mapKey ? await floats("/api/slam3d/map.bin") : null;
        if (gone) return;
        mapPts.current = pts ?? new Float32Array(0);
        sh.map = mapKey;
        sh.floor = floor;
        recolourMap();
        if (!pts) setPoints(t.map, mapPts.current, null);
      } else if (Math.abs(floor - sh.floor) > 0.05) {          // the floor estimate moved: colour the map again
        sh.floor = floor;
        recolourMap();
      }
      const sweepKey = s.sweep?.key ?? null;
      if (sweepKey !== sh.sweep) {
        const pts = sweepKey ? await floats("/api/slam3d/scan.bin") : null;
        if (gone) return;
        // on the robot's map the LiDAR now is red (it stands out); with no map it IS the picture: coloured by height
        const alone = !mapPts.current.length;
        const mat = t.sweep.material as THREE.PointsMaterial;
        if (mat.vertexColors !== alone) {
          mat.vertexColors = alone;
          mat.color.set(alone ? "#ffffff" : SWEEP);
          mat.needsUpdate = true;
        }
        setPoints(t.sweep, pts ?? new Float32Array(0), alone ? { stops: stops.current, floor } : null);
        sh.sweep = sweepKey;
      }
      if (s.pose) {
        t.robot.visible = true;
        t.robot.position.set(s.pose.x, s.pose.y, floor);
        t.robot.rotation.z = s.pose.yaw;
        if (followRef.current) t.controls.target.set(s.pose.x, s.pose.y, floor + 0.8);
      } else t.robot.visible = false;
      t.grid.position.z = floor;
      const fitKey = `${s.frame}:${mapKey ? mapKey.split(":").slice(0, 2).join(":") : "lidar"}`;
      if (fitted.current !== fitKey && (mapPts.current.length || sweepKey)) {
        fitted.current = fitKey;
        fit();
      }
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => {
      gone = true;
      clearInterval(timer);
    };
  }, []);

  const live = st?.bridge === "live" || st?.bridge === "connected";
  const chip = st?.map ? `AgiBot 3D map · ${st.map.points.toLocaleString()} points` : st?.sweep ? "Live LiDAR in 3D" : live ? "Waiting for the LiDAR" : "No robot data";
  const note = !st
    ? "Loading…"
    : !live
      ? `Robot bridge ${st.bridge}: start the bridge (Sensors page) to see the LiDAR and the robot's 3D map.`
      : st.map
        ? `The robot's own 3D map - the map its SLAM relocalizes on (frame "${st.map.frame || "map"}", received ${Math.round(st.map.age)} s ago).` +
          (st.pose_frame && st.map.frame && st.pose_frame !== st.map.frame ? ` The SLAM pose is in frame "${st.pose_frame}": the robot may be drawn off the map.` : "") +
          (!st.slam ? " The SLAM is not localizing: the robot isn't drawn." : "")
        : st.map_offered
          ? "The robot's SLAM offers its 3D map but hasn't sent it yet - it does when a map is loaded for localization (relocalize on the working map)."
          : "The robot offers no 3D map: its SLAM isn't running (for example, its map licence is refused). Showing the LiDAR around the robot.";

  return (
    <div>
      <div ref={box} className="map-canvas relative overflow-hidden rounded-xl" style={{ height }}>
        <span className="pointer-events-none absolute left-3 top-3 z-10 rounded-full bg-gray-900/80 px-3 py-1 text-theme-xs font-medium text-white">{chip}</span>
        <div className="absolute right-3 top-3 z-10 flex flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <button type="button" title="Show the whole map" className="flex h-8 w-8 items-center justify-center text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-white/5" onClick={fit}>
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={follow ? "Following the robot" : "Follow the robot"}
            className={cx("flex h-8 w-8 items-center justify-center border-t border-gray-200 hover:bg-gray-100 dark:border-gray-800 dark:hover:bg-white/5", follow ? "text-brand-500" : "text-gray-500 dark:text-gray-400")}
            onClick={() => setFollow((f) => !f)}
          >
            <LocateFixed className="h-4 w-4" />
          </button>
        </div>
        {st?.frame === "robot" && st.sweep && (
          <span className="pointer-events-none absolute bottom-3 left-3 z-10 rounded-lg bg-white/90 px-2.5 py-1 text-theme-xs text-gray-600 shadow-theme-xs dark:bg-gray-900/90 dark:text-gray-300">
            No SLAM pose: drawn around the robot
          </span>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
        {[
          ...["Low", "Chest height", "High"].map((label, i) => ({ label, color: PALETTE[dark ? "dark" : "light"][i] })),
          ...(st?.map ? [{ label: "LiDAR now", color: SWEEP }] : []),   // no map: the LiDAR itself is coloured by height
          { label: "Robot", color: "#465FFF" },
        ].map((it) => (
          <span key={it.label} className="flex items-center gap-2 text-theme-xs text-gray-500 dark:text-gray-400">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: it.color }} />
            {it.label}
          </span>
        ))}
        <span className="text-theme-xs text-gray-400 sm:ml-auto">Drag to turn · right-drag to move · wheel to zoom</span>
      </div>
      <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">{note}</p>
    </div>
  );
}
