/** The X2 drawn from its URDF and current joint angles (computed on the console): front view with a callout per joint
 *  (torque, motor °C) and a side view. Joint dots are coloured by motor temperature. */

type V3 = [number, number, number];
export type Figure = {
  file: string; name: string; joints: Record<string, V3>; bones: [V3, V3][]; matched: number; moving: number;
  /** the URDF on this PC, served by the console (3D view); null if it isn't under data/robot_model */
  url?: string | null;
};
export type JointInfo = { position: number | null; velocity: number | null; effort: number | null; error_code: number | null };
export type MotorInfo = { motor_temp?: number; board_temp?: number };

const short = (n: string) =>
  n.replace(/_joint$/, "").replace(/^left_/, "L ").replace(/^right_/, "R ").replace(/_/g, " ");
const tempColor = (t?: number) =>
  t == null || t <= 0 || t >= 200 ? "var(--fig-na)" : t >= 85 ? "#f04438" : t >= 70 ? "#f79009" : "#12b76a";
const tempText = (t?: number) => (t == null ? "–" : t <= 0 || t >= 200 ? "n/a" : `${t}°C`);

function bounds(pts: [number, number][]) {
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
}

export function RobotFigure({ fig, joints, motors }: { fig: Figure; joints: Record<string, JointInfo>; motors: Record<string, MotorInfo> }) {
  const H = 560;
  const W = 820;
  const COL = 210;                       // label column width on each side
  const PAD = 24;
  // front view: viewer faces the robot - its left (+y) on the right of the screen, up = +z
  const front = (p: V3): [number, number] => [p[1], -p[2]];
  // side view from the robot's left: its front (+x) on the left of the screen
  const side = (p: V3): [number, number] => [-p[0], -p[2]];
  const all = [...fig.bones.flat(), ...Object.values(fig.joints)];
  const fb = bounds(all.map(front));
  const sb = bounds(all.map(side));
  const s = Math.min((H - 2 * PAD) / Math.max(0.1, fb.y1 - fb.y0), (W - 2 * COL - 2 * PAD) / Math.max(0.1, fb.x1 - fb.x0));
  const fx = (p: V3): [number, number] => {
    const [u, v] = front(p);
    return [W / 2 + (u - (fb.x0 + fb.x1) / 2) * s, PAD + (v - fb.y0) * s];
  };
  const SW = Math.max(160, (sb.x1 - sb.x0) * s + 2 * PAD);
  const sx = (p: V3): [number, number] => {
    const [u, v] = side(p);
    return [SW / 2 + (u - (sb.x0 + sb.x1) / 2) * s, PAD + (v - sb.y0) * s];
  };

  // callouts: robot's right side (screen left) and left side (screen right), stacked without overlap
  const items = Object.entries(fig.joints).map(([name, p]) => ({ name, p, at: fx(p) }));
  const place = (list: typeof items) => {
    const sorted = [...list].sort((a, b) => a.at[1] - b.at[1]);
    const gap = Math.min(16, (H - 2 * PAD) / Math.max(1, sorted.length));
    let y = -Infinity;
    return sorted.map((it) => {
      y = Math.max(it.at[1], y + gap);
      return { ...it, ly: Math.min(y, H - 6) };
    });
  };
  const leftCol = place(items.filter((i) => i.p[1] < -0.005));
  const rightCol = place(items.filter((i) => i.p[1] >= -0.005));

  const dot = (name: string, [x, y]: [number, number]) => {
    const j = joints[name];
    const m = motors[name];
    const tip = `${name}\nposition ${j?.position != null ? ((j.position * 180) / Math.PI).toFixed(1) : "–"}°  speed ${
      j?.velocity != null ? ((j.velocity * 180) / Math.PI).toFixed(1) : "–"
    }°/s\ntorque ${j?.effort != null ? j.effort.toFixed(1) : "–"} N·m\nmotor ${tempText(m?.motor_temp)} · board ${tempText(m?.board_temp)}${j?.error_code ? `\nerror ${j.error_code}` : ""}`;
    return (
      <circle key={name} cx={x} cy={y} r={4.5} fill={tempColor(m?.motor_temp)} stroke="var(--fig-bg)" strokeWidth={1.5}>
        <title>{tip}</title>
      </circle>
    );
  };
  const label = (it: { name: string; at: [number, number]; ly: number }, side: "l" | "r") => {
    const j = joints[it.name];
    const m = motors[it.name];
    const xEdge = side === "l" ? COL : W - COL;
    const xText = side === "l" ? COL - 6 : W - COL + 6;
    return (
      <g key={it.name}>
        <polyline points={`${it.at[0]},${it.at[1]} ${xEdge},${it.ly}`} fill="none" stroke="var(--fig-line)" strokeWidth={0.8} />
        <text x={xText} y={it.ly + 3.5} fontSize={10.5} textAnchor={side === "l" ? "end" : "start"} fill="var(--fig-text)" fontFamily="Outfit, sans-serif">
          <tspan fontWeight={600}>{short(it.name)}</tspan>
          <tspan dx={6}>{j?.effort != null ? `${j.effort.toFixed(1)} N·m` : "–"}</tspan>
          <tspan dx={6} fill={tempColor(m?.motor_temp)} fontWeight={600}>
            {tempText(m?.motor_temp)}
          </tspan>
        </text>
      </g>
    );
  };

  return (
    <div className="flex flex-wrap items-start justify-center gap-4 [--fig-bg:white] [--fig-line:#d0d5dd] [--fig-na:#98a2b3] [--fig-text:#344054] [--fig-bone:#667085] dark:[--fig-bg:#101828] dark:[--fig-line:#344054] dark:[--fig-text:#d0d5dd] dark:[--fig-bone:#98a2b3]">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full max-w-[820px]" role="img" aria-label="Robot front view with joint torque and temperature">
        <text x={W / 2} y={14} fontSize={11} textAnchor="middle" fill="var(--fig-na)">front (robot's right ← → robot's left)</text>
        {fig.bones.map(([a, b], i) => {
          const [x1, y1] = fx(a);
          const [x2, y2] = fx(b);
          return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="var(--fig-bone)" strokeWidth={3} strokeLinecap="round" />;
        })}
        {leftCol.map((it) => label(it, "l"))}
        {rightCol.map((it) => label(it, "r"))}
        {items.map((it) => dot(it.name, it.at))}
      </svg>
      <svg viewBox={`0 0 ${SW} ${H}`} className="h-auto w-full max-w-[260px]" role="img" aria-label="Robot side view">
        <text x={SW / 2} y={14} fontSize={11} textAnchor="middle" fill="var(--fig-na)">side (front ←)</text>
        {fig.bones.map(([a, b], i) => {
          const [x1, y1] = sx(a);
          const [x2, y2] = sx(b);
          return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="var(--fig-bone)" strokeWidth={3} strokeLinecap="round" />;
        })}
        {items.map((it) => dot(it.name, sx(it.p)))}
      </svg>
    </div>
  );
}
