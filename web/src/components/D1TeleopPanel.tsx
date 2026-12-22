import { ArrowDown, ArrowLeftRight, ArrowUp, Footprints, Power, PowerOff, RotateCcw, RotateCw, Square } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from "react";
import { getJSON, send } from "../api";
import { errorToast, useApp } from "../context";
import type { D1Motion } from "../d1";
import { cx } from "../util";
import { Badge, Button, Card, CardHeader, Segmented, type Tone } from "./ui";

// The same keys and pad as the X2's TeleopPanel: W/S walk, A/D turn, Q/E step sideways, Space stops.
type Act = "fwd" | "back" | "left" | "right" | "sleft" | "sright";
const KEYS: Record<string, Act> = {
  KeyW: "fwd", ArrowUp: "fwd", KeyS: "back", ArrowDown: "back", KeyA: "left", ArrowLeft: "left",
  KeyD: "right", ArrowRight: "right", KeyQ: "sleft", KeyE: "sright",
};
// Fractions of the D1's full teleop command (the robot-side bridge hands them to the SDK's high-level move()); the
// console caps them at 0.8 / 0.6 / 0.8 (x2console/d1.py TELEOP_MAX), the D1 server at 1.0.
const SPEEDS = {
  slow: { fwd: 0.3, back: 0.2, turn: 0.4, side: 0.3 },
  normal: { fwd: 0.5, back: 0.3, turn: 0.6, side: 0.4 },
  fast: { fwd: 0.8, back: 0.4, turn: 0.8, side: 0.6 },
};
type Speed = keyof typeof SPEEDS;
const ROBOT_MODE: Record<number, string> = {
  0: "lying down (damping)", 1: "standing", 18: "walking", 21: "recovering", 10: "SDK mode 10", 51: "SDK mode 51",
};
const D1 = "/api/d1/x";

/** Drive the D1 from the console through the D1 server's own interlock (d1\motion_status.py) and the robot-side
 *  bridge (robot_follow.py --selectable): Teleop or Follow, arm, stand up, hold a key to walk. */
export function D1TeleopPanel({ up }: { up: boolean }) {
  const { confirm, notify } = useApp();
  const [m, setM] = useState<D1Motion | null>(null);
  const [speed, setSpeed] = useState<Speed>(() => (localStorage.getItem("d1-teleop-speed") as Speed) || "slow");
  const [held, setHeld] = useState<Set<Act>>(new Set());
  const [busy, setBusy] = useState(false);
  const heldRef = useRef(held);
  const speedRef = useRef(speed);
  const moving = useRef(false);
  const inflight = useRef(false);
  heldRef.current = held;
  speedRef.current = speed;

  const online = !!m?.online;
  const teleop = online && m?.mode === "teleop" && m?.selected_mode === "teleop";
  const armed = online && !!m?.requested;
  const special = online && m?.special_action && m.special_action !== "idle";
  const drive = teleop && armed && !special;

  const load = useCallback(() => {
    if (!up) {
      setM(null);
      return;
    }
    getJSON<D1Motion>(`${D1}/api/motion`).then(setM).catch(() => setM(null));
  }, [up]);
  useEffect(() => {
    load();
    const id = setInterval(load, armed ? 300 : 1000);
    return () => clearInterval(id);
  }, [load, armed]);
  useEffect(() => {
    localStorage.setItem("d1-teleop-speed", speed);
  }, [speed]);

  const post = useCallback((path: string, body: object) => send("POST", `${D1}${path}`, body), []);
  const release = useCallback(() => {
    setHeld(new Set());
    if (moving.current) {
      moving.current = false;
      post("/api/teleop", { deadman: false, command: [0, 0, 0] }).catch(() => {});
    }
  }, [post]);

  // keyboard: only while driving, never while typing in a field; leaving the window lets go of everything
  useEffect(() => {
    if (!drive) return;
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
    const up_ = (e: KeyboardEvent) => {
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
    window.addEventListener("keyup", up_);
    window.addEventListener("blur", away);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up_);
      window.removeEventListener("blur", away);
      document.removeEventListener("visibilitychange", hidden);
      release();
    };
  }, [drive, release]);

  // 10 times a second while something is held (the D1 server drops a command after 0.35 s)
  useEffect(() => {
    if (!drive) return;
    const id = setInterval(() => {
      const s = SPEEDS[speedRef.current];
      const h = heldRef.current;
      const vx = (h.has("fwd") ? s.fwd : 0) - (h.has("back") ? s.back : 0);
      const vy = (h.has("sleft") ? s.side : 0) - (h.has("sright") ? s.side : 0);
      const wz = (h.has("left") ? s.turn : 0) - (h.has("right") ? s.turn : 0);
      if (vx || vy || wz) {
        moving.current = true;
        if (inflight.current) return;
        inflight.current = true;
        post("/api/teleop", { deadman: true, command: [vx, vy, wz] })
          .catch((e) => {
            release();
            notify("warning", errorToast(e, "The D1 stopped taking drive commands"));
            load();
          })
          .finally(() => {
            inflight.current = false;
          });
      } else if (moving.current) {
        moving.current = false;
        post("/api/teleop", { deadman: false, command: [0, 0, 0] }).catch(() => {});
      }
    }, 100);
    return () => clearInterval(id);
  }, [drive, post, release, notify, load]);

  const act = async (what: string, path: string, body: object, ok?: string) => {
    setBusy(true);
    try {
      await post(path, body);
      if (ok) notify("success", ok);
    } catch (e) {
      notify("error", errorToast(e, `Couldn't ${what}`));
    }
    setBusy(false);
    load();
  };
  const stopNow = () => {
    setHeld(new Set());
    moving.current = false;
    post("/api/motion", { action: "stop" }).catch(() => {});
    setTimeout(load, 200);
  };
  const enable = async () => {
    const follow = m?.mode === "follow";
    const yes = await confirm({
      title: follow ? "Let the D1 follow the person it targets?" : "Drive the D1 from this PC?",
      lines: follow
        ? ["The D1 will WALK BY ITSELF towards the person the D1 server targets.", "Clear the area and keep the D1 remote in hand: it has the emergency stop."]
        : ["The D1 walks while you hold a drive key and stops when you let go (0.35 s).", "It does not avoid obstacles. Clear the area and keep the D1 remote in hand: it has the emergency stop."],
      ok: follow ? "Start following" : "Enable teleop",
      danger: true,
    });
    if (yes) await act("arm the D1", "/api/motion", { action: "start" }, follow ? "Following" : "Teleop on - hold a key to walk");
  };

  const hold = (a: Act) => ({
    onPointerDown: (e: RPointerEvent<HTMLButtonElement>) => {
      if (!drive) return;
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
  const key = (a: Act, title: string, children: ReactNode) => (
    <button
      key={a}
      type="button"
      title={title}
      disabled={!drive}
      {...hold(a)}
      className={cx(
        "flex h-16 select-none items-center justify-center rounded-xl border text-gray-700 transition-colors touch-none dark:text-gray-200",
        held.has(a) ? "border-brand-500 bg-brand-500 text-white dark:text-white" : "border-gray-200 bg-white hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:hover:bg-white/5",
        !drive && "cursor-not-allowed opacity-40",
      )}
    >
      {children}
    </button>
  );

  const state = !up ? "D1 server off" : !m ? "…" : !online ? "Bridge offline" : armed ? (m.mode === "follow" ? "Following" : "Armed") : m.state;
  const tone: Tone = !online ? "light" : armed ? "success" : m?.state === "READY" ? "primary" : m?.state === "FAULT" ? "error" : "warning";
  const cmd = m?.command ?? [0, 0, 0];
  const canPick = online && !!m?.selectable && m?.state === "READY" && !armed && !special;
  const canStand = teleop && !armed && !special && m?.state === "READY" && m?.robot_mode === 0;
  const canArm = online && !armed && !special && (m?.state === "READY" || m?.state === "ACTIVE") &&
    (m?.mode === "teleop" ? m?.robot_mode === 1 || m?.robot_mode === 18 : m?.robot_mode === 1);

  return (
    <Card className="p-5 sm:p-6">
      <CardHeader
        title="Teleop"
        subtitle="Walk the D1 from the keyboard or the pad - through its own bridge on the robot"
        right={<Badge tone={tone} dot>{state}</Badge>}
      />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="w-full sm:w-[220px]">
          <Segmented
            value={(m?.selected_mode ?? "teleop") as "teleop" | "follow"}
            onChange={(v) => act("switch mode", "/api/motion", { action: "select_mode", mode: v })}
            options={[{ value: "teleop", label: "Teleop", disabled: !canPick }, { value: "follow", label: "Follow", disabled: !canPick }]}
          />
        </div>
        {armed ? (
          <Button variant="outline" disabled={busy} onClick={() => act("switch off", "/api/motion", { action: "stop" })}>
            <PowerOff className="h-4 w-4" /> Switch off
          </Button>
        ) : (
          <Button disabled={busy || !canArm} onClick={enable}>
            <Power className="h-4 w-4" /> Enable
          </Button>
        )}
        <Button variant="outline" disabled={busy || !canStand} onClick={() => act("stand the D1 up", "/api/teleop", { action: "stand" }, "Standing up")}>
          <Footprints className="h-4 w-4" /> Stand up
        </Button>
        <Button variant="danger" onClick={stopNow} disabled={!online} className="sm:ml-auto">
          <Square className="h-4 w-4" /> STOP
        </Button>
      </div>

      <div className="mb-4 w-full sm:w-[260px]">
        <Segmented value={speed} onChange={setSpeed} options={[{ value: "slow", label: "Slow" }, { value: "normal", label: "Normal" }, { value: "fast", label: "Fast" }]} />
      </div>

      {(!online || m?.error || special) && (
        <p className="mb-4 rounded-lg bg-gray-50 px-3 py-2 text-theme-xs text-gray-600 dark:bg-white/[0.03] dark:text-gray-400">
          {!up
            ? "Start the D1 server first (D1 → Setup)."
            : !online
              ? "No robot bridge: open the SSH tunnel (-R 18081) and start run_follow.sh --enable-motion --selectable on the D1 (D1 → Setup, steps 2-3)."
              : special
                ? `A special action is running (${m?.special_action}) - finish or recover it in the D1 panel.`
                : `D1: ${m?.error}`}
        </p>
      )}

      <div className="mx-auto grid max-w-[340px] grid-cols-3 gap-2">
        {key("sleft", "Step left (Q)", <><ArrowLeftRight className="h-4 w-4" /><span className="ml-1 text-theme-xs">Q</span></>)}
        {key("fwd", "Walk forward (W / ↑)", <ArrowUp className="h-5 w-5" />)}
        {key("sright", "Step right (E)", <><span className="mr-1 text-theme-xs">E</span><ArrowLeftRight className="h-4 w-4" /></>)}
        {key("left", "Turn left (A / ←)", <RotateCcw className="h-5 w-5" />)}
        <button type="button" onClick={stopNow} disabled={!online} title="Stop (Space)"
          className={cx("flex h-16 items-center justify-center rounded-xl bg-error-500 font-semibold text-white", !online && "opacity-40")}>
          <Square className="h-4 w-4" />
        </button>
        {key("right", "Turn right (D / →)", <RotateCw className="h-5 w-5" />)}
        <span />
        {key("back", "Walk back (S / ↓)", <ArrowDown className="h-5 w-5" />)}
        <span />
      </div>

      <div className="mt-4 grid grid-cols-3 gap-3 text-center">
        {[["Forward", cmd[0]], ["Sideways", cmd[1]], ["Turn", cmd[2]]].map(([k, v]) => (
          <div key={k as string} className="rounded-xl bg-gray-50 p-2.5 dark:bg-white/[0.03]">
            <p className="text-theme-xs text-gray-500 dark:text-gray-400">{k}</p>
            <p className="mt-0.5 text-sm font-semibold text-gray-800 dark:text-white/90">{Math.round(Number(v) * 100)}%</p>
          </div>
        ))}
      </div>

      <p className="mt-3 text-theme-xs text-gray-500 dark:text-gray-400">
        {drive
          ? "Hold W/S (↑/↓) to walk, A/D (←/→) to turn, Q/E to step sideways; let go or press Space to stop."
          : `Robot: ${m?.robot_mode != null ? ROBOT_MODE[m.robot_mode] ?? `mode ${m.robot_mode}` : "unknown"} · bridge mode: ${m?.mode ?? "-"}${m?.selectable ? " (switchable)" : ""}.` +
            " Teleop: stand up, then Enable. Jumps, backflips and recovery stay in the D1 panel."}
      </p>
    </Card>
  );
}
