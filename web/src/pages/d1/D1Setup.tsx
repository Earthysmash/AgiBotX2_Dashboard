import { Check, Copy, Play, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { send } from "../../api";
import { Alert, Badge, Button, Card, CardHeader, Input, Label, PageHeader, Segmented } from "../../components/ui";
import { errorToast, useApp } from "../../context";
import { D1_MODES, useD1 } from "../../d1";
import { fmtSecs } from "../../util";

function Cmd({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="relative">
      <pre className="whitespace-pre-wrap break-all rounded-lg bg-gray-900 p-3 pr-11 font-mono text-[12px] leading-5 text-gray-100 dark:bg-gray-950">{text}</pre>
      <button
        type="button"
        title="Copy"
        onClick={() => navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1400);
        })}
        className="absolute right-2 top-2 flex h-7 w-7 items-center justify-center rounded-md bg-white/10 text-gray-300 hover:bg-white/20"
      >
        {done ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
}

export function D1Setup() {
  const { service, refresh } = useD1();
  const { state, confirm, notify } = useApp();
  const [mode, setMode] = useState<"full" | "follow" | "preview">("full");
  const [imgsz, setImgsz] = useState(640);
  const [source, setSource] = useState("rtsp://127.0.0.1:18554/test");
  const [busy, setBusy] = useState<"" | "starting" | "stopping">("");
  const d = service?.defaults;
  useEffect(() => {
    if (!d) return;
    setMode(d.d1_mode as "full" | "follow" | "preview");
    setImgsz(d.d1_imgsz);
    setSource(d.d1_source);
  }, [d?.d1_mode, d?.d1_imgsz, d?.d1_source]); // eslint-disable-line react-hooks/exhaustive-deps

  // keep the newest server output in view, like a terminal
  const logRef = useRef<HTMLPreElement>(null);
  const lastLine = service?.log?.[service.log.length - 1];
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lastLine]);

  const ssh = d?.d1_ssh ?? "firefly@192.168.234.1";
  const direct = source.includes("192.168.234.1");
  const tunnel = `ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=2 -o ServerAliveCountMax=3 ${direct ? "" : "-L 18554:127.0.0.1:8554 "}-R 18081:127.0.0.1:8080 ${ssh}`;

  const start = async () => {
    const m = D1_MODES.find((x) => x.value === mode)!;
    const ok = await confirm({
      title: `Start the D1 server: ${m.label}?`,
      lines: [
        `Runs your D1 software on this PC: ${m.hint}.`,
        `Camera: ${source}${mode === "preview" ? "" : ` · image size ${imgsz}`}.`,
        "If robot_follow.py is already running on the D1 with --enable-motion, it connects to this server. Keep the physical remote stop ready.",
      ],
      ok: "Start",
    });
    if (!ok) return;
    setBusy("starting");
    try {
      const r = await send("POST", "/api/d1/service/start", { mode, imgsz, source }, true);
      notify("success", r.message);
    } catch (e) {
      notify("error", errorToast(e, "Couldn't start the D1 server"));
    }
    setBusy("");
    refresh();
  };

  const stop = async () => {
    if (!(await confirm({ title: "Stop the D1 server?", lines: ["It first sends STOP (motion permission off), then closes. The robot bridge then sees the dashboard gone and stops sending velocity."], ok: "Stop server", danger: true }))) return;
    setBusy("stopping");
    try {
      const r = await send("POST", "/api/d1/service/stop", {});
      notify("success", r.message);
    } catch (e) {
      notify("error", errorToast(e, "Couldn't stop the D1 server"));
    }
    setBusy("");
    refresh();
  };

  const running = !!service?.running;
  return (
    <>
      <PageHeader title="D1 Setup" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-6">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title={
                <span className="flex flex-wrap items-center gap-2">
                  1 · D1 server on this PC
                  <Badge tone={running ? "success" : service?.external ? "info" : "light"} dot>
                    {running ? `running · ${service?.mode}` : service?.external ? "running outside the console" : "stopped"}
                  </Badge>
                </span>
              }
              subtitle="Camera, detection and the link the robot bridge talks to (your d1 folder, unchanged)"
            />
            <Label>What to run</Label>
            <Segmented value={mode} onChange={setMode} options={D1_MODES.map((m) => ({ value: m.value, label: m.label, disabled: running }))} />
            <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">{D1_MODES.find((m) => m.value === mode)?.hint}</p>
            <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <Label htmlFor="d1src">Camera source</Label>
                <Input id="d1src" value={source} disabled={running} onChange={(e) => setSource(e.target.value)} />
                <div className="mt-1.5 flex gap-2 text-theme-xs">
                  <button type="button" disabled={running} className="text-brand-500 disabled:opacity-40" onClick={() => setSource("rtsp://127.0.0.1:18554/test")}>through the SSH tunnel</button>
                  <span className="text-gray-400">·</span>
                  <button type="button" disabled={running} className="text-brand-500 disabled:opacity-40" onClick={() => setSource("rtsp://192.168.234.1:8554/test")}>direct on the D1 Wi-Fi</button>
                </div>
              </div>
              <div>
                <Label htmlFor="d1img">Image size</Label>
                <Segmented value={String(imgsz)} onChange={(v) => setImgsz(Number(v))} options={["320", "640"].map((v) => ({ value: v, label: v, disabled: running || mode === "preview" }))} />
              </div>
            </div>
            <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
              <span className="min-w-0 break-all text-theme-xs text-gray-500 dark:text-gray-400">
                {running && service?.started ? `pid ${service.pid} · ${fmtSecs((state?.now ?? Date.now() / 1000) - service.started)}` : `Python: ${service?.python ?? "…"}`}
              </span>
              {running ? (
                <Button variant="danger" onClick={stop} disabled={!!busy}>
                  <Square className="h-4 w-4" /> {busy === "stopping" ? "Stopping…" : "Stop server"}
                </Button>
              ) : (
                <Button onClick={start} disabled={!!busy || !!service?.external}>
                  <Play className="h-4 w-4" /> {busy === "starting" ? "Starting… (checking Python packages)" : "Start server"}
                </Button>
              )}
            </div>
            {service?.external && (
              <Alert variant="info" title="A D1 server is already running" className="mt-4">
                Started outside the console (e.g. python live_demo.py in a terminal). The console uses it as it is.
              </Alert>
            )}
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Server output" subtitle="Also saved to data\d1-server.log" />
            <pre ref={logRef} className="custom-scrollbar h-72 overflow-auto rounded-lg bg-gray-50 p-3 font-mono text-[11px] leading-5 text-gray-700 dark:bg-white/[0.03] dark:text-gray-300">
              {(service?.log ?? []).join("\n") || "No output yet."}
            </pre>
          </Card>
        </div>

        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-6">
          <Card className="p-5 sm:p-6">
            <CardHeader title="2 · SSH tunnel (PC terminal, keep open)" subtitle="Camera to the PC (-L) and the D1 bridge back to this server (-R) · you type the D1 password" />
            <Cmd text={tunnel} />
            <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
              Check the direct camera first: <code>Test-NetConnection 192.168.234.1 -Port 8554</code> — if True, choose “direct on the D1 Wi-Fi” and the -L part is left out.
            </p>
          </Card>
          <Card className="p-5 sm:p-6">
            <CardHeader title="3 · Robot bridge on the D1" subtitle={`ssh ${ssh}, then (stand the robot and give SDK control first)`} />
            <Label>Check without moving</Label>
            <Cmd text="bash /home/firefly/d1-follow/run_follow.sh --check" />
            <div className="mt-4">
              <Label>Follow / Teleop selectable from the panel</Label>
              <Cmd text="bash /home/firefly/d1-follow/run_follow.sh --enable-motion --selectable --dashboard http://127.0.0.1:18081" />
            </div>
            <div className="mt-4">
              <Label>Teleop only</Label>
              <Cmd text="bash /home/firefly/d1-follow/run_follow.sh --enable-motion --teleop --dashboard http://127.0.0.1:18081" />
            </div>
            <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
              From d1\RUN_FOLLOW_TH.md. Ctrl+C on the D1 sends zero velocity and closes the bridge; never run two bridges at once.
            </p>
          </Card>
        </div>
      </div>
    </>
  );
}
