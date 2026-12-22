import { Play, RotateCcw, Save, ScanFace, Square } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { send, type ScreeningTier } from "../../api";
import { Alert, Badge, Button, Card, CardHeader, Empty, Input, Label, PageHeader, Segmented, Toggle, type Tone } from "../../components/ui";
import { errorToast, useApp } from "../../context";
import {
  ITEM_LABEL, ITEMS, RED_SOURCES, TIER_CLS, TIER_HEX, TIER_LABEL, TIER_MEANING, TIERS, WEAPON_ITEMS, itemText, useScreening, type RedSource,
  type ScreeningEvent, type ScreeningRules,
} from "../../screening";
import { cx } from "../../util";

const STATUS: Record<string, { tone: Tone; text: string }> = {
  off: { tone: "light", text: "Off" }, starting: { tone: "info", text: "Starting" }, waiting: { tone: "warning", text: "Waiting for camera" },
  running: { tone: "success", text: "Running" }, error: { tone: "error", text: "Error" },
};
const DEFAULTS: Pick<ScreeningRules, "items" | "combo"> = {
  items: {
    sunglasses: { tier: "yellow", conceals: true }, glasses: { tier: "green", conceals: false }, hat: { tier: "yellow", conceals: false },
    helmet: { tier: "yellow", conceals: true }, face_mask: { tier: "yellow", conceals: true }, balaclava: { tier: "orange", conceals: true },
    gun: { tier: "red", conceals: false }, knife: { tier: "red", conceals: false },
  },
  combo: 2,
};

// the tier-rules row on a wide card: thing | tier (four choices) | hides the face | score - a phone stacks them instead
const RULE_ROW = "@xl:grid @xl:grid-cols-[minmax(0,1fr)_18.5rem_4.5rem_5.5rem] @xl:gap-3";

/** The newest analysed picture (tier boxes drawn by the console), fetched one after another - about 6 a second. */
export function LiveFrame({ on }: { on: boolean }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    if (!on) {
      setSrc(null);
      return;
    }
    let gone = false;
    let last: string | null = null;
    const loop = async () => {
      while (!gone) {
        const t0 = performance.now();
        try {
          const r = await fetch(`/api/screening/frame.jpg?t=${Date.now()}`, { cache: "no-store" });
          if (r.ok && !gone) {
            const url = URL.createObjectURL(await r.blob());
            setSrc(url);
            if (last) URL.revokeObjectURL(last);
            last = url;
          }
        } catch {
          /* console busy or restarting: keep the last picture */
        }
        await new Promise((res) => setTimeout(res, Math.max(60, 160 - (performance.now() - t0))));
      }
    };
    void loop();
    return () => {
      gone = true;
      if (last) URL.revokeObjectURL(last);
    };
  }, [on]);
  return src ? (
    <img src={src} alt="Screening view" className="block h-auto w-full" />
  ) : (
    <div className="flex min-h-[260px] items-center justify-center text-theme-sm text-gray-400">Waiting for the first analysed picture…</div>
  );
}

function TierPill({ tier, children }: { tier: ScreeningTier; children?: ReactNode }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-theme-xs font-semibold", TIER_CLS[tier])}>
      <span className="h-2 w-2 rounded-full ring-1 ring-black/15" style={{ background: TIER_HEX[tier] }} />
      {children ?? TIER_LABEL[tier]}
    </span>
  );
}

/** Visitor screening on the D1 camera: tiers by what people wear (green/yellow/orange) + red alerts for weapons. */
export function D1Screening() {
  const { data, failed, reload } = useScreening();
  const { notify, state } = useApp();
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<string | null>(null);
  const [draft, setDraft] = useState<ScreeningRules | null>(null);

  useEffect(() => {
    if (data && draft === null) setDraft(data.rules);
    if (data && source === null) setSource(data.source);
  }, [data, draft, source]);

  const st = STATUS[data?.status ?? "off"] ?? STATUS.off;
  const dirty = !!(data && draft && JSON.stringify(draft) !== JSON.stringify(data.rules));

  const power = async (on: boolean) => {
    setBusy(true);
    try {
      if (on) await send("POST", "/api/screening/start", { source: source || "d1" });
      else await send("POST", "/api/screening/stop");
      notify("success", on ? "Screening is on" : "Screening is off");
    } catch (e) {
      notify("error", errorToast(e, on ? "Couldn't start screening" : "Couldn't stop screening"));
    }
    setBusy(false);
    reload();
  };

  const saveRules = async () => {
    if (!draft) return;
    setBusy(true);
    try {
      await send("POST", "/api/screening/rules", draft);
      notify("success", "Screening rules saved - they apply from the next picture");
      setDraft(null);
    } catch (e) {
      notify("error", errorToast(e, "Couldn't save the screening rules"));
    }
    setBusy(false);
    reload();
  };

  const setRedSource = async (red_source: RedSource) => {
    try {
      await send("POST", "/api/screening/red-source", { red_source });
      reload();
    } catch (e) {
      notify("error", errorToast(e, "Couldn't change where red alerts come from"));
    }
  };

  const review = async (e: ScreeningEvent, verdict: "confirmed" | "false_alarm") => {
    try {
      await send("POST", `/api/screening/events/${e.id}/review`, { verdict });
      reload();
    } catch (err) {
      notify("error", errorToast(err, "Couldn't save the review"));
    }
  };

  const setItem = (item: keyof ScreeningRules["items"], patch: Partial<{ tier: ScreeningTier; conceals: boolean }>) =>
    setDraft((d) => (d ? { ...d, items: { ...d.items, [item]: { ...d.items[item], ...patch } } } : d));

  const now: Record<string, number> = { green: 0, yellow: 0, orange: 0, red: 0 };
  for (const p of data?.people ?? []) now[p.tier] += 1;
  const live = data?.on && data.status === "running";

  return (
    <>
      <PageHeader title="Screening">
        <Badge tone={st.tone} dot>{st.text}</Badge>
        {data?.on ? (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => power(false)}>
            <Square className="h-4 w-4" /> Stop
          </Button>
        ) : (
          <Button size="sm" disabled={busy || !data} onClick={() => power(true)}>
            <Play className="h-4 w-4" /> Start screening
          </Button>
        )}
      </PageHeader>

      {failed && <Alert variant="error" title="The console server is not answering" className="mb-6" />}
      {data && !data.model_found && (
        <Alert variant="warning" title="The screening model is not on this PC" className="mb-6">
          Build it with the scripts in tools\screening (README.md there): the console looks for data\models\screening\screening.onnx.
        </Alert>
      )}
      {data?.status === "error" && data.detail && <Alert variant="error" title="Screening stopped" className="mb-6">{data.detail}</Alert>}

      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-8">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Live view"
              subtitle="What the screening model sees in the D1 camera: each person boxed in their tier colour, with what they wear"
              right={live ? <span className="text-theme-xs text-gray-500 dark:text-gray-400">{data!.fps} pictures/s · {data!.infer_ms} ms each</span> : undefined}
            />
            <div className="relative overflow-hidden rounded-xl bg-gray-950">
              {data?.on ? (
                <LiveFrame on={!!data?.on} />
              ) : (
                <div className="flex min-h-[260px] flex-col items-center justify-center px-6 py-10 text-center">
                  <span className="mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-white/10 text-gray-300">
                    <ScanFace className="h-6 w-6" />
                  </span>
                  <p className="text-sm font-medium text-white/90">Screening is off</p>
                  <p className="mt-1 max-w-sm text-sm text-gray-400">
                    Start the D1 server first (D1 → Setup, "Detection + events" keeps the weapon model on), then press Start screening.
                  </p>
                </div>
              )}
              {data?.on && data.status !== "running" && (
                <div className="absolute inset-x-0 bottom-0 bg-black/60 px-4 py-2 text-theme-sm text-white">{data.detail || st.text}</div>
              )}
            </div>
            <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
              {TIERS.map((t) => (
                <div key={t} className="rounded-xl bg-gray-50 p-3 dark:bg-white/[0.03]">
                  <TierPill tier={t} />
                  <p className="mt-1.5 text-theme-xs text-gray-500 dark:text-gray-400">{TIER_MEANING[t]}</p>
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Tier rules"
              subtitle="Which tier each thing gives - try other priorities here; they apply from the next picture"
              right={
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" disabled={!draft} onClick={() => setDraft((d) => (d ? { ...d, ...DEFAULTS, items: { ...DEFAULTS.items } } : d))}>
                    <RotateCcw className="h-4 w-4" /> Defaults
                  </Button>
                  <Button size="sm" disabled={!dirty || busy} onClick={saveRules}>
                    <Save className="h-4 w-4" /> Save
                  </Button>
                </div>
              }
            />
            {draft && (
              <>
                {/* One row per thing while the card is wide (a table); on a phone each thing is a small block - name,
                    then the tier, then "hides the face" and the score side by side - so nothing runs off the screen.
                    The layout follows the card's own width (container query), not the window's. */}
                <div className="@container text-theme-sm">
                  <div className={cx(RULE_ROW, "hidden border-b border-gray-100 py-2 text-theme-xs font-medium text-gray-500 @xl:grid dark:border-gray-800 dark:text-gray-400")}>
                    <span>Thing worn</span>
                    <span>Tier</span>
                    <span>Hides the face</span>
                    <span>Min. score</span>
                  </div>
                  <div className="divide-y divide-gray-100 dark:divide-gray-800">
                    {ITEMS.map((item) => {
                      const weapon = WEAPON_ITEMS.includes(item);
                      return (
                        <div key={item} className={cx(RULE_ROW, "grid grid-cols-2 items-center gap-x-3 gap-y-2 py-3 @xl:py-2.5")}>
                          <span className="col-span-2 font-medium text-gray-800 @xl:col-span-1 dark:text-white/90">{ITEM_LABEL[item]}</span>
                          <div className="col-span-2 @xl:col-span-1">
                            <Segmented
                              value={draft.items[item].tier}
                              onChange={(v) => setItem(item, { tier: v })}
                              options={TIERS.map((t) => ({ value: t, label: <span className="flex items-center justify-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: TIER_HEX[t] }} />{TIER_LABEL[t]}</span> }))}
                            />
                          </div>
                          <div className="flex items-center gap-2">
                            {weapon ? (
                              <span className="text-theme-xs text-gray-400">—</span>
                            ) : (
                              <Toggle
                                on={draft.items[item].conceals}
                                onChange={(v) => setItem(item, { conceals: v })}
                                label={<span className="text-theme-xs font-normal text-gray-500 @xl:hidden dark:text-gray-400">Hides the face</span>}
                              />
                            )}
                          </div>
                          <label className="flex items-center justify-end gap-2 @xl:justify-start">
                            <span className="whitespace-nowrap text-theme-xs text-gray-500 @xl:hidden dark:text-gray-400">Min. score</span>
                            <Input
                              type="number" min={0.05} max={0.95} step={0.05} className="h-9 w-20"
                              value={draft.scores[item] ?? (weapon ? 0.65 : 0.4)}
                              onChange={(e) => setDraft((d) => (d ? { ...d, scores: { ...d.scores, [item]: Number(e.target.value) } } : d))}
                            />
                          </label>
                        </div>
                      );
                    })}
                  </div>
                </div>
                <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div>
                    <Label>Face hidden by this many things → orange (0 = off)</Label>
                    <Input type="number" min={0} max={6} value={draft.combo} onChange={(e) => setDraft({ ...draft, combo: Number(e.target.value) })} />
                  </div>
                  <div>
                    <Label>Counts after seen in … of the last {draft.window} looks</Label>
                    <Input type="number" min={1} max={draft.window} value={draft.confirm} onChange={(e) => setDraft({ ...draft, confirm: Number(e.target.value) })} />
                  </div>
                  <div>
                    <Label>Keeps counting for (seconds) after it is gone</Label>
                    <Input type="number" min={0} max={30} step={0.5} value={draft.hold_s} onChange={(e) => setDraft({ ...draft, hold_s: Number(e.target.value) })} />
                  </div>
                </div>
                <p className="mt-4 text-theme-xs text-gray-500 dark:text-gray-400">
                  ปืน / มีดในตารางนี้มาจากโมเดลอาวุธใหม่ของ console (ถ้ามีในเครื่อง) - เลือกได้ในการ์ด "เตือนแดงมาจาก" ว่าจะใช้โมเดลนี้หรือ event ของ D1
                  (models/best.pt). ของที่ตั้งเป็นแดงจะขึ้นแถบเตือนแดงด้วย ระดับบอกแค่สิ่งที่กล้องเห็น ไม่ระบุตัวคนหรือเจตนา
                </p>
              </>
            )}
          </Card>
        </div>

        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-4">
          <Card className="p-5 sm:p-6">
            <CardHeader title="In view now" subtitle={live ? `${data!.people.length} people` : "-"} />
            <div className="grid grid-cols-3 gap-3">
              {(["green", "yellow", "orange"] as ScreeningTier[]).map((t) => (
                <div key={t} className="rounded-xl bg-gray-50 p-3 text-center dark:bg-white/[0.03]">
                  <p className="text-2xl font-bold" style={{ color: TIER_HEX[t] }}>{now[t]}</p>
                  <p className="text-theme-xs text-gray-500 dark:text-gray-400">{TIER_LABEL[t]}</p>
                </div>
              ))}
            </div>
            <ul className="mt-4 space-y-2">
              {(data?.people ?? []).map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-2 text-theme-sm">
                  <span className="text-gray-500 dark:text-gray-400">#{p.id}</span>
                  <span className="min-w-0 flex-1 truncate text-gray-800 dark:text-white/90">{itemText(p.items)}</span>
                  <TierPill tier={p.tier} />
                </li>
              ))}
            </ul>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader
              title="เตือนแดง (ปืน / มีด) มาจาก"
              subtitle={data?.weapons_model ? `โมเดลใหม่: ${data.weapons_model}` : "ยังไม่มีโมเดลอาวุธใหม่ในเครื่อง - ใช้ event ของ D1"}
            />
            <Segmented
              value={(data?.red_source ?? "auto") as RedSource}
              onChange={(v) => setRedSource(v)}
              options={RED_SOURCES.map((o) => ({ value: o.value, label: o.label, disabled: o.value !== "d1" && !data?.weapons_model }))}
            />
            <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
              {RED_SOURCES.find((o) => o.value === (data?.red_source ?? "auto"))?.hint}
            </p>
            <p className="mt-2 text-theme-sm text-gray-700 dark:text-gray-300">
              ตอนนี้: {data?.red_now === "console" ? "โมเดลใหม่ของ console" : data?.red_now === "both" ? "ทั้งสองแหล่ง" : "event ของ D1 (models/best.pt)"}
            </p>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Source" subtitle="Where screening reads pictures" />
            <Label>Camera</Label>
            <div className="flex gap-2">
              <Input value={source ?? ""} onChange={(e) => setSource(e.target.value)} placeholder="d1" disabled={data?.on} />
              <Button size="sm" variant="outline" disabled={data?.on} onClick={() => setSource("d1")}>D1</Button>
            </div>
            <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
              d1 = the D1 server's camera ({state?.d1_url ?? "http://127.0.0.1:8080"}/preview). For a test without the robot: a video file path,
              or a webcam number (0).
            </p>
            <dl className="mt-4 divide-y divide-gray-100 text-theme-sm dark:divide-gray-800">
              {[
                ["Model", data?.model ?? "—"],
                ["Red alerts from the D1", data?.red_watch ? "watching /api/events" : "D1 server not answering"],
                ["Session events", data ? `${data.totals.yellow} yellow · ${data.totals.orange} orange · ${data.totals.red} red` : "—"],
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4 py-2.5">
                  <dt className="text-gray-500 dark:text-gray-400">{k}</dt>
                  <dd className="text-right font-medium text-gray-800 dark:text-white/90">{v}</dd>
                </div>
              ))}
            </dl>
          </Card>
        </div>

        <div className="col-span-12">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Events" subtitle="Each time a person rises to yellow, orange or red - with the picture at that moment" />
            {!data?.events.length ? (
              <Empty icon={<ScanFace className="h-6 w-6" />} title="No events yet" />
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                {data.events.slice(0, 24).map((e) => (
                  <article key={e.id} className="overflow-hidden rounded-2xl border border-gray-200 dark:border-gray-800">
                    <img src={`/api/screening/events/${e.id}.jpg`} alt="Snapshot unavailable" className="block h-40 w-full bg-gray-950 object-contain" />
                    <div className="p-3">
                      <div className="flex items-center justify-between gap-2">
                        <TierPill tier={e.tier} />
                        <span className="text-theme-xs text-gray-500 dark:text-gray-400">{new Date(e.time * 1000).toLocaleString()}</span>
                      </div>
                      {e.items.length > 0 && <p className="mt-2 text-theme-sm text-gray-800 dark:text-white/90">{itemText(e.items)}</p>}
                      {e.review !== "noted" && (
                        <div className="mt-2 flex gap-2">
                          <Button size="sm" variant={e.review === "confirmed" ? "primary" : "outline"} onClick={() => review(e, "confirmed")}>ยืนยัน</Button>
                          <Button size="sm" variant={e.review === "false_alarm" ? "primary" : "outline"} onClick={() => review(e, "false_alarm")}>แจ้งเตือนผิด</Button>
                        </div>
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
