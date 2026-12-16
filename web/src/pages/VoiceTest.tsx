// Voice test on the Assistant page - no walking. "Speak": the robot says a sentence with its own text-to-speech
// (PlayTts) and the console follows /interaction/tts_status. "Listen": the console records the robot's microphones
// for a few seconds, cleans the sound up (voicefx: gaps patched, 4 mics together, noise cut, highs lifted), turns
// it into Thai text on this PC (Whisper) and shows which room it would lead to. The same words are also run through
// the sound as it arrived (and AgiBot's own cleaned sound when its assistant was listening), to hear and compare.
// "This PC's mic": the browser records this PC's microphone and the console transcribes it the same way - for trying
// the words without the robot. Everything heard goes into the transcript list. Nothing here starts a trip.
import { AlertTriangle, Bot, CheckCircle2, Ear, Laptop, Loader2, Mic, ScrollText, Square, Trash2, Volume2, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { getJSON, send, upload } from "../api";
import { Badge, Button, Card, CardHeader, Input, Segmented, type Tone } from "../components/ui";
import { errorToast, useApp } from "../context";
import { cx } from "../util";

type Spoken = { text: string; trace_id: string; status: number; state: string; error: string; at: number };
type Match = { room: string | null; phrase?: string; how?: "exact" | "close"; score?: number; ambiguous?: string[] } | null;
type Version = { key: "clean" | "raw" | "robot"; label: string; secs: number; highs: number | null; pending?: boolean; heard?: string; took?: number; wake?: boolean; error?: string; language?: string };
type Listen = {
  state: "idle" | "recording" | "transcribing" | "done" | "error";
  started?: number; seconds?: number; level?: number; mic?: number; recorded?: number; heard?: string; took?: number;
  wake?: boolean; answer?: { match: Match; action: string; reply: string } | null; error?: string; ended?: number;
  versions?: Version[]; comparing?: boolean; lost?: { chunks: number; of: number; pct: number }; robot_msgs?: number;
};
type Asr = {
  installed: boolean; model: string; downloaded: boolean; loaded: boolean; state: string; error: string; device: string;
  thai_model?: string; thai_loaded?: boolean;
};
/** one thing heard, from the robot's listening test or this PC's microphone */
type Heard = {
  at: number; source: "pc" | "robot" | "voice"; heard: string; wake: boolean; room: string | null; ambiguous?: string[] | null;
  action: string; took: number; secs: number; level: number | null;
};
type VoiceState = { bridge: string; connected: boolean; tts: boolean; spoken: Spoken[]; asr: Asr; listen: Listen; transcript?: Heard[] };
type PcRec = { state: "idle" | "recording" | "transcribing"; level: number; started: number; error: string; result: Heard | null };
const PC_MAX_S = 30;

/** wake word + the room the console would pick */
function Decision({ e }: { e: Heard }) {
  if (e.source === "voice") {
    // a voice command: the robot's assistant already woke up on "lingxi lingxi"; show what the console did
    const a = e.action || "";
    const tone: Tone = a.includes("guiding") ? "success" : a.includes("can't") || a.includes("didn't") ? "error" : a.includes("confirm") || a.includes("asked") ? "primary" : "light";
    return (
      <div className="flex flex-wrap items-center gap-2">
        {e.room && <Badge tone="success">room {e.room}</Badge>}
        <Badge tone={tone}>{a || "nothing heard"}</Badge>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className={cx("flex items-center gap-1 text-theme-xs", e.wake ? "text-success-600" : "text-gray-500")}>
        {e.wake ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />} wake word {e.wake ? "heard" : "not heard"}
      </span>
      {e.room ? (
        <Badge tone="success">room {e.room}</Badge>
      ) : e.ambiguous ? (
        <Badge tone="warning">more than one room: {e.ambiguous.join(", ")} - asks again</Badge>
      ) : (
        <Badge tone="light">{e.action === "no working map" ? "rooms not checked - no working map" : "no room heard"}</Badge>
      )}
    </div>
  );
}

const SPEECH_TONE: Record<string, Tone> = { queued: "light", begin: "primary", playing: "primary", end: "success", stopped: "warning", error: "error" };

export function VoiceTest({ replies, rooms }: { replies: Record<string, string>; rooms: string[] }) {
  const { notify } = useApp();
  const [v, setV] = useState<VoiceState | null>(null);
  const [say, setSay] = useState(replies.greet || "สวัสดีครับ ยินดีต้อนรับครับ");
  const [sent, setSent] = useState<{ trace: string; text: string; at: number } | null>(null);
  const [secs, setSecs] = useState("6");
  const [now, setNow] = useState(Date.now() / 1000);
  const [src, setSrc] = useState<"robot" | "pc">("robot");
  const [pc, setPc] = useState<PcRec>({ state: "idle", level: 0, started: 0, error: "", result: null });
  const rec = useRef<{ mr: MediaRecorder; stream: MediaStream; ctx: AudioContext; raf: number } | null>(null);

  // ---- this PC's microphone: recorded in the browser, transcribed by the console
  const stopPc = () => {
    const r = rec.current;
    if (!r) return;
    rec.current = null;
    cancelAnimationFrame(r.raf);
    if (r.mr.state !== "inactive") r.mr.stop(); // its onstop sends the recording
    r.stream.getTracks().forEach((t) => t.stop());
    r.ctx.close().catch(() => {});
  };
  const startPc = async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setPc((p) => ({ ...p, error: "This browser can't record here - open the console in Chrome or Edge at http://localhost:8780" }));
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) {
      const name = (e as DOMException)?.name ?? "";
      const error =
        name === "NotAllowedError"
          ? "The microphone is blocked here - allow it for this page (the microphone icon in the address bar), or open the console in Chrome or Edge at http://localhost:8780 (Claude's built-in browser can't use the microphone)"
          : name === "NotFoundError"
            ? "No microphone found on this PC"
            : `Couldn't open the microphone (${name || String(e)})`;
      setPc((p) => ({ ...p, error }));
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find((t) => MediaRecorder.isTypeSupported(t));
    const mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];
    mr.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data);
    };
    mr.onstop = async () => {
      setPc((p) => ({ ...p, state: "transcribing", level: 0 }));
      try {
        const r = (await upload("/api/voice/transcribe", new Blob(chunks, { type: mr.mimeType || mime || "audio/webm" }))) as unknown as Heard;
        setPc((p) => ({ ...p, state: "idle", error: "", result: r }));
      } catch (e) {
        setPc((p) => ({ ...p, state: "idle" }));
        notify("error", errorToast(e, "Couldn't transcribe the recording"));
      }
    };
    const ctx = new AudioContext();
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Float32Array(an.fftSize);
    const started = Date.now() / 1000;
    let frame = 0;
    const tick = () => {
      if (!rec.current) return;
      if (Date.now() / 1000 - started >= PC_MAX_S) return stopPc();
      if (frame++ % 4 === 0) {
        an.getFloatTimeDomainData(buf);
        let sum = 0;
        for (const x of buf) sum += x * x;
        const db = 20 * Math.log10(Math.sqrt(sum / buf.length) + 1e-9);
        setPc((p) => ({ ...p, level: Math.max(0, Math.min(1, (db + 60) / 50)) }));
      }
      rec.current.raf = requestAnimationFrame(tick);
    };
    rec.current = { mr, stream, ctx, raf: 0 };
    rec.current.raf = requestAnimationFrame(tick);
    mr.start(250);
    setPc({ state: "recording", level: 0, started, error: "", result: null });
  };
  useEffect(() => () => stopPc(), []); // leaving the page lets go of the microphone
  const clearTranscript = () => send("DELETE", "/api/voice/transcript").catch((e) => notify("error", errorToast(e, "Couldn't clear the transcript")));

  useEffect(() => {
    let gone = false;
    const load = () => getJSON<VoiceState>("/api/voice").then((d) => !gone && setV(d)).catch(() => {});
    load();
    const t = setInterval(() => {
      setNow(Date.now() / 1000);
      load();
    }, 700);
    return () => {
      gone = true;
      clearInterval(t);
    };
  }, []);

  const room = rooms[0] ?? "A";
  const quick = [replies.greet, replies.go?.replace("{room}", room), replies.arrive?.replace("{room}", room), replies.unknown].filter(Boolean);

  const speak = async (text: string) => {
    try {
      const r = await send("POST", "/api/voice/say", { text });
      setSent({ trace: String((r as { trace_id?: string }).trace_id ?? ""), text, at: Date.now() / 1000 });
    } catch (e) {
      notify("error", errorToast(e, "The robot couldn't say that"));
    }
  };
  const listen = async () => {
    try {
      await send("POST", "/api/voice/listen", { seconds: Number(secs) });
    } catch (e) {
      notify("error", errorToast(e, "Couldn't start the listening test"));
    }
  };

  // what the robot reported for the last sentence (by our trace id, else the same text)
  const mine = sent ? (v?.spoken ?? []).filter((s) => s.trace_id === sent.trace || (s.text === sent.text && s.at >= sent.at - 1)) : [];
  const last = mine[mine.length - 1];
  const L = v?.listen ?? { state: "idle" as const };
  const running = L.state === "recording" || L.state === "transcribing" || !!L.comparing;
  const left = L.state === "recording" && L.started ? Math.max(0, Math.ceil(L.started + (L.seconds ?? 6) + 1 - now)) : 0;
  const m = L.answer?.match;
  const asr = v?.asr;
  const asrText = !asr
    ? "…"
    : !asr.installed
      ? "not installed on this PC (pip install -r requirements.txt)"
      : asr.state === "error"
        ? `error: ${asr.error}`
        : asr.loaded
          ? `${asr.thai_model ? `Thai: Typhoon ${asr.thai_model.replace("typhoon-", "")}, English: ` : ""}Whisper ${asr.model} on the ${asr.device}, ready`
          : asr.state === "downloading"
            ? "downloading the speech model (1.6 GB, first time only)…"
            : asr.state === "loading"
              ? "loading the speech model…"
              : `Whisper ${asr.model} on the ${asr.device}, loads on the first test (about 10 s)${asr.downloaded ? "" : " - the model (1.6 GB) downloads first"}`;

  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title="Voice test"
        subtitle="Make the robot speak, and check it understands you - no walking, no trip is sent"
        right={
          <Badge tone={v?.tts ? "success" : v?.connected ? "warning" : "error"} dot>
            {v?.tts ? "Robot speech ready" : v?.connected ? "Bridge without the robot's message types" : "Bridge not connected"}
          </Badge>
        }
      />
      <div className="grid gap-6 lg:grid-cols-2">
        {/* speak */}
        <div>
          <p className="mb-2 flex items-center gap-2 text-theme-sm font-medium text-gray-800 dark:text-white/90">
            <Volume2 className="h-4 w-4" /> The robot says
          </p>
          <div className="flex gap-2">
            <Input value={say} maxLength={300} onChange={(e) => setSay(e.target.value)} onKeyDown={(e) => e.key === "Enter" && say.trim() && speak(say)} />
            <Button onClick={() => speak(say)} disabled={!say.trim() || !v?.tts}>
              Speak
            </Button>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {quick.map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => setSay(q)}
                className="max-w-full truncate rounded-full border border-gray-200 px-3 py-1 text-theme-xs text-gray-600 hover:bg-gray-50 dark:border-gray-800 dark:text-gray-300 dark:hover:bg-white/5"
              >
                {q}
              </button>
            ))}
          </div>
          {sent && (
            <p className="mt-3 flex flex-wrap items-center gap-2 text-theme-sm text-gray-600 dark:text-gray-400">
              “{sent.text}” →{" "}
              {last ? (
                <Badge tone={SPEECH_TONE[last.state] ?? "light"} dot>
                  {last.state === "end" ? "spoken" : last.state}
                </Badge>
              ) : now - sent.at < 8 ? (
                <Badge tone="light">sent, waiting for the robot…</Badge>
              ) : (
                <Badge tone="warning">no report from the robot's speech yet</Badge>
              )}
              {last?.error && <span className="text-error-600">{last.error}</span>}
            </p>
          )}
          <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
            Uses the robot's own voice (PlayTts). It speaks in the language set on the robot - try a Thai and an English line to see which it can say.
          </p>
        </div>

        {/* listen */}
        <div>
          <p className="mb-2 flex items-center gap-2 text-theme-sm font-medium text-gray-800 dark:text-white/90">
            <Ear className="h-4 w-4" /> Does it understand me?
          </p>
          <div className="mb-3 w-[260px]">
            <Segmented
              value={src}
              onChange={(x) => {
                if (pc.state === "recording") stopPc();
                setSrc(x);
              }}
              options={[{ value: "robot", label: "Robot mic" }, { value: "pc", label: "This PC's mic" }]}
            />
          </div>
          {src === "robot" && (
          <>
          <div className="flex flex-wrap items-center gap-2">
            <div className="w-[190px]">
              <Segmented value={secs} onChange={setSecs} options={[{ value: "4", label: "4 s" }, { value: "6", label: "6 s" }, { value: "10", label: "10 s" }]} />
            </div>
            <Button onClick={listen} disabled={running || !v?.connected || !asr?.installed}>
              <Mic className="h-4 w-4" />{" "}
              {L.state === "recording" ? `Speak now… ${left} s` : L.state === "transcribing" ? "Understanding…" : L.comparing ? "Comparing…" : "Listen"}
            </Button>
          </div>
          <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
            Press Listen, then say e.g. “หลิงชีหลิงชี พาไปห้อง {room} หน่อย” near the robot. Speech-to-text: {asrText}
          </p>
          {L.state === "error" && <p className="mt-3 text-theme-sm text-error-600 dark:text-error-500">{L.error}</p>}
          {L.state === "done" && (
            <div className="mt-3 space-y-2 rounded-xl bg-gray-50 p-4 text-sm dark:bg-white/[0.03]">
              <p className="text-base font-medium text-gray-800 dark:text-white/90">{L.heard ? `“${L.heard}”` : "Nothing recognised"}</p>
              <div className="flex flex-wrap items-center gap-2">
                <span className={cx("flex items-center gap-1 text-theme-xs", L.wake ? "text-success-600" : "text-gray-500")}>
                  {L.wake ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />} wake word {L.wake ? "heard" : "not heard"}
                </span>
                {m?.room ? (
                  <Badge tone={m.how === "exact" ? "success" : "warning"}>
                    room {m.room} {m.how === "close" ? `(close, ${Math.round((m.score ?? 0) * 100)}%)` : ""}
                  </Badge>
                ) : m?.ambiguous ? (
                  <Badge tone="warning">more than one room: {m.ambiguous.join(", ")}</Badge>
                ) : (
                  <Badge tone="light">no room heard</Badge>
                )}
              </div>
              {m?.room && <p className="text-theme-xs text-gray-500 dark:text-gray-400">Would guide to {m.room} - test only, nothing was sent to the robot.</p>}
              <p className="text-theme-xs text-gray-500 dark:text-gray-400">
                {L.recorded} s recorded · loudest mic {(L.mic ?? 0) + 1} · level {L.level} dBFS
                {(L.level ?? 0) < -50 ? " (very quiet - speak louder or closer to the robot)" : ""} · understood in {L.took} s
              </p>
              {L.lost && L.lost.pct >= 2 && (
                <p className="flex gap-1.5 text-theme-xs text-warning-600 dark:text-warning-500">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    {L.lost.pct}% of the sound never reached the console ({L.lost.chunks} of {L.lost.of} pieces) - patched in the cleaned version. The robot
                    sends its sound two pieces at a time and the bridge keeps only the newest: restart the bridge with the command on the Joints page (it
                    now keeps 10, <code>min_qos_depth:=10</code>).
                  </span>
                </p>
              )}
              {(L.versions ?? []).length > 0 && (
                <div className="space-y-2 border-t border-gray-200 pt-3 dark:border-gray-800">
                  <p className="text-theme-xs font-medium text-gray-700 dark:text-gray-300">
                    Listen and compare {L.comparing && <span className="font-normal text-gray-500">- understanding the other versions…</span>}
                  </p>
                  {(L.versions ?? []).map((ver) => (
                    <div key={ver.key} className="rounded-lg border border-gray-200 bg-white p-3 dark:border-gray-800 dark:bg-white/[0.02]">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-theme-xs">
                        <span className="font-medium text-gray-700 dark:text-gray-300">{ver.label}</span>
                        {ver.highs != null && (
                          <span className="text-gray-500" title="Share of the voice in 1-4 kHz, where consonants are. Normal speech: about 15-30%. Low = muffled.">
                            highs {ver.highs}%
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-theme-sm text-gray-800 dark:text-white/90">
                        {ver.pending ? (
                          <span className="flex items-center gap-1.5 text-gray-500">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" /> understanding…
                          </span>
                        ) : ver.error ? (
                          <span className="text-error-600">{ver.error}</span>
                        ) : ver.heard ? (
                          `“${ver.heard}”`
                        ) : (
                          <span className="text-gray-500">nothing recognised</span>
                        )}
                        {!ver.pending && !ver.error && ver.took != null && (
                          <span className="ml-2 text-theme-xs text-gray-400">
                            {ver.language ? `${ver.language === "en" ? "English" : "Thai"} · ` : ""}
                            {ver.took} s
                          </span>
                        )}
                      </p>
                      <audio controls preload="none" src={`/api/voice/${ver.key}.wav?t=${L.started ?? 0}`} className="mt-2 h-9 w-full" />
                    </div>
                  ))}
                  {!(L.versions ?? []).some((x) => x.key === "robot") && (
                    <p className="text-theme-xs text-gray-500 dark:text-gray-400">
                      The robot's own cleaned sound didn't come this time - it only sends it while its own assistant is listening (after its wake word).
                    </p>
                  )}
                </div>
              )}
            </div>
          )}
          </>
          )}
          {src === "pc" && (
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <Button onClick={pc.state === "recording" ? stopPc : startPc} disabled={pc.state === "transcribing" || !asr?.installed}>
                  {pc.state === "recording" ? <Square className="h-4 w-4" /> : <Mic className="h-4 w-4" />}{" "}
                  {pc.state === "recording"
                    ? `Stop & transcribe (${Math.max(0, Math.floor(now - pc.started))} s)`
                    : pc.state === "transcribing"
                      ? "Understanding…"
                      : "Start recording"}
                </Button>
                {pc.state === "recording" && (
                  <div className="h-2 w-32 overflow-hidden rounded-full bg-gray-200 dark:bg-gray-800" title="Microphone level">
                    <div className="h-full rounded-full bg-success-500 transition-[width] duration-75" style={{ width: `${Math.round(pc.level * 100)}%` }} />
                  </div>
                )}
              </div>
              <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
                Records with this PC's microphone in the browser (allow it when asked), up to {PC_MAX_S} s. Say e.g. “หลิงชีหลิงชี พาไปห้อง {room} หน่อย”, then press Stop.
                Speech-to-text: {asrText}
              </p>
              {pc.error && <p className="mt-3 text-theme-sm text-error-600 dark:text-error-500">{pc.error}</p>}
              {pc.result && (
                <div className="mt-3 space-y-2 rounded-xl bg-gray-50 p-4 text-sm dark:bg-white/[0.03]">
                  <p className="text-base font-medium text-gray-800 dark:text-white/90">{pc.result.heard ? `“${pc.result.heard}”` : "Nothing recognised"}</p>
                  <Decision e={pc.result} />
                  {pc.result.room && <p className="text-theme-xs text-gray-500 dark:text-gray-400">Would guide to {pc.result.room} - test only, nothing was sent to the robot.</p>}
                  <p className="text-theme-xs text-gray-500 dark:text-gray-400">
                    {pc.result.secs} s recorded · level {pc.result.level} dBFS{(pc.result.level ?? 0) < -45 ? " (quiet - speak louder or closer)" : ""} · understood in {pc.result.took} s
                  </p>
                  <audio controls preload="none" src={`/api/voice/pc.wav?t=${pc.result.at}`} className="h-9 w-full" />
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* everything heard, newest first */}
      <div className="mt-6 border-t border-gray-200 pt-4 dark:border-gray-800">
        <div className="mb-2 flex items-center justify-between gap-2">
          <p className="flex items-center gap-2 text-theme-sm font-medium text-gray-800 dark:text-white/90">
            <ScrollText className="h-4 w-4" /> Transcript
          </p>
          {(v?.transcript?.length ?? 0) > 0 && (
            <Button variant="outline" size="sm" onClick={clearTranscript}>
              <Trash2 className="h-4 w-4" /> Clear
            </Button>
          )}
        </div>
        {(v?.transcript?.length ?? 0) === 0 ? (
          <p className="text-theme-xs text-gray-500 dark:text-gray-400">Nothing yet - what the robot's or this PC's microphone hears appears here, and what visitors say to the robot while Voice commands is on.</p>
        ) : (
          <ul className="divide-y divide-gray-100 dark:divide-gray-800">
            {[...(v?.transcript ?? [])].reverse().slice(0, 20).map((e) => (
              <li key={`${e.source}-${e.at}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
                <span className="w-20 shrink-0 text-theme-xs tabular-nums text-gray-400">{new Date(e.at * 1000).toLocaleTimeString()}</span>
                <span className="flex w-16 shrink-0 items-center gap-1 text-theme-xs text-gray-500 dark:text-gray-400">
                  {e.source === "pc" ? <Laptop className="h-3.5 w-3.5" /> : e.source === "voice" ? <Ear className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                  {e.source === "pc" ? "PC mic" : e.source === "voice" ? "command" : "robot"}
                </span>
                <span className="min-w-[12rem] flex-1 text-gray-800 dark:text-white/90">{e.heard || <span className="text-gray-400">nothing recognised</span>}</span>
                <Decision e={e} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
