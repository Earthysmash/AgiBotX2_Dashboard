import { Radar } from "lucide-react";

/** Opens the console's On-Prem page (X2 On-Prem inside the console - no second dashboard to switch to). */
export function OnPremButton({ label = "On-Prem" }: { label?: string }) {
  return (
    <a
      href="#/onprem"
      className="inline-flex items-center gap-1.5 rounded-lg bg-brand-500 px-3 py-1.5 text-theme-xs font-medium text-white shadow-theme-xs hover:bg-brand-600"
    >
      <Radar className="h-3.5 w-3.5" /> {label}
    </a>
  );
}

/** Readiness lines -> the same, with an On-Prem button on the line saying the robot's map licence is refused. */
export const withOnPrem = <T extends { text: string }>(items: T[]) =>
  items.map((it) => (/\(robot license\)/i.test(it.text) ? { ...it, action: <OnPremButton /> } : it));
