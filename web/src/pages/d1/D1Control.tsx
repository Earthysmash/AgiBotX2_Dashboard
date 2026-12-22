import { ExternalLink, ScanFace, Square, VideoOff } from "lucide-react";
import { useEffect, useState } from "react";
import { send } from "../../api";
import { D1TeleopPanel } from "../../components/D1TeleopPanel";
import { Alert, Badge, Button, Card, CardHeader, PageHeader } from "../../components/ui";
import { errorToast, useApp } from "../../context";
import { useD1 } from "../../d1";
import { TIER_HEX, TIER_LABEL, useScreening } from "../../screening";
import type { ScreeningTier } from "../../api";
import { LiveFrame } from "./D1Screening";

/** Walk the D1 and watch what it sees at the same time: the Teleop panel (same keys and pad as the X2's), and the
 *  camera with the console's screening boxes on it (attire tiers + the console's weapon model). */
export function D1Control() {
  const { up, url } = useD1();
  const { notify } = useApp();
  const { data, reload } = useScreening();
  const [busy, setBusy] = useState(false);
  const [nonce, setNonce] = useState(0);
  const [broken, setBroken] = useState(false);
  const detecting = !!data?.on;
  const running = detecting && data?.status === "running";
  // reconnect the plain camera stream after the D1 server restarts; a failed stream retries every 5 s
  useEffect(() => {
    if (up) {
      setBroken(false);
      setNonce((n) => n + 1);
    }
  }, [up]);
  useEffect(() => {
    if (!broken || !up) return;
    const id = setTimeout(() => {
      setBroken(false);
      setNonce((n) => n + 1);
    }, 5000);
    return () => clearTimeout(id);
  }, [broken, up]);

  const toggle = async () => {
    setBusy(true);
    try {
      if (detecting) await send("POST", "/api/screening/stop");
      else await send("POST", "/api/screening/start", { source: "d1" });
    } catch (e) {
      notify("error", errorToast(e, detecting ? "Couldn't stop detecting" : "Couldn't start detecting"));
    }
    setBusy(false);
    reload();
  };
  const now: Record<string, number> = { green: 0, yellow: 0, orange: 0, red: 0 };
  for (const p of data?.people ?? []) now[p.tier] += 1;

  return (
    <>
      <PageHeader title="Teleop">
        {up && (
          <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-theme-sm font-medium text-brand-500 hover:text-brand-600">
            D1 panel <ExternalLink className="h-4 w-4" />
          </a>
        )}
      </PageHeader>
      <Alert variant="warning" title="The D1 walks while you hold a key - it does not avoid obstacles" className="mb-6">
        Clear the area and keep the D1 remote in hand: it has the emergency stop. The red STOP in the top bar also stops the D1.
      </Alert>
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 xl:col-span-5">
          <D1TeleopPanel up={up} />
        </div>
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Camera + detection"
              subtitle={running ? "Screening boxes on the D1 camera: tiers by what people wear, red for a gun or knife" : "The D1 camera - turn detection on to see the boxes while you walk"}
              right={
                <Button size="sm" variant={detecting ? "outline" : "primary"} disabled={busy || (!detecting && !up)} onClick={toggle}>
                  {detecting ? <><Square className="h-4 w-4" /> Stop detecting</> : <><ScanFace className="h-4 w-4" /> Detect</>}
                </Button>
              }
            />
            <div className="relative overflow-hidden rounded-xl bg-gray-950">
              {detecting ? (
                <LiveFrame on={detecting} />
              ) : up && !broken ? (
                <img src={`${url}/preview?n=${nonce}`} alt="D1 camera" onError={() => setBroken(true)} className="block h-auto min-h-[260px] w-full object-contain" />
              ) : (
                <div className="flex min-h-[260px] flex-col items-center justify-center px-6 py-10 text-center">
                  <span className="mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-white/10 text-gray-300">
                    <VideoOff className="h-6 w-6" />
                  </span>
                  <p className="text-sm font-medium text-white/90">{up ? "No picture from the D1 camera yet" : "No D1 camera"}</p>
                  <p className="mt-1 max-w-sm text-sm text-gray-400">
                    {up
                      ? "The D1 server is up but sends no picture: check the camera source in D1 → Setup (on the D1 Wi-Fi: “direct on the D1 Wi-Fi”). Retrying every 5 s."
                      : "Start the D1 server in D1 → Setup (on the D1 Wi-Fi: camera source “direct on the D1 Wi-Fi”)."}
                  </p>
                </div>
              )}
              {detecting && !running && (
                <div className="absolute inset-x-0 bottom-0 bg-black/60 px-4 py-2 text-theme-sm text-white">{data?.detail || "Starting…"}</div>
              )}
            </div>
            {running && (
              <div className="mt-4 grid grid-cols-4 gap-2">
                {(["green", "yellow", "orange", "red"] as ScreeningTier[]).map((t) => (
                  <div key={t} className="rounded-xl bg-gray-50 p-2 text-center dark:bg-white/[0.03]">
                    <p className="text-xl font-bold" style={{ color: TIER_HEX[t] }}>{now[t]}</p>
                    <p className="text-theme-xs text-gray-500 dark:text-gray-400">{TIER_LABEL[t]}</p>
                  </div>
                ))}
              </div>
            )}
            {running && (
              <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
                <Badge tone="success" dot>{data?.fps} pictures/s</Badge> · weapon model {data?.weapons_model ?? "-"} · more in D1 → Screening
              </p>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
