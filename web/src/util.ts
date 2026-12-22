export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export const fmt = (v: number | null | undefined, digits = 1) => (v === null || v === undefined ? "—" : v.toFixed(digits));
export const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);
export const deg = (rad: number) => (rad * 180) / Math.PI;

/** Shown inside the AgiBot Console's On-Prem page (?embed=1): no sidebar or header of its own; the console picks the
 *  page and the theme by window messages, and hears which page is shown. */
export const EMBEDDED = new URLSearchParams(window.location.search).get("embed") === "1";
/** ?view=map | 3d: only that view (a card of the console) */
export const EMBED_VIEW = new URLSearchParams(window.location.search).get("view");
/** Only the console on this PC may steer an embedded page. */
export const fromConsole = (origin: string) => {
  try {
    return ["localhost", "127.0.0.1"].includes(new URL(origin).hostname);
  } catch {
    return false;
  }
};
