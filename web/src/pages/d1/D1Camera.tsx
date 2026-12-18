import { useEffect, useState } from "react";
import { getJSON } from "../../api";

type Overlay = {
  ready: boolean; width: number; height: number; age_seconds?: number;
  items?: { box: number[]; kind: string; label?: string }[];
  policy_zone?: number[] | null; person_alert_zone?: number[] | null;
};

// same colours as the D1 dashboard's own overlay
const KIND: Record<string, string> = { object: "#dd79ff", target: "#65f0e6", red: "#ff536b", orange: "#ffad4f", visitor: "#74c8ff" };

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
          {(ov!.items ?? []).map((it, i) => {
            const [x1, y1, x2, y2] = it.box;
            const c = KIND[it.kind] ?? KIND.object;
            const label = it.label ?? "";
            return (
              <g key={i}>
                <rect x={x1} y={y1} width={x2 - x1} height={y2 - y1} fill="none" stroke={c} strokeWidth={(it.kind === "target" ? 4.8 : 3) * s} />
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
