import { ArrowDown, ArrowLeftRight, ArrowUp, Gamepad2, Power, PowerOff, RotateCcw, RotateCw, Square } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from "react";
import { getJSON, send } from "../api";
import { errorToast, useApp } from "../context";
import { Badge, Button, Card, CardHeader, Segmented } from "./ui";
import { cx } from "../util";

/** GET /api/teleop (x2console/teleop.py) */
export type TeleopStatus = {
  state: "off" | "enabling" | "on" | "disabling";
  reason: string;
  source: string;
  priority: number;
  can_enable: string | null;          // why Enable would be refused now (null: allowed)
  sending: boolean;
  out: [number, number, number];      // forward m/s, sideways m/s (+ left), turn rad/s (+ left) - what the robot gets
  sent: number;
  errors: number;
  controller: string | null;          // the input source the robot obeys now
  limits: { forward: number; backward: number; lateral: number; turn: number };
  idle_off_s: number;
  simulated: boolean;
};

type Act = "fwd" | "back" | "left" | "right" | "sleft" | "sright";
const KEYS: Record<string, Act> = {
  KeyW: "fwd", ArrowUp: "fwd", KeyS: "back", ArrowDown: "back", KeyA: "left", ArrowLeft: "left",
  KeyD: "right", ArrowRight: "right", KeyQ: "sleft", KeyE: "sright",
};
// Fast = the remote's own limits in the robot's default LOW speed mode (forward 0.8, back 1.0, turning and sideways 1.0).
// The robot steps sideways only from about 0.5 m/s, and walks from about 0.1 m/s (AimDK docs).
const SPEEDS = {
  slow: { fwd: 0.3, back: 0.3, turn: 0.5, side: 0.5 },
  normal: { fwd: 0.55, back: 0.5, turn: 0.8, side: 0.7 },
  fast: { fwd: 0.8, back: 1.0, turn: 1.0, side: 1.0 },
};
type Speed = keyof typeof SPEEDS;
const WHO: Record<string, string> = {
  sdk_x2_console: "this PC", rc: "the remote (it overrides this PC)", app_proxy: "AgiBot's app", pnc: "the robot's navigation",
  interaction: "the robot's interaction", vr: "VR teleop", linkswarm: "linkswarm",
};
const dead = (v: number) => (Math.abs(v) < 0.15 ? 0 : v);

/** Drive the robot from this PC: hold W/S (or ↑/↓) to walk, A/D (←/→) to turn, Q/E to step sideways - or the pad
 *  below, or a gamepad (hold LB or RB, left stick walks and turns, right stick steps sideways). Releasing stops it.
 *  compact: the Mapping page's version. */
export function TeleopPanel({ compact = false }: { compact?: boolean }) {
  const { confirm, notify } = useApp();
  const [st, setSt] = useState<TeleopStatus | null>(null);
  const [speed, setSpeed] = useState<Speed>(() => (localStorage.getItem("x2-teleop-speed") as Speed) || "slow");
  const [held, setHeld] = useState<Set<Act>>(new Set());
  const [pad, setPad] = useState(false);              // a gamepad with LB/RB held is driving
  const heldRef = useRef(held);
  const speedRef = useRef(speed);
  const onRef = useRef(false);
  const moving = useRef(false);
  const inflight = useRef(false);
  heldRef.current = held;
  speedRef.current = speed;
  const on = st?.state === "on";
  onRef.current = on;

  const load = useCallback(() => {
    getJSON<TeleopStatus>("/api/teleop").then(setSt).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(load, on ? 500 : 1500);
    return () => clearInterval(id);
  }, [load, on]);
  useEffect(() => {
    localStorage.setItem("x2-teleop-speed", speed);
  }, [speed]);

  const release = useCallback(() => {
    setHeld(new Set());
    if (moving.current) {
      moving.current = false;
      send("POST", "/api/teleop/stop").catch(() => {});
    }
  }, []);

  // keyboard: only while teleop is on, never while typing in a field; leaving the window lets go of everything
  useEffect(() => {
    if (!on) return;
    const typing = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    };
    const down = (e: KeyboardEvent) => {
      if (typing(e)) return;
      if (e.code === "Space") {
        e.preventDefault();
        release();
        return;
      }
      const a = KEYS[e.code];
      if (!a) return;
      e.preventDefault();
      if (!heldRef.current.has(a)) setHeld((h) => new Set(h).add(a));
    };
    const up = (e: KeyboardEvent) => {
      const a = KEYS[e.code];
      if (!a) return;
      setHeld((h) => {
        const n = new Set(h);
        n.delete(a);
        return n;
      });
    };
    const away = () => release();
    const hidden = () => document.hidden && release();
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", away);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", away);
      document.removeEventListener("visibilitychange", hidden);
      release();
    };
  }, [on, release]);

  // 20 times a second while something is held: the drive command (the console stops the robot without it);
  // and at once when a key is pressed or let go (no wait for the next tick)
  const tick = useRef<() => void>(() => {});
  useEffect(() => {
    if (on) tick.current();
  }, [held, on]);
  useEffect(() => {
    if (!on) return;
    tick.current = () => {
      const s = SPEEDS[speedRef.current];
      const h = heldRef.current;
      let vx = (h.has("fwd") ? s.fwd : 0) - (h.has("back") ? s.back : 0);
      let wz = (h.has("left") ? s.turn : 0) - (h.has("right") ? s.turn : 0);
      let vy = (h.has("sleft") ? s.side : 0) - (h.has("sright") ? s.side : 0);
      const gp = navigator.getGamepads?.().find((g) => g && g.connected);
      const man = !!gp && !!(gp.buttons[4]?.pressed || gp.buttons[5]?.pressed);
      setPad((p) => (p !== man ? man : p));
      if (gp && man) {
        const fy = -dead(gp.axes[1] ?? 0);
        vx = fy >= 0 ? fy * s.fwd : fy * s.back;
        wz = -dead(gp.axes[0] ?? 0) * s.turn;
        vy = Math.abs(dead(gp.axes[2] ?? 0)) > 0.5 ? -Math.sign(gp.axes[2]) * s.side : 0;
      }
      const go = vx !== 0 || vy !== 0 || wz !== 0;
      if (go) {
        moving.current = true;
        if (inflight.current) return;                         // the last one is still on its way: the next tick sends
        inflight.current = true;
        send("POST", "/api/teleop/cmd", { vx, vy, wz })
          .catch((e) => {
            release();
            notify("warning", errorToast(e, "Teleop stopped"));
            load();
          })
          .finally(() => {
            inflight.current = false;
          });
      } else if (moving.current) {
        moving.current = false;
        send("POST", "/api/teleop/stop").catch(() => {});
      }
    };
    const id = setInterval(() => tick.current(), 50);
    return () => {
      clearInterval(id);
      tick.current = () => {};
    };
  }, [on, load, notify, release]);

  const enable = async () => {
    const yes = await confirm({
      title: "Drive the robot from this PC?",
      lines: [
        "The robot will WALK while you hold a drive key. Unplug the LAN cable first - walking pulls on it.",
        "Clear the area. Keep the remote in hand: it overrides this PC at any time, and it has the emergency stop.",
        "It walks open-loop: it does not avoid obstacles. Releasing the key stops it.",
        "The console registers its own input source on the robot (sdk_x2_console, priority 30) and disables it when you switch off.",
      ],
      ok: "Enable teleop",
      danger: true,
    });
    if (!yes) return;
    try {
      const r = await send("POST", "/api/teleop/enable", {}, true);
      notify("success", r.message);
    } catch (e) {
      notify("error", errorToast(e, "Couldn't enable teleop"));
    }
    load();
  };
  const disable = async () => {
    release();
    try {
      await send("POST", "/api/teleop/disable");
    } catch (e) {
      notify("error", errorToast(e, "Couldn't switch teleop off"));
    }
    load();
  };
  const stopNow = () => {
    setHeld(new Set());
    moving.current = false;
    send("POST", "/api/teleop/stop").catch(() => {});
  };

  const hold = (a: Act) => ({
    onPointerDown: (e: RPointerEvent<HTMLButtonElement>) => {
      if (!on) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      setHeld((h) => new Set(h).add(a));
    },
    onPointerUp: () =>
      setHeld((h) => {
        const n = new Set(h);
        n.delete(a);
        return n;
      }),
    onPointerCancel: () => release(),
    onLostPointerCapture: () =>
      setHeld((h) => {
        const n = new Set(h);
        n.delete(a);
        return n;
      }),
  });

  const out = st?.out ?? [0, 0, 0];
  const who = st?.controller ? WHO[st.controller] ?? st.controller : null;
  const tone = !st ? "light" : st.state === "on" ? (st.sending ? "success" : "primary") : st.state === "off" ? "light" : "warning";
  const label = !st ? "…" : st.state === "on" ? (st.sending ? "Driving" : "On · idle") : st.state === "off" ? "Off" : st.state === "enabling" ? "Enabling…" : "Switching off…";

  // a plain function (not a component): the same <button> stays mounted while held, so its pointer capture holds
  const key = (a: Act, title: string, children: ReactNode) => (
    <button
      key={a}
      type="button"
      title={title}
      disabled={!on}
      {...hold(a)}
      className={cx(
        "flex select-none items-center justify-center rounded-xl border text-gray-700 transition-colors touch-none dark:text-gray-200",
        compact ? "h-12" : "h-16",
        held.has(a) ? "border-brand-500 bg-brand-500 text-white dark:text-white" : "border-gray-200 bg-white hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:hover:bg-white/5",
        !on && "cursor-not-allowed opacity-40",
      )}
    >
      {children}
    </button>
  );

  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title={compact ? "Drive from this PC" : "Teleop"}
        subtitle={compact ? "Walk the mapping route with the keyboard - the remote still overrides" : "Walk the robot from the keyboard, the pad or a gamepad"}
        right={
          <div className="flex items-center gap-2">
            {st?.simulated && <Badge tone="info">Simulated</Badge>}
            <Badge tone={tone} dot>{label}</Badge>
          </div>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        {on ? (
          <Button variant="outline" onClick={disable}>
            <PowerOff className="h-4 w-4" /> Switch off
          </Button>
        ) : (
          <Button onClick={enable} disabled={!st || st.state !== "off" || !!st.can_enable} title={st?.can_enable ?? undefined}>
            <Power className="h-4 w-4" /> Enable
          </Button>
        )}
        <div className="w-[240px]">
          <Segmented value={speed} onChange={setSpeed} options={[{ value: "slow", label: "Slow" }, { value: "normal", label: "Normal" }, { value: "fast", label: "Fast" }]} />
        </div>
        <Button variant="danger" onClick={stopNow} disabled={!on} className="ml-auto">
          <Square className="h-4 w-4" /> STOP
        </Button>
      </div>

      {st?.state === "off" && (st.can_enable || st.reason) && (
        <p className="mb-4 rounded-lg bg-gray-50 px-3 py-2 text-theme-xs text-gray-600 dark:bg-white/[0.03] dark:text-gray-400">
          {st.can_enable ? `Can't enable: ${st.can_enable}.` : `Last switched off: ${st.reason}.`}
        </p>
      )}

      <div className={cx("mx-auto grid grid-cols-3 gap-2", compact ? "max-w-[260px]" : "max-w-[340px]")}>
        {key("sleft", "Step left (Q)", <><ArrowLeftRight className="h-4 w-4" /><span className="ml-1 text-theme-xs">Q</span></>)}
        {key("fwd", "Walk forward (W / ↑)", <ArrowUp className="h-5 w-5" />)}
        {key("sright", "Step right (E)", <><span className="mr-1 text-theme-xs">E</span><ArrowLeftRight className="h-4 w-4" /></>)}
        {key("left", "Turn left (A / ←)", <RotateCcw className="h-5 w-5" />)}
        <button
          type="button"
          onClick={stopNow}
          disabled={!on}
          title="Stop (Space)"
          className={cx("flex items-center justify-center rounded-xl bg-error-500 font-semibold text-white", compact ? "h-12" : "h-16", !on && "opacity-40")}
        >
          <Square className="h-4 w-4" />
        </button>
        {key("right", "Turn right (D / →)", <RotateCw className="h-5 w-5" />)}
        <span />
        {key("back", "Walk back (S / ↓)", <ArrowDown className="h-5 w-5" />)}
        <span />
      </div>

      <div className="mt-4 grid grid-cols-3 gap-3 text-center">
        {[
          ["Forward", `${out[0].toFixed(2)} m/s`],
          ["Sideways", `${out[1].toFixed(2)} m/s`],
          ["Turn", `${Math.round((out[2] * 180) / Math.PI)}°/s`],
        ].map(([k, v]) => (
          <div key={k} className="rounded-xl bg-gray-50 p-2.5 dark:bg-white/[0.03]">
            <p className="text-theme-xs text-gray-500 dark:text-gray-400">{k}</p>
            <p className="mt-0.5 text-sm font-semibold text-gray-800 dark:text-white/90">{v}</p>
          </div>
        ))}
      </div>

      <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
        {on
          ? `In control on the robot: ${who ?? "not reported yet"}. ${pad ? "Gamepad driving. " : ""}Release to stop; off by itself after ${Math.round((st?.idle_off_s ?? 180) / 60)} min without driving.`
          : "Hold W/S (↑/↓) to walk, A/D (←/→) to turn, Q/E to step sideways, Space stops. Gamepad: hold LB or RB and use the sticks."}
      </p>
      {!compact && (
        <ul className="mt-4 space-y-1.5 border-t border-gray-100 pt-4 text-theme-xs text-gray-500 dark:border-gray-800 dark:text-gray-400">
          <li className="flex gap-2">
            <Gamepad2 className="h-4 w-4 shrink-0" /> The console sends the robot's walking command 50 times a second only while you hold a key; the robot itself stops 0.2 s after the last one.
          </li>
          <li>• Speeds: up to {st?.limits.forward ?? 0.6} m/s forward, {st?.limits.turn ?? 0.8} rad/s turning - the robot steps sideways only from about 0.5 m/s.</li>
          <li>• The remote, AgiBot's app and the robot's own navigation all take over from this PC (higher priority). Mode changes stay on the remote.</li>
        </ul>
      )}
    </Card>
  );
}
