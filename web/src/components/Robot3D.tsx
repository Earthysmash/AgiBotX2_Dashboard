// The X2 in 3D from its URDF and meshes (the robot_model folder shipped with the console, or a copy in data/robot_model,
// served by the console), posed with the live joint angles. A marker sits on every moving joint, coloured by motor
// temperature; hover one for its values.
// Drag = rotate, wheel = zoom, right-drag = pan. Loaded on demand (three.js is a separate bundle).
import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import type { JointInfo, MotorInfo } from "../pages/RobotFigure";

const short = (n: string) => n.replace(/_joint$/, "").replace(/^left_/, "L ").replace(/^right_/, "R ").replace(/_/g, " ");
const tempText = (t?: number) => (t == null ? "–" : t <= 0 || t >= 200 ? "n/a" : `${t}°C`);
/** same colours as the 2D figure: green, orange >= 70 °C, red >= 85 °C, grey = no reading */
const tempHex = (t?: number) => (t == null || t <= 0 || t >= 200 ? 0x98a2b3 : t >= 85 ? 0xf04438 : t >= 70 ? 0xf79009 : 0x12b76a);
const deg = (r: number | null | undefined) => (r == null ? "–" : `${((r * 180) / Math.PI).toFixed(1)}°`);

type Props = { url: string; joints: Record<string, JointInfo>; motors: Record<string, MotorInfo>; dark: boolean; height?: number };

export default function Robot3D({ url, joints, motors, dark, height = 520 }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const robotRef = useRef<URDFRobot | null>(null);
  const markers = useRef(new Map<string, THREE.Mesh>());
  const gridRef = useRef<{ scene: THREE.Scene; grid: THREE.GridHelper | null; floor: number } | null>(null);
  const [load, setLoad] = useState<{ loaded: number; total: number; done: boolean; error: string }>({ loaded: 0, total: 0, done: false, error: "" });
  const [ready, setReady] = useState(0);
  const [hover, setHover] = useState<{ name: string; x: number; y: number } | null>(null);

  // scene, camera, controls, model: once per URDF
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      setLoad((s) => ({ ...s, error: "This browser can't draw 3D (WebGL is off) - use the Labels view." }));
      return;
    }
    let gone = false;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.domElement.style.display = "block";
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(35, 1, 0.05, 50);
    camera.position.set(1.55, 0.25, 0.75);                // in front of the robot (+x), a little to its right, chest height
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.set(0, -0.05, 0);
    controls.enableDamping = true;
    controls.minDistance = 0.4;
    controls.maxDistance = 8;
    scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f98, 2.4));
    const sun = new THREE.DirectionalLight(0xffffff, 2.2);
    sun.position.set(3, 4, 2);
    scene.add(sun);
    const back = new THREE.DirectionalLight(0xffffff, 0.9);
    back.position.set(-3, 2, -2);
    scene.add(back);
    gridRef.current = { scene, grid: null, floor: -0.7 };

    const fit = () => {
      const w = el.clientWidth;
      const h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);

    // URDF + meshes (relative ./meshes/... paths resolve against the URDF's address)
    const manager = new THREE.LoadingManager();
    manager.onProgress = (_u, loaded, total) => !gone && setLoad((s) => ({ ...s, loaded, total }));
    manager.onLoad = () => {
      if (gone || !robotRef.current) return;
      robotRef.current.updateMatrixWorld(true);
      const bb = new THREE.Box3().setFromObject(robotRef.current);
      if (isFinite(bb.min.y)) {
        gridRef.current!.floor = bb.min.y;
        // fit the whole robot (plus a margin) in the view, seen from the front, a little to its right and above
        const center = bb.getCenter(new THREE.Vector3());
        const dist = ((bb.max.y - bb.min.y) / 2) * 1.18 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
        controls.target.copy(center);
        camera.position.copy(center).addScaledVector(new THREE.Vector3(1, 0.16, 0.48).normalize(), dist);
        controls.update();
        setReady((n) => n + 1);                            // re-place the floor grid
      }
      setLoad((s) => ({ ...s, done: true }));
    };
    manager.onError = (u) => !gone && setLoad((s) => ({ ...s, error: `Couldn't load ${u.split("/").pop()}` }));
    const loader = new URDFLoader(manager);
    loader.load(
      url,
      (robot) => {
        if (gone) return;
        robot.rotation.x = -Math.PI / 2;                   // URDF is z-up, three.js y-up: the robot faces +x
        const ball = new THREE.SphereGeometry(0.02, 16, 12);
        for (const [name, j] of Object.entries(robot.joints)) {
          if (j.jointType === "fixed") continue;
          const m = new THREE.Mesh(ball, new THREE.MeshBasicMaterial({ color: 0x98a2b3, depthTest: false, transparent: true, opacity: 0.95 }));
          m.renderOrder = 10;                                // drawn over the body, so every joint stays visible
          m.userData.joint = name;
          j.add(m);
          markers.current.set(name, m);
        }
        scene.add(robot);
        robotRef.current = robot;
        setReady((n) => n + 1);
      },
      undefined,
      () => !gone && setLoad((s) => ({ ...s, error: "Couldn't load the robot's URDF from this PC." })),
    );

    // hover a joint marker
    const ray = new THREE.Raycaster();
    const ptr = new THREE.Vector2();
    const onMove = (e: PointerEvent) => {
      const r = renderer.domElement.getBoundingClientRect();
      ptr.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ptr, camera);
      const hit = ray.intersectObjects([...markers.current.values()], false)[0];
      setHover(hit ? { name: hit.object.userData.joint as string, x: e.clientX - r.left, y: e.clientY - r.top } : null);
    };
    const onLeave = () => setHover(null);
    renderer.domElement.addEventListener("pointermove", onMove);
    renderer.domElement.addEventListener("pointerleave", onLeave);

    let raf = 0;
    const tick = () => {
      controls.update();
      renderer.render(scene, camera);
      raf = requestAnimationFrame(tick);
    };
    tick();

    return () => {
      gone = true;
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      renderer.domElement.removeEventListener("pointermove", onMove);
      renderer.domElement.removeEventListener("pointerleave", onLeave);
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) {
          m.geometry.dispose();
          (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => x.dispose());
        }
      });
      renderer.dispose();
      el.removeChild(renderer.domElement);
      robotRef.current = null;
      markers.current.clear();
      gridRef.current = null;
    };
  }, [url]);

  // floor grid under the feet, in the theme's colours
  useEffect(() => {
    const g = gridRef.current;
    if (!g) return;
    if (g.grid) {
      g.scene.remove(g.grid);
      g.grid.dispose();
    }
    g.grid = new THREE.GridHelper(4, 20, dark ? 0x475467 : 0x98a2b3, dark ? 0x344054 : 0xe4e7ec);
    g.grid.position.y = g.floor;
    g.scene.add(g.grid);
  }, [dark, ready]);

  // live joint angles and marker colours
  useEffect(() => {
    const r = robotRef.current;
    if (!r) return;
    for (const [name, j] of Object.entries(joints)) {
      if (j.position != null && r.joints[name]) r.joints[name].setJointValue(j.position);
    }
    for (const [name, m] of markers.current) (m.material as THREE.MeshBasicMaterial).color.setHex(tempHex(motors[name]?.motor_temp));
  }, [joints, motors, ready]);

  const hj = hover ? joints[hover.name] : null;
  const hm = hover ? motors[hover.name] : null;
  return (
    <div ref={box} className="relative w-full overflow-hidden rounded-xl bg-gray-50 dark:bg-white/[0.03]" style={{ height }}>
      {!load.done && !load.error && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center text-theme-sm text-gray-500 dark:text-gray-400">
          Loading the robot model{load.total ? ` · ${load.loaded} / ${load.total} files` : "…"}
        </div>
      )}
      {load.error && (
        <div className="absolute inset-x-4 top-4 rounded-lg bg-error-50 p-3 text-theme-sm text-error-700 dark:bg-error-500/10 dark:text-error-400">{load.error}</div>
      )}
      <div className="pointer-events-none absolute bottom-2 left-3 text-theme-xs text-gray-400 dark:text-gray-500">drag to turn · wheel to zoom · right-drag to move</div>
      {hover && (
        <div
          className="pointer-events-none absolute z-10 min-w-[160px] rounded-lg border border-gray-200 bg-white px-3 py-2 text-theme-xs text-gray-700 shadow-theme-lg dark:border-gray-800 dark:bg-gray-900 dark:text-gray-300"
          style={{ left: Math.min(hover.x + 14, (box.current?.clientWidth ?? 400) - 190), top: Math.max(hover.y - 10, 4) }}
        >
          <p className="mb-1 font-semibold text-gray-800 dark:text-white/90">{short(hover.name)}</p>
          <p>angle {deg(hj?.position)} · speed {deg(hj?.velocity)}/s</p>
          <p>torque {hj?.effort != null ? `${hj.effort.toFixed(1)} N·m` : "–"}</p>
          <p>motor {tempText(hm?.motor_temp)} · board {tempText(hm?.board_temp)}</p>
          {!!hj?.error_code && <p className="text-error-600">error {hj.error_code}</p>}
        </div>
      )}
    </div>
  );
}
