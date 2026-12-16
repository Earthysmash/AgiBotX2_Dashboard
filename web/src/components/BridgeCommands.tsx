// How the operator starts the robot's ROS 2 bridge (foxglove_bridge on soc0). The console never starts or stops
// anything on the robot itself: these are one-line PowerShell commands the operator runs (robot password asked).
//
// The bridge is started detached from the SSH session (setsid nohup), so it keeps running when SSH drops, the LAN
// cable comes out or the link switches between LAN and the robot Wi-Fi: one bridge serves both addresses at once,
// until the robot restarts. It goes through `bash -ic` so it gets the same environment as an interactive login
// (~/.bashrc loads AgiBot's ROS discovery settings), plus AgiBot's message types (joints, speaker, speech, motions).
// Its output goes to /dev/null; the only files are ros2 launch's own temporary parameter files in /tmp, as when started by hand.
// min_qos_depth:=10: the bridge's own default keeps only the newest message per topic (depth 1), and the robot sends
// its microphone sound two 30 ms pieces at a time, so about 15 % of it was lost (measured 2026-12-14). It is a
// setting of this bridge process only; nothing on the robot changes.
import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { cx } from "../util";

/** soc0 (runs the bridge) on each link */
export const SOC0 = { lan: "10.0.1.40", wifi: "192.168.88.88" } as const;

/** soc0's address for the link in use; "custom": the host of the bridge URL, else the LAN address */
export function soc0Host(link?: string | null, bridgeUrl?: string | null): string {
  if (link === "lan" || link === "wifi") return SOC0[link];
  try {
    return (bridgeUrl && new URL(bridgeUrl).hostname) || SOC0.lan;
  } catch {
    return SOC0.lan;
  }
}

const SOURCE = "source /opt/ros/humble/setup.bash; for f in /agibot/software/common/share/*_msgs/local_setup.bash; do source $f; done";

/** (Re)start: stop any old bridge, start one with the robot's message types, print what runs after 5 s. */
export const bridgeStart = (host: string) =>
  `ssh -t agi@${host} 'bash -ic ''pkill -x foxglove_bridge; sleep 1; ${SOURCE}; ` +
  `setsid nohup ros2 launch foxglove_bridge foxglove_bridge_launch.xml min_qos_depth:=10 > /dev/null 2>&1 < /dev/null & ` +
  `sleep 5; pgrep -ax foxglove_bridge || echo bridge not running'''`;
export const bridgeCheck = (host: string) => `ssh agi@${host} 'pgrep -ax foxglove_bridge || echo bridge not running'`;
export const bridgeStop = (host: string) => `ssh agi@${host} 'pkill -x foxglove_bridge && echo bridge stopped || echo no bridge was running'`;

export function CopyBlock({ text, small = false }: { text: string; small?: boolean }) {
  const [done, setDone] = useState(false);
  return (
    <div className="relative">
      <pre className={cx("whitespace-pre-wrap break-all rounded-lg bg-gray-900 pr-11 font-mono leading-5 text-gray-100 dark:bg-gray-950", small ? "p-2 text-[11px]" : "p-3 text-[12px]")}>
        {text}
      </pre>
      <button
        type="button"
        title="Copy"
        onClick={() =>
          navigator.clipboard?.writeText(text).then(() => {
            setDone(true);
            setTimeout(() => setDone(false), 1400);
          })
        }
        className={cx("absolute right-2 flex h-7 w-7 items-center justify-center rounded-md bg-white/10 text-gray-300 hover:bg-white/20", small ? "top-1" : "top-2")}
      >
        {done ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
}

/** Start / check / stop commands for the bridge on soc0 at `host`. */
export function BridgeCommands({ host }: { host: string }) {
  return (
    <div className="space-y-2">
      <CopyBlock text={bridgeStart(host)} />
      <p className="text-theme-xs opacity-80">
        Paste it into PowerShell and type the robot password. It stops any old bridge, starts the new one and shows it
        running, then returns - the bridge keeps running after the window closes, when SSH drops or when you switch LAN/AP,
        until the robot restarts. Check it, or stop it:
      </p>
      <CopyBlock text={bridgeCheck(host)} small />
      <CopyBlock text={bridgeStop(host)} small />
    </div>
  );
}
