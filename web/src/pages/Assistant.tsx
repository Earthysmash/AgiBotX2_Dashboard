import { MessageSquareText, Mic, Save, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { getJSON, send } from "../api";
import { Alert, Badge, Button, Card, CardHeader, Empty, Input, Label, PageHeader, Toggle } from "../components/ui";
import { errorToast, useApp } from "../context";

type Switches = { voice: boolean; speak: boolean; greet: boolean };
type Replies = Record<"go" | "during" | "arrive" | "unknown" | "busy" | "greet", string>;
type AssistantData = {
  switches: Switches;
  replies: Replies;
  map_id: string | null;
  map_name: string;
  rooms: { name: string; phrases: string[] }[];
  robot_link: boolean;
};
type TryResult = {
  heard: string;
  action: string;
  reply: string;
  match: { room: string | null; phrase?: string; how?: "exact" | "close"; score?: number; ambiguous?: string[] } | null;
};

const SWITCHES: { key: keyof Switches; label: string; help: string }[] = [
  { key: "voice", label: "Voice commands", help: "After the wake word, a visitor names a room and the robot guides them there." },
  { key: "speak", label: "Speak during trips", help: "The robot says the lines below when it sets off, on the way and on arrival." },
  { key: "greet", label: "Greet faces with a bow", help: "When the robot stands idle and sees a face: bow (preset 3001) and say the greeting." },
];

const REPLIES: { key: keyof Replies; label: string }[] = [
  { key: "go", label: "Setting off (a room was heard)" },
  { key: "during", label: "On the way" },
  { key: "arrive", label: "Arrived" },
  { key: "unknown", label: "No room heard" },
  { key: "busy", label: "Can't go now (not ready or already guiding)" },
  { key: "greet", label: "Greeting (with the bow)" },
];

const split = (s: string) =>
  s
    .split(/[,\n]/)
    .map((p) => p.trim())
    .filter(Boolean);

export function Assistant() {
  const { notify } = useApp();
  const [data, setData] = useState<AssistantData | null>(null);
  const [phrases, setPhrases] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("พาไปห้อง Neptune หน่อย");
  const [result, setResult] = useState<TryResult | null>(null);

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

  if (!data) return <PageHeader title="Assistant" />;

  const save = async () => {
    setBusy(true);
    try {
      const r = await send("POST", "/api/assistant", {
        ...data.switches,
        replies: data.replies,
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
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-5">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Switches"
              subtitle="Turned on in the operation room; each makes the robot act on its own"
              right={<Badge tone={data.robot_link ? "success" : "warning"} dot>{data.robot_link ? "Robot linked" : "Robot speech not linked yet"}</Badge>}
            />
            {!data.robot_link && (
              <Alert variant="info" title="Hearing, speaking and the bow are not connected to the robot yet" className="mb-4">
                They go through the robot's own bridge (ROS 2). Until that link is in place, the switches are saved but do nothing; the phrase list and
                "Try a sentence" already work.
              </Alert>
            )}
            <div className="space-y-4">
              {SWITCHES.map((sw) => (
                <div key={sw.key}>
                  <Toggle on={data.switches[sw.key]} onChange={(v) => setData({ ...data, switches: { ...data.switches, [sw.key]: v } })} label={sw.label} />
                  <p className="ml-14 mt-1 text-theme-xs text-gray-500 dark:text-gray-400">{sw.help}</p>
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-5 sm:p-6">
            <CardHeader title="Try a sentence" subtitle="What the robot would do if a visitor said this - nothing is sent to the robot" />
            <div className="flex gap-2">
              <Input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && tryIt()} placeholder="พาไปห้อง Neptune หน่อย" />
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
                  <MessageSquareText className="mt-0.5 h-4 w-4 shrink-0" /> The robot says: “{result.reply}”
                </p>
              </div>
            )}
          </Card>
        </div>

        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader
              title="Rooms visitors can ask for"
              subtitle={data.map_id ? `Waypoints of ${data.map_name} · the room name always counts (a one-letter name as "ห้อง A" / "room A"); add what people say, separated by commas` : "No working map"}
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
