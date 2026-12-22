import { LocateFixed, Maximize2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { fetchPoints, getJSON, type View } from "../api";
import { useApp } from "../context";
import { cx } from "../util";

/** height -> colour: light blue near the floor, brand blue at chest height, deep blue near the ceiling (one step
 *  lighter on the dark theme, so the high points do not sink into the background) */
const HEIGHTS = [0.0, 1.2, 2.4];
const PALETTE = { light: ["#9CB9FF", "#465FFF", "#252DAE"], dark: ["#D2DEFF", "#7592FF", "#465FFF"] };
type Stops = THREE.Color[];
const stopsFor = (dark: boolean): Stops => PALETTE[dark ? "dark" : "light"].map((c) => new THREE.Color(c));
function heightColour(z: number, out: THREE.Color, stops: Stops) {
  if (z <= HEIGHTS[0]) return out.copy(stops[0]);
  for (let i = 1; i < HEIGHTS.length; i++) {
    if (z <= HEIGHTS[i]) return out.copy(stops[i - 1]).lerp(stops[i], (z - HEIGHTS[i - 1]) / (HEIGHTS[i] - HEIGHTS[i - 1]));
  }
  return out.copy(stops[stops.length - 1]);
}

function setPoints(obj: THREE.Points, pts: Float32Array, stops: Stops | null) {
  const g = obj.geometry;
  g.setAttribute("position", new THREE.BufferAttribute(pts, 3));
  if (stops) {
    const c = new Float32Array(pts.length);
    const tmp = new THREE.Color();
    for (let i = 0; i < pts.length; i += 3) {
      heightColour(pts[i + 2], tmp, stops);
      c[i] = tmp.r;
      c[i + 1] = tmp.g;
      c[i + 2] = tmp.b;
    }
    g.setAttribute("color", new THREE.BufferAttribute(c, 3));
  }
  g.computeBoundingSphere();
}

/** The 3D point map (and the newest LiDAR sweep in 3D) with the robot and its path. Drag to turn, right-drag to move,
 *  wheel to zoom. The world is z-up, like the robot's. */
export function Map3D({ height = "56vh" }: { height?: string }) {
  const { state, dark } = useApp();
  const box = useRef<HTMLDivElement>(null);
  const keyRef = useRef<string | null>(null);
  const three = useRef<{
    renderer: THREE.WebGLRenderer; camera: THREE.PerspectiveCamera; controls: OrbitControls; scene: THREE.Scene;
    map: THREE.Points; sweep: THREE.Points; robot: THREE.Group; path: THREE.Line; grid: THREE.GridHelper;
  } | null>(null);
  const [count, setCount] = useState(0);
  const [follow, setFollow] = useState(false);
  const followRef = useRef(false);
  const fitted = useRef<string | null>(null);
  const shown = useRef<string | null>(null);
  const mapPts = useRef<Float32Array>(new Float32Array(0));
  const stops = useRef<Stops>(stopsFor(dark));
  keyRef.current = state?.map3d_key ?? null;
  useEffect(() => {
    followRef.current = follow;
  }, [follow]);

  // set the scene up once
  useEffect(() => {
    const el = box.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    el.appendChild(renderer.domElement);
    renderer.domElement.className = "absolute inset-0 h-full w-full";
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 0.05, 500);
    camera.up.set(0, 0, 1);
    camera.position.set(-6, -8, 7);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(0, 0, 0.8);
    const map = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ size: 0.06, vertexColors: true, sizeAttenuation: true }));
    const sweep = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ size: 0.05, color: "#E11D48", sizeAttenuation: true }));
    const robot = new THREE.Group();
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.18, 1.3, 20), new THREE.MeshBasicMaterial({ color: "#465FFF", transparent: true, opacity: 0.55 }));
    body.rotation.x = Math.PI / 2;
    body.position.z = 0.65;
    const nose = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 0, 1.0), 0.6, 0x465fff, 0.2, 0.12);
    robot.add(body, nose);
    const path = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: "#FD853A" }));
    const grid = new THREE.GridHelper(40, 40);
    grid.rotation.x = Math.PI / 2;
    scene.add(grid, map, sweep, path, robot);
    three.current = { renderer, camera, controls, scene, map, sweep, robot, path, grid };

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
    const loop = () => {
      raf = requestAnimationFrame(loop);
      controls.update();
      renderer.render(scene, camera);
    };
    loop();
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      [map, sweep, path].forEach((o) => o.geometry.dispose());
      renderer.dispose();
      el.removeChild(renderer.domElement);
      three.current = null;
    };
  }, []);

  // the floor grid and the point colours follow the theme
  useEffect(() => {
    const t = three.current;
    stops.current = stopsFor(dark);
    if (!t) return;
    if (mapPts.current.length) setPoints(t.map, mapPts.current, stops.current);
    const m = t.grid.material as THREE.LineBasicMaterial;
    m.color.set(dark ? "#1D2939" : "#E4E7EC");
    m.transparent = true;
    m.opacity = 0.9;
  }, [dark]);

  const fit = () => {
    const t = three.current;
    if (!t) return;
    const g = t.map.geometry;
    g.computeBoundingSphere();
    const s = g.boundingSphere;
    const c = s && s.radius > 0 ? s.center : new THREE.Vector3(0, 0, 0.8);
    const r = s && s.radius > 0 ? s.radius : 6;
    t.controls.target.set(c.x, c.y, 0.8);
    t.camera.position.set(c.x - r * 0.6, c.y - r * 1.1, r * 1.0 + 1.5);
    setFollow(false);
  };

  // the map's points (when the map changes), the newest sweep and the robot (often)
  useEffect(() => {
    let gone = false;
    const tick = async () => {
      const t = three.current;
      if (!t) return;
      const key = keyRef.current;
      if (key !== shown.current) {
        const got = key ? await fetchPoints("/api/map3d") : null;
        if (gone) return;
        mapPts.current = got ? got.points : new Float32Array(0);
        setPoints(t.map, mapPts.current, stops.current);
        shown.current = key;
        setCount(got ? got.points.length / 3 : 0);
        const mapId = key ? key.split(":").slice(0, 2).join(":") : null;
        if (mapId && fitted.current !== mapId && got && got.points.length) {
          fitted.current = mapId;
          fit();
        }
      }
      const sweep = await fetchPoints("/api/scan3d");
      if (gone) return;
      setPoints(t.sweep, sweep ? sweep.points : new Float32Array(0), null);
      const v = await getJSON<View>("/api/view").catch(() => null);
      if (gone || !v) return;
      if (v.pose) {
        t.robot.visible = true;
        t.robot.position.set(v.pose[0], v.pose[1], 0);
        t.robot.rotation.z = v.pose[2];
        if (followRef.current) t.controls.target.set(v.pose[0], v.pose[1], 0.8);
      } else t.robot.visible = false;
      const pts = new Float32Array((v.path ?? []).flatMap((p) => [p[0], p[1], 0.02]));
      t.path.geometry.setAttribute("position", new THREE.BufferAttribute(pts, 3));
      t.path.geometry.computeBoundingSphere();
    };
    tick();
    const timer = setInterval(tick, 700);
    return () => {
      gone = true;
      clearInterval(timer);
    };
  }, []);

  return (
    <div>
      <div ref={box} className="map-canvas relative overflow-hidden rounded-xl" style={{ height }}>
        <span className="pointer-events-none absolute left-3 top-3 z-10 rounded-full bg-gray-900/80 px-3 py-1 text-theme-xs font-medium text-white">
          {count ? `${count.toLocaleString()} points in 3D` : "Live LiDAR in 3D"}
        </span>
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
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
        {[
          ...["Low", "Chest height", "High"].map((label, i) => ({ label, color: PALETTE[dark ? "dark" : "light"][i] })),
          { label: "LiDAR now", color: "#E11D48" },
        ].map((it) => (
          <span key={it.label} className="flex items-center gap-2 text-theme-xs text-gray-500 dark:text-gray-400">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: it.color }} />
            {it.label}
          </span>
        ))}
        <span className="text-theme-xs text-gray-400 sm:ml-auto">Drag to turn · right-drag to move · wheel to zoom</span>
      </div>
    </div>
  );
}
