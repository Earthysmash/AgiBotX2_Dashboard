import { useEffect, useState } from "react";
import { getJSON } from "../../api";

type Overlay = {
  ready: boolean; width: number; height: number; age_seconds?: number;
  items?: { box: number[]; kind: string; label?: string }[];
  policy_zone?: number[] | null; person_alert_zone?: number[] | null;
};

// pastel versions of the D1 dashboard's own overlay colours (the user, 2026-12-20), dark text on the tags
const KIND: Record<string, string> = { object: "#d8b4fe", target: "#99f6e4", red: "#fca5a5", orange: "#fdba74", visitor: "#bae6fd" };

const overlap = (a: number[], b: number[]) => {
  const w = Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0]));
  const h = Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
  const u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - w * h;
  return u > 0 ? (w * h) / u : 0;
};

/** The D1 camera (MJPEG straight from the D1 server) with the detection boxes drawn on top. Display only. */
export function D1Camera({ url, stale }: { url: string; stale?: boolean }) {
  const [ov, setOv] = useState<Overlay | null>(null);
  const [broken, setBroken] = useState(false);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let gone = false;
    // one request at a time: a stopped D1 server (or console) takes seconds to fail, and requests piling up would hold
    // the browser's few connections to the console (STOP D1 goes through them too)
    let waiting = false;
    const id = setInterval(() => {
      if (waiting) return;
      waiting = true;
      getJSON<Overlay>("/api/d1/x/api/overlay")
        .then((d) => !gone && setOv(d))
        .catch(() => !gone && setOv(null))
        .finally(() => {
          waiting = false;
        });
    }, 150);
    return () => {
      gone = true;
      clearInterval(id);
    };
  }, []);

  // reconnect the stream after the D1 server restarts
  useEffect(() => {
    if (!broken) return;
    const t = setTimeout(() => {
      setBroken(false);
      setNonce((n) => n + 1);
    }, 3000);
    return () => clearTimeout(t);
  }, [broken]);

  const show = ov?.ready && (ov.age_seconds ?? 0) <= 1.5 && ov.width > 0;
  const s = show ? Math.max(ov!.width, ov!.height) / 640 : 1;
  // the person the robot follows comes twice (as an object and as the target): draw them once, with the target's tag
  const target = (ov?.items ?? []).find((it) => it.kind === "target");
  const items = (ov?.items ?? []).filter((it) => !(target && it !== target && it.kind === "object" && overlap(it.box, target.box) > 0.8));
  return (
    <div className="relative overflow-hidden rounded-xl bg-gray-950">
      <img
        key={nonce}
        src={`${url}/preview?n=${nonce}`}
        alt="D1 camera"
        onError={() => setBroken(true)}
        className="block h-auto min-h-[220px] w-full transition-opacity"
        style={{ opacity: stale ? 0.45 : 1 }}
      />
      {show && (
        <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 ${ov!.width} ${ov!.height}`} preserveAspectRatio="none">
          {[ov!.policy_zone, ov!.person_alert_zone].map((z, i) =>
            z ? (
              <rect key={i} x={z[0] * ov!.width} y={z[1] * ov!.height} width={(z[2] - z[0]) * ov!.width} height={(z[3] - z[1]) * ov!.height}
                fill="none" stroke="#ffc66d" strokeWidth={3 * s} strokeDasharray={`${10 * s} ${8 * s}`} />
            ) : null,
          )}
          {items.map((it, i) => {
            const [x1, y1, x2, y2] = it.box;
            const c = KIND[it.kind] ?? KIND.object;
            const label = it.label ?? "";
            const w = (it.kind === "target" ? 4.8 : 3) * s;
            return (
              <g key={i}>
                {/* a thin dark edge under the pastel line keeps it visible on light backgrounds */}
                <rect x={x1} y={y1} width={x2 - x1} height={y2 - y1} rx={6 * s} fill="none" stroke="rgba(0,0,0,0.35)" strokeWidth={w + 2 * s} />
                <rect x={x1} y={y1} width={x2 - x1} height={y2 - y1} rx={6 * s} fill="none" stroke={c} strokeWidth={w} />
                {label && (
                  <>
                    <rect x={x1} y={Math.max(0, y1 - 24 * s)} width={(label.length * 9 + 12) * s} height={23 * s} fill={c} />
                    <text x={x1 + 6 * s} y={Math.max(0, y1 - 24 * s) + 17 * s} fontSize={16 * s} fill="#07101c" fontFamily="Outfit, sans-serif">
                      {label}
                    </text>
                  </>
                )}
              </g>
            );
          })}
        </svg>
      )}
      {broken && (
        <div className="absolute inset-0 flex items-center justify-center text-sm text-gray-400">Waiting for the D1 camera stream…</div>
      )}
    </div>
  );
}
