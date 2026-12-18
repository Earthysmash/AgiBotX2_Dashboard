import { Save, Volume2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getJSON, send, type Settings as S } from "../api";
import { BridgeCommands, CopyBlock, SOC0 } from "../components/BridgeCommands";
import { Alert, Button, Card, CardHeader, Input, Label, PageHeader, Segmented, Toggle } from "../components/ui";
import { errorToast, useApp } from "../context";
import { cx } from "../util";

/** How this PC reaches the X2. On the robot's Wi-Fi only soc0 (192.168.88.88: MQTT, map data, camera bridge) is
 *  directly reachable; soc1 (maps, relocalization, navigation) goes through an SSH tunnel via soc0 (AgiBot's jump host). */
type LinkId = "lan" | "wifi";
const LINKS: Record<LinkId, Pick<S, "api_host" | "map_port" | "pnc_port" | "loc_state" | "mqtt" | "bridge_url">> = {
  lan: { api_host: "10.0.1.41", map_port: 50000, pnc_port: 53176, loc_state: "10.0.1.40:51057", mqtt: "10.0.1.40:1883", bridge_url: "ws://10.0.1.40:8765" },
  // soc1 (maps, relocalization, navigation) has its own address on the robot Wi-Fi (wifi0, seen 2026-12-14): no tunnel
  wifi: { api_host: "192.168.88.138", map_port: 50000, pnc_port: 53176, loc_state: "192.168.88.88:51057", mqtt: "192.168.88.88:1883", bridge_url: "ws://192.168.88.88:8765" },
};
const TUNNEL =
  "ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -L 50000:10.0.1.41:50000 -L 53176:10.0.1.41:53176 agi@192.168.88.88";

/** The robot's built-in speaker (GetVolume / SetVolume through the bridge, which needs the robot's message types). */
function SpeakerCard() {
  const { notify } = useApp();
  const [vol, setVol] = useState<number | null>(null);
  const [want, setWant] = useState(50);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    getJSON<{ volume: number }>("/api/volume")
      .then((r) => {
        setVol(r.volume);
        setWant(r.volume);
      })
      .catch((e) => setErr(String(e?.message ?? e)));
  }, []);
  const apply = async () => {
    setBusy(true);
    try {
      const r = await send("POST", "/api/volume", { volume: want });
      setVol(Number(r.volume));
      notify("success", { title: r.message });
    } catch (e) {
      notify("error", errorToast(e, "Couldn't set the robot's volume"));
    }
    setBusy(false);
  };
  return (
    <Card className="p-5 sm:p-6">
      <CardHeader title="Robot speaker" subtitle={vol == null ? "Volume of the robot's built-in speaker" : `Now ${vol} of 100`} />
      {err && vol == null ? (
        <Alert variant="warning" title="Can't read the volume">
          {err}. It goes through the camera bridge on soc0, started with the robot's message types (Sensors page shows how).
        </Alert>
      ) : (
        <div className="flex items-center gap-4">
          <Volume2 className="h-5 w-5 shrink-0 text-gray-500 dark:text-gray-400" />
          <input type="range" min={0} max={100} step={5} value={want} onChange={(e) => setWant(Number(e.target.value))} className="w-full accent-brand-500" aria-label="Speaker volume" />
          <span className="w-10 text-right text-sm font-medium tabular-nums text-gray-800 dark:text-white/90">{want}</span>
          <Button size="sm" onClick={apply} disabled={busy || want === vol}>
            {busy ? "Setting…" : "Set"}
          </Button>
        </div>
      )}
    </Card>
  );
}

function linkOf(s: S): LinkId | "custom" {
  const same = (id: LinkId) => (Object.keys(LINKS[id]) as (keyof typeof LINKS.lan)[]).every((k) => String(s[k]) === String(LINKS[id][k]));
  return same("lan") ? "lan" : same("wifi") ? "wifi" : "custom";
}

const FIELDS: { key: keyof S; label: string; hint: string; num?: boolean }[] = [
  { key: "api_host", label: "Robot API host (SOC1)", hint: "Maps, localization and navigation" },
  { key: "map_port", label: "Map / localization API port", hint: "AimDK HTTP JSON-RPC", num: true },
  { key: "pnc_port", label: "Navigation API port", hint: "PncService", num: true },
  { key: "loc_state", label: "Localization state (IP:PORT)", hint: "SLAMLocalizationService on SOC0" },
  { key: "mqtt", label: "Robot MQTT (IP:PORT)", hint: "Live state - subscribe only" },
  {
    key: "bridge_url",
    label: "Foxglove bridge URL",
    hint: "Cameras, LiDAR, joints, speaker volume, voice commands, robot speech, greeting, gestures and relocalize-from-pose all go through it. Empty = all of those off.",
  },
];

/** The robot addresses: the top bar's LAN / AP switch changes these on the console without this page. */
const ADDRESS_KEYS = ["api_host", "map_port", "pnc_port", "loc_state", "mqtt", "bridge_url"] as const;
/** Everything this page can change (version and data_dir are only shown). */
const EDITABLE: (keyof S)[] = ["read_only", "planner", "plan_inflate_m", "plan_via_max_m", ...ADDRESS_KEYS];

export function Settings() {
  const { state, notify, refresh } = useApp();
  const [s, setS] = useState<S | null>(null);
  // the settings as the console last reported them: Save sends only the fields changed since, so an address this form
  // still shows from before a LAN / AP switch in the top bar can't switch the link back
  const [base, setBase] = useState<S | null>(null);
  const pcWifi = state?.pc_wifi;
  const link = state?.link;
  const [busy, setBusy] = useState(false);
  /** all=false: refresh only the address fields of the form (other edits not saved yet stay); all=true: everything. */
  const load = useCallback(
    (all: boolean) =>
      getJSON<S>("/api/settings").then((fresh) => {
        setBase(fresh);
        setS((cur) => (cur && !all ? { ...cur, ...Object.fromEntries(ADDRESS_KEYS.map((k) => [k, fresh[k]])) } : fresh));
      }),
    [],
  );
  useEffect(() => {
    load(false).catch((e) => notify("error", errorToast(e, "Couldn't load the settings")));
  }, [load, link, notify]);         // again whenever the link changes (the top bar's LAN / AP switch)
  if (!s) return <PageHeader title="Settings" />;

  const changed = base ? EDITABLE.filter((k) => String(s[k]) !== String(base[k])) : [];
  const save = async () => {
    setBusy(true);
    try {
      const r = await send("POST", "/api/settings", Object.fromEntries(changed.map((k) => [k, s[k]])));
      notify("success", { title: r.message, reason: "Robot addresses apply within a few seconds - no restart needed." });
      refresh();
      await load(true).catch(() => {});
    } catch (e) {
      notify("error", errorToast(e, "Couldn't save the settings"));
    }
    setBusy(false);
  };

  return (
    <>
      <PageHeader title="Settings" />
      <div className="grid grid-cols-12 gap-4 md:gap-6">
        <div className="col-span-12 space-y-4 md:space-y-6 xl:col-span-5">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Safety" subtitle="Applies immediately after saving" />
            <Toggle on={s.read_only} onChange={(v) => setS({ ...s, read_only: v })} label="Read-only mode - block every command that changes the robot" />
            <Alert variant="info" title="Navigation speed is set by the robot" className="mt-6">
              Its path-following controller (MPPI) caps forward speed at 0.5 m/s, overall limit 0.8 m/s (robot config, firmware v1.0.0.31). The HTTP navigation command has no speed field, so this console cannot lower it.
            </Alert>
            <Alert variant="warning" title="The STOP button is not an emergency stop" className="mt-4">
              Keep the robot's own emergency stop within reach while it guides visitors.
            </Alert>
          </Card>
          <Card className="p-5 sm:p-6">
            <CardHeader title="Route planning" subtitle="How Go and tours choose the route" />
            <Segmented
              value={s.planner}
              onChange={(v) => setS({ ...s, planner: v })}
              options={[
                { value: "console", label: "Console plans (A*)" },
                { value: "robot", label: "Robot plans" },
              ]}
            />
            <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
              {s.planner === "console"
                ? "The console plans on the saved map from the robot's position and sends via-points one by one; the robot still avoids obstacles locally. If the robot position is unknown, the goal goes straight to the robot."
                : "The goal is sent straight to the robot; its own planner picks the route."}
            </p>
            <div className="mt-5 grid grid-cols-2 gap-4">
              <div>
                <Label htmlFor="inflate">Wall clearance (m)</Label>
                <Input id="inflate" type="number" step={0.05} min={0.15} max={1.5} value={s.plan_inflate_m} onChange={(e) => setS({ ...s, plan_inflate_m: Number(e.target.value) })} />
              </div>
              <div>
                <Label htmlFor="viamax">Longest leg (m)</Label>
                <Input id="viamax" type="number" step={1} min={2} max={30} value={s.plan_via_max_m} onChange={(e) => setS({ ...s, plan_via_max_m: Number(e.target.value) })} />
              </div>
            </div>
            <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">Used when the console plans. The robot pauses briefly at each via-point. Save with “Save settings”.</p>
            {s.plan_inflate_m < 0.4 && (
              <p className="mt-2 text-theme-xs text-warning-600 dark:text-warning-500">
                Below 0.4 m the console's route can squeeze through gaps narrower than the robot (about 0.8 m). The robot's own planner may still refuse them - then the console stops the trip and marks the gap on the map.
              </p>
            )}
          </Card>
          <SpeakerCard />
          <Card className="p-5 sm:p-6">
            <CardHeader title="About" />
            <dl className="space-y-3 text-theme-sm">
              <div className="flex justify-between gap-4">
                <dt className="text-gray-500 dark:text-gray-400">Console</dt>
                <dd className="font-medium text-gray-800 dark:text-white/90">v{s.version}</dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-gray-500 dark:text-gray-400">Data folder</dt>
                <dd className="truncate font-medium text-gray-800 dark:text-white/90" title={s.data_dir}>
                  {s.data_dir}
                </dd>
              </div>
            </dl>
          </Card>
        </div>

        <div className="col-span-12 xl:col-span-7">
          <Card className="p-5 sm:p-6">
            <CardHeader title="Robot connection" subtitle="Applies within a few seconds after saving" />
            <Label>Connect through</Label>
            <Segmented
              value={linkOf(s)}
              onChange={(v) => v !== "custom" && setS({ ...s, ...LINKS[v as LinkId] })}
              options={[
                { value: "lan", label: "LAN cable" },
                { value: "wifi", label: "Robot Wi-Fi (AP)" },
                { value: "custom", label: "Custom", disabled: true },
              ]}
            />
            {linkOf(s) === "wifi" ? (
              <div className="mt-4 space-y-3 rounded-xl bg-gray-50 p-4 text-theme-sm text-gray-600 dark:bg-white/[0.03] dark:text-gray-400">
                <p>
                  <b className="text-gray-800 dark:text-white/90">1.</b> Connect this PC's Wi-Fi to <b>your</b> robot's hotspot - its name is the robot's serial
                  number (check the label: another X2 nearby has its own hotspot).
                  {pcWifi && (
                    <span className={cx("mt-1 block font-medium", pcWifi.on_robot_ap ? "text-success-600 dark:text-success-500" : "text-warning-600 dark:text-warning-500")}>
                      {pcWifi.on_robot_ap
                        ? `This PC is on the robot's hotspot${pcWifi.ssid ? ` ("${pcWifi.ssid}")` : ""}.`
                        : `This PC's Wi-Fi is ${pcWifi.ssid ? `on "${pcWifi.ssid}"` : "not connected"} now - not the robot's hotspot. Windows may switch back to a network with internet: turn off "Connect automatically" for it while you work with the robot.`}
                    </span>
                  )}
                </p>
                <div>
                  <p className="mb-2">
                    <b className="text-gray-800 dark:text-white/90">2.</b> Nothing else to start: the navigation board (maps, relocalization, navigation) is on the
                    robot Wi-Fi too - at <b>192.168.88.138</b> on the robot we tested (yours may differ). Only if it does not answer there (its address is
                    different, or the hotspot keeps devices apart): open this tunnel, keep the window open, type the robot password, and set the API host to
                    127.0.0.1.
                  </p>
                  <CopyBlock text={TUNNEL} />
                </div>
                <div>
                  <p className="mb-2">
                    <b className="text-gray-800 dark:text-white/90">3.</b> Bridge (cameras, LiDAR, joints, speaker, voice commands, robot speech, greeting):
                    start it once after the robot is switched on.
                    The same bridge also answers on the LAN, so there's nothing to restart when you switch.
                  </p>
                  <BridgeCommands host={SOC0.wifi} />
                </div>
                <p>Live state, localization and the camera come from soc0 (192.168.88.88); maps and navigation from soc1 (192.168.88.138).</p>
              </div>
            ) : (
              <p className="mt-2 text-theme-xs text-gray-500 dark:text-gray-400">
                {linkOf(s) === "lan" ? "This PC on the robot's LAN: Ethernet set to 10.0.1.100/24." : "Addresses edited by hand."}
              </p>
            )}
            <div className="mt-6 grid grid-cols-1 gap-5 sm:grid-cols-2">
              {FIELDS.map((f) => (
                <div key={f.key} className={f.key === "bridge_url" ? "sm:col-span-2" : ""}>
                  <Label htmlFor={f.key}>{f.label}</Label>
                  <Input
                    id={f.key}
                    type={f.num ? "number" : "text"}
                    value={String(s[f.key] ?? "")}
                    onChange={(e) => setS({ ...s, [f.key]: f.num ? Number(e.target.value) : e.target.value })}
                  />
                  <p className="mt-1.5 text-theme-xs text-gray-500 dark:text-gray-400">{f.hint}</p>
                </div>
              ))}
            </div>
            <div className="mt-8 flex items-center justify-end gap-3">
              {changed.length > 0 && (
                <span className="text-theme-xs text-warning-600 dark:text-warning-500">
                  Not saved yet: {changed.length} change{changed.length === 1 ? "" : "s"}
                </span>
              )}
              <Button onClick={save} disabled={busy || changed.length === 0} title={changed.length ? undefined : "Nothing changed"}>
                <Save className="h-4 w-4" /> Save settings
              </Button>
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
