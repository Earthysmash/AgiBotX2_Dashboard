import { Camera, Images } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getJSON, send } from "../../api";
import { Button, Card, CardHeader, Empty, Input, PageHeader } from "../../components/ui";
import { errorToast, useApp } from "../../context";
import { useD1 } from "../../d1";
import { D1Camera } from "./D1Camera";

type Photo = { id: string; label: string; time: string };

export function D1Survey() {
  const { up, url, health } = useD1();
  const { notify } = useApp();
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    getJSON<{ photos: Photo[] }>("/api/d1/x/api/survey").then((d) => setPhotos(d.photos)).catch(() => {});
  }, []);
  useEffect(() => {
    if (up) load();
  }, [up, load]);

  const capture = async () => {
    setBusy(true);
    try {
      const r = await send("POST", "/api/d1/x/api/survey/capture", { label });
      notify("success", `Saved: ${String((r as { label?: string }).label ?? label)}`);
      setLabel("");
      load();
    } catch (e) {
      notify("warning", errorToast(e, "Couldn't save the survey photo"));
    }
    setBusy(false);
  };

  return (
    <>
      <PageHeader title="D1 Survey" />
      {!up ? (
        <Card className="p-6">
          <Empty icon={<Images className="h-6 w-6" />} title="The D1 server is not running">Start it in D1 → Setup.</Empty>
        </Card>
      ) : (
        <div className="grid grid-cols-12 gap-4 md:gap-6">
          <div className="col-span-12 xl:col-span-5">
            <Card className="p-5 sm:p-6">
              <CardHeader title="สำรวจพื้นที่ · Survey photos" subtitle="Walk the D1 with the operator, then save the annotated frame with a place name" />
              <D1Camera url={url} stale={health?.stale} />
              <form
                className="mt-4 flex gap-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  capture();
                }}
              >
                <Input value={label} maxLength={80} placeholder="เช่น โถงชั้น 1 / จุดรับเอกสาร" onChange={(e) => setLabel(e.target.value)} />
                <Button type="submit" disabled={busy} className="shrink-0 whitespace-nowrap">
                  <Camera className="h-4 w-4" /> บันทึกภาพจุดนี้
                </Button>
              </form>
            </Card>
          </div>
          <div className="col-span-12 xl:col-span-7">
            <Card className="p-5 sm:p-6">
              <CardHeader title="Photos" subtitle={`${photos.length} saved in d1\\survey_data`} />
              {photos.length === 0 ? (
                <Empty icon={<Images className="h-6 w-6" />} title="No survey photos yet" />
              ) : (
                <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                  {photos.map((p) => (
                    <figure key={p.id} className="overflow-hidden rounded-xl border border-gray-200 dark:border-gray-800">
                      <img src={`${url}/survey/${p.id}.jpg`} alt={p.label} className="block h-32 w-full object-cover" />
                      <figcaption className="p-2 text-theme-xs text-gray-600 dark:text-gray-400">
                        <span className="block truncate font-medium text-gray-800 dark:text-white/90">{p.label}</span>
                        {new Date(p.time).toLocaleString()}
                      </figcaption>
                    </figure>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>
      )}
    </>
  );
}
