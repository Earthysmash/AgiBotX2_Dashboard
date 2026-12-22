import { ExternalLink, Radar, Square } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { getJSON, send } from "../api";
import { Badge, Button, Card, Empty, PageHeader, Segmented } from "../components/ui";
import { errorToast, useApp } from "../context";
import { TeleopPanel } from "../components/TeleopPanel";

/** GET /api/onprem (x2console/onprem.py) */
type OnPremStatus = {
  running: boolean; starting: boolean; ours: boolean; url: string; folder: string; found: boolean;
  version: string | null; mode: string | null; bridge: string | null; maps: number; exit_code: number | null; log: string[];
};
type Sub = "dashboard" | "mapping" | "localization" | "recordings";
const SUBS: { value: Sub; label: string }[] = [
  { value: "dashboard", label: "Dashboard" },
  { value: "mapping", label: "Mapping" },
  { value: "localization", label: "Localization" },
  { value: "recordings", label: "Recordings" },
];

/** X2 On-Prem (our own maps and localization from the LiDAR and leg odometry) inside the console: no second dashboard
 *  to switch to. Started here when it isn't running; the console picks its page and theme through window messages. */
export function OnPrem() {
  const { dark, notify } = useApp();
  const [st, setSt] = useState<OnPremStatus | null>(null);
  const [sub, setSub] = useState<Sub>("dashboard");
  const [src, setSrc] = useState<string | null>(null);     // set once: tabs and theme change by message, no reload
  const frame = useRef<HTMLIFrameElement>(null);
  const tried = useRef(false);
  const origin = st ? new URL(st.url).origin : "";

  const load = useCallback(() => {
    getJSON<OnPremStatus>("/api/onprem").then(setSt).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(load, st?.running ? 5000 : 1500);
    return () => clearInterval(id);
  }, [load, st?.running]);

  // not running: start it once per visit (it only listens to the robot)
  useEffect(() => {
    if (!st || st.running || st.starting || st.ours || tried.current || !st.found) return;
    tried.current = true;
    send("POST", "/api/onprem/start")
      .then(load)
      .catch((e) => notify("error", errorToast(e, "Couldn't start X2 On-Prem")));
  }, [st, load, notify]);

  useEffect(() => {
    if (st?.running && !src) setSrc(`${st.url}/?embed=1&theme=${dark ? "dark" : "light"}#/${sub}`);
  }, [st, src, dark, sub]);

  const post = useCallback((msg: object) => {
    if (origin) frame.current?.contentWindow?.postMessage(msg, origin);
  }, [origin]);
  useEffect(() => post({ type: "x2-theme", dark }), [dark, post]);
  useEffect(() => post({ type: "x2-goto", page: sub }), [sub, post]);
  // links inside On-Prem change its page: follow them on the tabs
  useEffect(() => {
    const on = (e: MessageEvent) => {
      if (origin && e.origin === origin && e.data?.type === "x2-onprem-page" && SUBS.some((s) => s.value === e.data.page)) setSub(e.data.page);
    };
    window.addEventListener("message", on);
    return () => window.removeEventListener("message", on);
  }, [origin]);

  const stop = async () => {
    try {
      await send("POST", "/api/onprem/stop");
      setSrc(null);
      tried.current = true;                                   // stopped on purpose: don't start it again by itself
    } catch (e) {
      notify("error", errorToast(e, "Couldn't stop X2 On-Prem"));
    }
    load();
  };
  const startAgain = () => {
    tried.current = false;
    load();
  };

  const state = !st ? "…" : st.running ? "Running" : st.starting || st.ours ? "Starting…" : "Off";
  const tone = st?.running ? "success" : st?.starting || st?.ours ? "warning" : "light";

  return (
    <>
      <PageHeader title="Maps" />
      <Card className="mb-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400">
            <Radar className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-gray-800 dark:text-white/90">X2 On-Prem - our own maps and localization</p>
            <p className="text-theme-xs text-gray-500 dark:text-gray-400">
              From the LiDAR and the leg odometry, on this PC - needs no AgiBot map licence. Read-only: it only listens to the robot.
            </p>
          </div>
          <Badge tone={tone} dot>{state}</Badge>
          {st?.running && st.bridge && <Badge tone={st.bridge === "connected" || st.bridge === "live" ? "success" : "warning"}>Robot {st.bridge}</Badge>}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <div className="w-full sm:w-[460px]">
            <Segmented value={sub} onChange={setSub} options={SUBS} />
          </div>
          {st?.running && (
            <a href={`${st.url}/#/${sub}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-theme-xs text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-white">
              <ExternalLink className="h-3.5 w-3.5" /> Own tab
            </a>
          )}
          {st?.ours && (
            <Button size="sm" variant="outline" className="sm:ml-auto" onClick={stop}>
              <Square className="h-3.5 w-3.5" /> Stop On-Prem
            </Button>
          )}
        </div>
      </Card>

      {st?.running && src ? (
        <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className={sub === "mapping" || sub === "localization" ? "col-span-12 xl:col-span-8" : "col-span-12"}>
        <iframe
          ref={frame}
          src={src}
          title="X2 On-Prem"
          onLoad={() => {
            post({ type: "x2-theme", dark });
            post({ type: "x2-goto", page: sub });
          }}
          className="w-full rounded-2xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900"
          style={{ height: "calc(100vh - 250px)", minHeight: 560 }}
        />
        </div>
        {(sub === "mapping" || sub === "localization") && (
          <div className="col-span-12 xl:col-span-4">
            <TeleopPanel compact />
          </div>
        )}
        </div>
      ) : (
        <Card className="p-5 sm:p-6">
          {st && !st.found ? (
            <Empty icon={<Radar className="h-6 w-6" />} title="X2 On-Prem not found">
              Expected at {st.folder} (run.py) - set onprem_dir in data\config.json.
            </Empty>
          ) : st && !st.running && !st.starting && !st.ours && tried.current ? (
            <Empty icon={<Radar className="h-6 w-6" />} title="X2 On-Prem is off">
              <Button size="sm" className="mt-3" onClick={startAgain}>Start it</Button>
            </Empty>
          ) : (
            <Empty icon={<Radar className="h-6 w-6 animate-pulse" />} title="Starting X2 On-Prem…">
              It runs on this PC and opens here in a few seconds.
            </Empty>
          )}
          {!!st?.log.length && (
            <pre className="mt-4 max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-gray-900 p-3 font-mono text-[11px] leading-5 text-gray-100">{st.log.join("\n")}</pre>
          )}
        </Card>
      )}
    </>
  );
}
