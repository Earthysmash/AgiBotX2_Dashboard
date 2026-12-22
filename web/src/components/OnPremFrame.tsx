import { Radar } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { getJSON } from "../api";
import { useApp } from "../context";
import { Empty } from "./ui";

/** One view of X2 On-Prem in a frame: "map" (the 2D map with the robot, its way and the waypoints) or "3d" (the 3D
 *  point map). On-Prem draws it (?embed=1&view=...); the theme follows the console. */
export function OnPremFrame({ view, height = "56vh" }: { view: "map" | "3d"; height?: string }) {
  const { dark } = useApp();
  const [url, setUrl] = useState<string | null>(null);
  const [running, setRunning] = useState<boolean | null>(null);
  const [src, setSrc] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    let gone = false;
    const load = () =>
      getJSON<{ running: boolean; url: string }>("/api/onprem")
        .then((s) => {
          if (gone) return;
          setUrl(s.url);
          setRunning(s.running);
        })
        .catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => {
      gone = true;
      clearInterval(id);
    };
  }, []);
  useEffect(() => {
    if (running && url && !src) setSrc(`${url}/?embed=1&view=${view}&theme=${dark ? "dark" : "light"}`);
  }, [running, url, src, view, dark]);
  const post = useCallback(() => {
    if (url) frame.current?.contentWindow?.postMessage({ type: "x2-theme", dark }, new URL(url).origin);
  }, [url, dark]);
  useEffect(post, [post]);

  if (!src)
    return (
      <div className="map-canvas flex items-center justify-center rounded-xl" style={{ height }}>
        <Empty icon={<Radar className="h-6 w-6" />} title={running === false ? "X2 On-Prem isn't running" : "Loading X2 On-Prem…"}>
          {running === false ? "It starts with the console - or open the Maps page." : ""}
        </Empty>
      </div>
    );
  return <iframe ref={frame} src={src} onLoad={post} title={`X2 On-Prem ${view}`} className="w-full rounded-xl border-0" style={{ height }} />;
}
