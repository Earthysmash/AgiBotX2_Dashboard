import { BellOff, BellRing, Siren, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { send, type ScreeningAlert } from "../api";
import { errorToast, useApp } from "../context";

const MUTE_KEY = "x2-red-alarm-muted";

/** A two-tone alarm from the browser itself (no sound file): every 1.6 s while an alert rings and sound is on.
 *  Browsers only play sound after the page was clicked once; until then the banner says so. */
function useAlarm(ringing: boolean, muted: boolean) {
  const ctx = useRef<AudioContext | null>(null);
  const [blocked, setBlocked] = useState(false);
  useEffect(() => {
    if (!ringing || muted) return;
    const beep = () => {
      try {
        ctx.current ??= new AudioContext();
        const ac = ctx.current;
        if (ac.state === "suspended") void ac.resume();
        setBlocked(ac.state !== "running");
        if (ac.state !== "running") return;
        [880, 660, 880].forEach((f, i) => {
          const o = ac.createOscillator();
          const g = ac.createGain();
          o.type = "square";
          o.frequency.value = f;
          const t = ac.currentTime + i * 0.22;
          g.gain.setValueAtTime(0.0001, t);
          g.gain.exponentialRampToValueAtTime(0.12, t + 0.02);
          g.gain.exponentialRampToValueAtTime(0.0001, t + 0.2);
          o.connect(g).connect(ac.destination);
          o.start(t);
          o.stop(t + 0.21);
        });
      } catch {
        setBlocked(true);
      }
    };
    beep();
    const id = setInterval(beep, 1600);
    return () => clearInterval(id);
  }, [ringing, muted]);
  return blocked;
}

/** RED: a knife or gun seen by the D1's weapon model (or a thing the screening rules set to red). On every page,
 *  whichever robot is selected, until someone answers it here or reviews it in the D1 panel. */
export function RedAlertBanner() {
  const { state, notify, refresh } = useApp();
  const alerts: ScreeningAlert[] = state?.screening?.alerts ?? [];
  const [muted, setMuted] = useState(() => {
    try {
      return localStorage.getItem(MUTE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [busy, setBusy] = useState(false);
  const blocked = useAlarm(alerts.length > 0, muted);
  if (!alerts.length) return null;
  const a = alerts[alerts.length - 1];
  const img = a.source === "d1" ? `${state?.d1_url ?? ""}${a.evidence}` : a.evidence;
  // every thing still ringing, counted: "ปืน ×3 · มีด" (a count only when more than one)
  const counts = new Map<string, number>();
  for (const x of alerts) counts.set(thingName(x.label), (counts.get(thingName(x.label)) ?? 0) + 1);
  const things = [...counts].map(([n, c]) => (c > 1 ? `${n} ×${c}` : n)).join(" · ");

  const answer = async (verdict?: "confirmed" | "false_alarm") => {
    setBusy(true);
    try {
      await send("POST", `/api/screening/alerts/${a.id}/ack`, verdict ? { verdict } : {});
      refresh();
    } catch (e) {
      notify("error", errorToast(e, "Couldn't answer the alert"));
    }
    setBusy(false);
  };
  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    try {
      localStorage.setItem(MUTE_KEY, next ? "1" : "0");
    } catch {
      /* not remembered */
    }
  };

  return (
    <div role="alert" className="border-b border-[#fca5a5] bg-[#fee2e2] text-[#7f1d1d] shadow-theme-md dark:border-[#fca5a5]/40 dark:bg-[#3b1d1d] dark:text-[#fecaca]">
      <div className="mx-auto flex max-w-(--breakpoint-2xl) flex-wrap items-center gap-4 px-4 py-3 md:px-6">
        <span className="flex h-12 w-12 shrink-0 animate-pulse items-center justify-center rounded-full bg-[#fca5a5] text-[#7f1d1d] ring-4 ring-[#fca5a5]/40">
          <Siren className="h-7 w-7" />
        </span>
        <a href={img} target="_blank" rel="noreferrer" className="shrink-0" title="เปิดภาพหลักฐาน">
          <img src={img} alt="" className="h-16 w-24 rounded-lg bg-black/10 object-cover ring-2 ring-[#fca5a5]" onError={(e) => ((e.target as HTMLImageElement).style.visibility = "hidden")} />
        </a>
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-lg font-bold leading-tight">
            <span className="rounded-md border-2 border-[#f87171] bg-white/70 px-2 py-0.5 text-base tracking-wide dark:bg-black/20">สถานะ: แดง</span>
            <span>พบ{a.source === "d1" ? "วัตถุคล้ายอาวุธ" : "ของที่ตั้งเป็นแดง"}: {things}</span>
          </p>
          <p className="mt-0.5 text-sm opacity-80">
            ล่าสุด {new Date(a.time * 1000).toLocaleTimeString()} · {a.source === "d1" ? "กล้อง D1 (โมเดลอาวุธ)" : "กฎ Screening"}
            {a.confidence != null && ` · score ${a.confidence}`} · ยังไม่ยืนยันว่าเป็นของจริง และไม่ระบุว่าใครถือ — ดูภาพก่อน
            {blocked && !muted && " · คลิกที่ใดก็ได้บนหน้าเพื่อให้เสียงเตือนดัง"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button disabled={busy} onClick={() => answer("confirmed")} className="rounded-lg bg-[#f87171] px-3 py-2 text-sm font-semibold text-white shadow-theme-xs hover:bg-[#ef4444] disabled:opacity-60">
            ยืนยันเหตุการณ์
          </button>
          <button disabled={busy} onClick={() => answer("false_alarm")} className="rounded-lg border border-[#f87171] bg-white/60 px-3 py-2 text-sm font-semibold hover:bg-white dark:bg-transparent dark:hover:bg-white/10 disabled:opacity-60">
            แจ้งเตือนผิด
          </button>
          <button disabled={busy} onClick={() => answer()} title="รับทราบ - หยุดเตือน (ไม่บันทึกผลตรวจ)" className="rounded-lg p-2 hover:bg-[#fca5a5]/40 disabled:opacity-60">
            <X className="h-5 w-5" />
          </button>
          <button onClick={toggleMute} title={muted ? "ปิดเสียงเตือนอยู่ - คลิกเพื่อเปิด" : "เปิดเสียงเตือนอยู่ - คลิกเพื่อปิด"} className="rounded-lg p-2 hover:bg-[#fca5a5]/40">
            {muted ? <BellOff className="h-5 w-5" /> : <BellRing className="h-5 w-5" />}
          </button>
        </div>
      </div>
    </div>
  );
}

/** The D1 weapon model's labels (and screening items set to red) in Thai. */
function thingName(label: string) {
  const l = label.toLowerCase();
  if (["gun", "pistol", "handgun", "firearm", "rifle"].includes(l)) return "ปืน";
  if (l === "knife") return "มีด";
  const th: Record<string, string> = { balaclava: "ไอ้โม่ง", face_mask: "หน้ากาก", helmet: "หมวกกันน็อค", sunglasses: "แว่นดำ", hat: "หมวก", glasses: "แว่นสายตา" };
  return l.split(", ").map((x) => th[x] ?? x).join(", ");
}
