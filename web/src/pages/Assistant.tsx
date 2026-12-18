import { MessageSquareText, Mic, Save, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { getJSON, send } from "../api";
import { Alert, Badge, Button, Card, CardHeader, Empty, Input, Label, PageHeader, Toggle, type Tone } from "../components/ui";
import { errorToast, useApp } from "../context";
import { VoiceTest } from "./VoiceTest";

type Switches = { voice: boolean; speak: boolean; greet: boolean };
type Replies = Record<"confirm" | "go" | "during" | "arrive" | "unknown" | "busy" | "greet" | "greet_colour", string>;
type Live = {
  state: "off" | "waiting" | "listening" | "error"; detail: string; failed?: string; heard_at: number | null; dialog: "idle" | "confirming"; room: string | null;
  waiting_s: number | null; dropped: number; skipped?: Record<string, number>; walking?: boolean;
  mic?: {
    source: "built-in" | "external" | null; channels: number | null; mics: number | null; rate: number | null;
    level_db: number | null; threshold_db: number; ref_db: number | null; muted_pct: number | null; audio_age: number | null;
  };
  greet?: {
    state: "off" | "waiting" | "watching" | "error"; detail: string; people: number; reason: string; greeted_hour: number;
    nearest: { distance_m: number; yaw: number } | null; last_greet: number | null; last_line?: string; gesture_note?: string;
  };
};
type AssistantData = {
  switches: Switches;
  replies: Replies;
  map_id: string | null;
  map_name: string;
  rooms: { name: string; phrases: string[] }[];
  live: Live;
  greet_hours: [string, string];
  greet_colour: boolean;
  greet_gesture: "none" | "bow" | "wave";
};
type TryResult = {
  heard: string;
  action: string;
  reply: string;
  match: { room: string | null; phrase?: string; how?: "exact" | "close"; score?: number; ambiguous?: string[] } | null;
};

const SWITCHES: { key: keyof Switches; label: string; help: string }[] = [
  { key: "voice", label: "Voice commands", help: "A visitor asks for a room near the robot - no wake word; it asks back and guides them on yes." },
  { key: "speak", label: "Speak during trips", help: "The robot says the lines below when it sets off, on the way and on arrival." },
  { key: "greet", label: "Greet faces", help: "Someone close (about 1.8 m) who looks at the robot and stops for 1.5 s is greeted - once per person, at most every 45 s, in greeting hours, never while it guides or talks. Optionally with their clothes' colour and a bow." },
];

const REPLIES: { key: keyof Replies; label: string }[] = [
  { key: "confirm", label: "Asking back (a room was heard)" },
  { key: "go", label: "Setting off (the visitor said yes)" },
  { key: "during", label: "On the way" },
  { key: "arrive", label: "Arrived" },
  { key: "unknown", label: "No room heard" },
  { key: "busy", label: "Can't go now (not ready or already guiding)" },
  { key: "greet", label: "Greeting" },
  { key: "greet_colour", label: "Greeting with their clothes' colour ({colour})" },
];

function VoiceBadge({ live }: { live: Live }) {
  const [tone, text]: [Tone, string] =
    live.state === "listening" ? (live.dialog === "confirming" ? ["primary", `Waiting for yes: ${live.room}`] : ["success", "Listening"])
    : live.state === "error" ? ["error", "Voice commands: problem"]
    : live.state === "waiting" ? ["warning", "Waiting for the robot"]
    : ["light", "Voice commands off"];
  return <Badge tone={tone} dot>{text}</Badge>;
}

function VoiceLine({ live }: { live: Live }) {
  const sk = live.skipped ?? {};
  const ignored = Object.entries(sk).filter(([, n]) => n > 0).map(([why, n]) => `${n} ${why}`).join(", ");
  const text =
    live.state === "listening" && live.walking
      ? "Guiding a visitor - not listening until the trip ends."
      : live.state === "listening"
      ? live.dialog === "confirming"
        ? `Asked about ${live.room} - waiting for the visitor's answer (${Math.round(live.waiting_s ?? 0)} s left).`
        : `Listening on the robot's mics${live.heard_at ? ` - last speech ${Math.max(0, Math.round(Date.now() / 1000 - live.heard_at))} s ago` : " - no speech yet"}.`
      : live.detail || (live.state === "off" ? "Saved off." : "");
  return (
    <p className={`ml-14 mt-1 text-theme-xs ${live.state === "error" ? "text-error-600" : "text-gray-600 dark:text-gray-300"}`}>
      {text}
      {live.state !== "off" && ignored && <span className="text-gray-400"> Not transcribed or ignored so far: {ignored}.</span>}
      {live.state === "listening" && live.failed && <span className="block text-error-600">Last utterance failed: {live.failed}</span>}
      {live.state === "listening" && live.mic && <MicLine mic={live.mic} />}
    </p>
  );
}

/** which microphone the robot listens with (built-in array or external), and whether its sound reaches the console */
function MicLine({ mic }: { mic: NonNullable<Live["mic"]> }) {
  const kind = mic.source === "external" || (mic.source == null && mic.mics === 1) ? "External mic" : "Built-in mic array";
  const layout = mic.channels ? ` (${mic.mics} mic${mic.mics === 1 ? "" : "s"} + ${mic.channels - (mic.mics ?? 0)} reference, ${Math.round((mic.rate ?? 16000) / 1000)} kHz)` : "";
  const problem =
    mic.audio_age == null ? "no sound from the robot's microphones yet" :
    mic.audio_age > 3 ? `no sound from the robot's microphones for ${Math.round(mic.audio_age)} s` :
    (mic.muted_pct ?? 0) >= 90 ? "almost all of it is muted as the robot's own voice (its speaker reference is never quiet)" : "";
  return (
    <span className={`block ${problem ? "text-warning-600" : "text-gray-400"}`}>
      {kind}{layout}{mic.level_db != null ? ` · level ${mic.level_db} dB, speech above ${mic.threshold_db} dB` : ""}
      {problem && ` · ${problem}`}
    </span>
  );
}

function GreetLine({ live }: { live: Live }) {
  const g = live.greet;
  if (!g) return null;
  const near = g.nearest ? ` · nearest ${g.nearest.distance_m.toFixed(1)} m, ${Math.abs(g.nearest.yaw) <= 0.25 ? "looking at the robot" : "looking away"}` : "";
  const text =
    g.state === "watching"
      ? `Watching the head camera · ${g.people} ${g.people === 1 ? "person" : "people"} in view${near} · ${g.reason} · greeted ${g.greeted_hour} in the last hour.${
          g.last_line ? ` Last: "${g.last_line}".` : ""}${g.gesture_note ? ` Gesture: ${g.gesture_note}.` : ""}`
      : g.detail || (g.state === "off" ? "Saved off." : "");
  return <p className={`ml-14 mt-1 text-theme-xs ${g.state === "error" ? "text-error-600" : "text-gray-600 dark:text-gray-300"}`}>{text}</p>;
}

const split = (s: string) =>
  s
    .split(/[,\n/]/)
    .map((p) => p.trim())
    .filter(Boolean);

export function Assistant() {
  const { notify } = useApp();
  const [data, setData] = useState<AssistantData | null>(null);
  const [phrases, setPhrases] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [result, setResult] = useState<TryResult | null>(null);
  const [live, setLive] = useState<Live | null>(null);

  const load = () =>
    getJSON<AssistantData>("/api/assistant")
      .then((d) => {
        setData(d);
        setPhrases(Object.fromEntries(d.rooms.map((r) => [r.name, r.phrases.join(", ")])));
      })
      .catch((e) => notify("error", errorToast(e, "Couldn't load the assistant settings")));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    let gone = false;
    const poll = () => getJSON<Live>("/api/assistant/live").then((l) => !gone && setLive(l)).catch(() => {});
    poll();
    const id = setInterval(poll, 2000);
    return () => {
      gone = true;
      clearInterval(id);
    };
  }, []);

  if (!data) return <PageHeader title="Assistant" />;

  const save = async () => {
    setBusy(true);
    try {
      const r = await send("POST", "/api/assistant", {
        ...data.switches,
        replies: data.replies,
        greet_hours: data.greet_hours,
        greet_colour: data.greet_colour,
        greet_gesture: data.greet_gesture,
        map_id: data.map_id,                                 // the server refuses phrases meant for another map
        phrases: Object.fromEntries(data.rooms.map((room) => [room.name, split(phrases[room.name] ?? "")])),
      });
      notify("success", { title: r.message, reason: "Saved on this PC." });
      await load();
    } catch (e) {
      notify("error", errorToast(e, "Couldn't save the assistant settings"));
    }
    setBusy(false);
  };

  const tryIt = async () => {
    try {
      setResult((await send("POST", "/api/assistant/try", { text })) as unknown as TryResult);
    } catch (e) {
      notify("error", errorToast(e, "Couldn't try that sentence"));
    }
  };

  const m = result?.match;
  return (
    <>
      <PageHeader title="Assistant" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12">
          <VoiceTest replies={data.replies} rooms={data.rooms.map((r) => r.name)} />
        </div>
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-5">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Switches"
              subtitle="Turned on in the operation room; each makes the robot act on its own"
              right={<VoiceBadge live={live ?? data.live} />}
            />
            <Alert variant="info" title="How voice commands work" className="mb-4">
              No wake word for reception: a visitor near the robot says "พาไปห้อง …", "ห้อง … อยู่ไหน" or "take me to …". The robot asks
              "{(data.replies.confirm || "").replace("{room}", "…")}" and then listens only for yes (ใช่, ถูกต้อง, โอเค, yes …) or no (ไม่, ยกเลิก,
              no …) for 20 s. On yes it says "{data.replies.go}" and walks (the same checks as the Go button), and doesn't listen while it
              walks. "lingxi lingxi" stays with the robot's own assistant (AgiBot): while someone talks with it, reception keeps out of it.
              Switches act once saved.
            </Alert>
            <div className="space-y-4">
              {SWITCHES.map((sw) => (
                <div key={sw.key}>
                  <Toggle on={data.switches[sw.key]} onChange={(v) => setData({ ...data, switches: { ...data.switches, [sw.key]: v } })} label={sw.label} />
                  <p className="ml-14 mt-1 text-theme-xs text-gray-500 dark:text-gray-400">{sw.help}</p>
                  {sw.key === "voice" && data.switches.voice && <VoiceLine live={live ?? data.live} />}
                  {sw.key === "greet" && (
                    <div className="ml-14 mt-2 flex flex-wrap items-center gap-2 text-theme-xs text-gray-600 dark:text-gray-300">
                      Greeting hours
                      <input type="time" value={data.greet_hours[0]} onChange={(e) => setData({ ...data, greet_hours: [e.target.value, data.greet_hours[1]] })}
                        className="rounded-md border border-gray-300 bg-transparent px-2 py-1 dark:border-gray-700" />
                      to
                      <input type="time" value={data.greet_hours[1]} onChange={(e) => setData({ ...data, greet_hours: [data.greet_hours[0], e.target.value] })}
                        className="rounded-md border border-gray-300 bg-transparent px-2 py-1 dark:border-gray-700" />
                    </div>
                  )}
                  {sw.key === "greet" && (
                    <div className="ml-14 mt-2 flex flex-wrap items-center gap-x-5 gap-y-2 text-theme-xs text-gray-600 dark:text-gray-300">
                      <label className="flex items-center gap-2">
                        <input type="checkbox" checked={data.greet_colour} onChange={(e) => setData({ ...data, greet_colour: e.target.checked })} />
                        Mention their clothes' colour
                      </label>
                      <label className="flex items-center gap-2">
                        Gesture
                        <select value={data.greet_gesture} onChange={(e) => setData({ ...data, greet_gesture: e.target.value as AssistantData["greet_gesture"] })}
                          className="rounded-md border border-gray-300 bg-transparent px-2 py-1 dark:border-gray-700">
                          <option value="none">None (speech only)</option>
                          <option value="bow">Bow (at most every 10 min)</option>
                          <option value="wave">Gentle wave (at most every 10 min)</option>
                        </select>
                      </label>
                      {data.greet_gesture !== "none" && (
                        <span className="text-warning-600">The robot moves: only in Stable Stand, never while walking.</span>
                      )}
                    </div>
                  )}
                  {sw.key === "greet" && data.switches.greet && <GreetLine live={live ?? data.live} />}
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Try a sentence" subtitle="What the robot would do if someone near it said this - the same rules as live listening; nothing is sent to the robot" />
            <div className="flex gap-2">
              <Input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && text.trim() && tryIt()}
                placeholder={`พาไปห้อง ${data.rooms[0]?.name ?? "…"} หน่อย`} />
              <Button onClick={tryIt} disabled={!text.trim()}>
                <Sparkles className="h-4 w-4" /> Try
              </Button>
            </div>
            {result && (
              <div className="mt-4 space-y-2 rounded-xl bg-gray-50 p-4 text-sm dark:bg-white/[0.03]">
                <p className="text-gray-800 dark:text-white/90">
                  {m?.room ? (
                    <>
                      Room: <b>{m.room}</b>{" "}
                      <Badge tone={m.how === "exact" ? "success" : "warning"}>
                        {m.how === "exact" ? `heard "${m.phrase}"` : `close to "${m.phrase}" (${Math.round((m.score ?? 0) * 100)}%)`}
                      </Badge>
                    </>
                  ) : m?.ambiguous ? (
                    <>More than one room fits: {m.ambiguous.join(", ")}</>
                  ) : (
                    <>No room heard</>
                  )}
                </p>
                <p className="text-gray-500 dark:text-gray-400">Action: {result.action}</p>
                <p className="flex items-start gap-2 text-gray-700 dark:text-gray-300">
                  <MessageSquareText className="mt-0.5 h-4 w-4 shrink-0" />
                  {result.reply ? <>The robot says: “{result.reply}”</> : <>The robot says nothing.</>}
                </p>
              </div>
            )}
          </Card>
        </div>

        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Rooms visitors can ask for"
              subtitle={data.map_id ? `Waypoints of ${data.map_name} · the room name always counts (a one-letter name as "ห้อง A" / "room A"); add what people say, separated by commas or /` : "No working map"}
              right={
                <Button size="sm" onClick={save} disabled={busy}>
                  <Save className="h-4 w-4" /> Save
                </Button>
              }
            />
            {!data.rooms.length ? (
              <Empty icon={<Mic className="h-5 w-5" />} title="No rooms on this map yet">
                Add waypoints in Reception → Add room on the map, then come back.
              </Empty>
            ) : (
              <div className="space-y-4">
                {data.rooms.map((room) => (
                  <div key={room.name}>
                    <Label htmlFor={`ph-${room.name}`}>{room.name}</Label>
                    <Input
                      id={`ph-${room.name}`}
                      value={phrases[room.name] ?? ""}
                      onChange={(e) => setPhrases({ ...phrases, [room.name]: e.target.value })}
                      placeholder={`e.g. ${room.name}, ห้อง${room.name}`}
                    />
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader
              title="What the robot says"
              subtitle="{room} is replaced by the room name"
              right={
                <Button size="sm" onClick={save} disabled={busy}>
                  <Save className="h-4 w-4" /> Save
                </Button>
              }
            />
            <div className="space-y-4">
              {REPLIES.map((r) => (
                <div key={r.key}>
                  <Label htmlFor={`rp-${r.key}`}>{r.label}</Label>
                  <Input id={`rp-${r.key}`} value={data.replies[r.key]} onChange={(e) => setData({ ...data, replies: { ...data.replies, [r.key]: e.target.value } })} />
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
