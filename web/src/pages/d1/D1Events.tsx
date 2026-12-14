import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import { send } from "../../api";
import { Badge, Button, Card, CardHeader, Empty, PageHeader, Segmented, type Tone } from "../../components/ui";
import { errorToast, useApp } from "../../context";
import { useD1, type D1Event } from "../../d1";

const TIER: Record<string, { tone: Tone; name: string; edge: string }> = {
  red: { tone: "error", name: "Weapon-like object", edge: "border-l-error-500" },
  orange: { tone: "warning", name: "Covered face in policy zone", edge: "border-l-warning-500" },
  blue: { tone: "info", name: "Visitor in watch zone", edge: "border-l-blue-light-500" },
};

export function D1Events() {
  const { events, up, url } = useD1();
  const { notify } = useApp();
  const [filter, setFilter] = useState<"all" | "pending" | "red">("all");
  const [busy, setBusy] = useState<string | null>(null);

  const review = async (e: D1Event, verdict: "confirmed" | "false_alarm") => {
    setBusy(e.id);
    try {
      await send("POST", `/api/d1/x/api/events/${e.id}/review`, { verdict });
      notify("success", verdict === "confirmed" ? "Event confirmed" : "Marked as false alarm");
    } catch (err) {
      notify("error", errorToast(err, "Couldn't save the review"));
    }
    setBusy(null);
  };

  const list = (events?.events ?? []).filter((e) => filter === "all" || (filter === "red" ? e.tier === "red" : e.review === "pending"));
  return (
    <>
      <PageHeader title="D1 Events" />
      <Card className="p-5 sm:p-6">
        <CardHeader
          title="Event timeline"
          subtitle="Reports what the camera sees - it does not identify people or judge intent"
          right={
            <div className="w-[300px] max-w-full">
              <Segmented value={filter} onChange={setFilter} options={[{ value: "all", label: `All ${events?.total ?? 0}` }, { value: "pending", label: `To review ${events?.pending ?? 0}` }, { value: "red", label: `Red ${events?.tiers?.red ?? 0}` }]} />
            </div>
          }
        />
        {!up ? (
          <Empty icon={<ShieldAlert className="h-6 w-6" />} title="The D1 server is not running">Start it in D1 → Setup.</Empty>
        ) : list.length === 0 ? (
          <Empty icon={<ShieldAlert className="h-6 w-6" />} title="No events">Nothing to review in this view.</Empty>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3">
            {list.map((e) => {
              const t = TIER[e.tier] ?? TIER.red;
              return (
                <article key={e.id} className={`overflow-hidden rounded-2xl border border-l-4 border-gray-200 bg-white dark:border-gray-800 dark:bg-white/[0.03] ${t.edge}`}>
                  <img src={`${url}/evidence/${e.id}.jpg`} alt="Evidence unavailable" className="block h-44 w-full bg-gray-950 object-contain" />
                  <div className="p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={t.tone}>{e.tier.toUpperCase()}</Badge>
                      <span className="text-sm font-semibold text-gray-800 dark:text-white/90">{e.label}</span>
                      <span className="text-theme-xs text-gray-500 dark:text-gray-400">track {e.track_id}</span>
                    </div>
                    <p className="mt-2 text-theme-sm text-gray-600 dark:text-gray-400">{e.reason}</p>
                    <p className="mt-1 text-theme-xs text-gray-500 dark:text-gray-400">
                      {new Date(e.time).toLocaleString()} · score {e.confidence} · {e.review}
                    </p>
                    <div className="mt-3 flex gap-2">
                      <Button size="sm" variant={e.review === "confirmed" ? "primary" : "outline"} disabled={busy === e.id} onClick={() => review(e, "confirmed")}>
                        ยืนยันเหตุการณ์
                      </Button>
                      <Button size="sm" variant={e.review === "false_alarm" ? "primary" : "outline"} disabled={busy === e.id} onClick={() => review(e, "false_alarm")}>
                        แจ้งเตือนผิด
                      </Button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </Card>
    </>
  );
}
