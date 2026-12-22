import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { EMBEDDED, fromConsole } from "./util";
import { getJSON, post, type State } from "./api";

export type ToastKind = "success" | "error" | "warning" | "info";
/** A plain line, or a title with WHY it happened and WHAT TO TRY. */
export type ToastInput = string | { title: string; reason?: string; hint?: string; detail?: string };
export type Toast = {
  id: number; kind: ToastKind; title: string; reason?: string; hint?: string; detail?: string;
  duration: number; count: number; pinned: boolean; leaving: boolean; key: string; born: number;
};
export type ConfirmOpts = { title: string; lines?: string[]; ok?: string; danger?: boolean };
export type AskOpts = { title: string; lines?: string[]; label: string; value?: string; ok?: string };
type ConfirmReq = ConfirmOpts & { resolve: (v: boolean) => void };
type AskReq = AskOpts & { resolve: (v: string | null) => void };

/** How long a notification stays before it slides out by itself (hover pauses, click keeps it). */
const DURATION: Record<ToastKind, number> = { success: 5000, info: 6000, warning: 10000, error: 14000 };
const MAX_TOASTS = 4;

type Ctx = {
  state: State | null;
  offline: boolean;
  refresh: () => void;
  dark: boolean;
  toggleDark: () => void;
  toasts: Toast[];
  notify: (kind: ToastKind, input: ToastInput) => void;
  dismiss: (id: number) => void;
  pin: (id: number) => void;
  confirm: (o: ConfirmOpts) => Promise<boolean>;
  confirmReq: ConfirmReq | null;
  closeConfirm: (v: boolean) => void;
  ask: (o: AskOpts) => Promise<string | null>;
  askReq: AskReq | null;
  closeAsk: (v: string | null) => void;
  /** POST to the server; shows `ok` (or the server's reason it refused) as a notification. */
  act: <T = Record<string, unknown>>(path: string, body: object, ok: ToastInput | ((r: T) => ToastInput), failTitle: string) => Promise<T | null>;
};

const AppContext = createContext<Ctx | null>(null);

export function useApp() {
  const c = useContext(AppContext);
  if (!c) throw new Error("useApp outside AppProvider");
  return c;
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State | null>(null);
  const [offline, setOffline] = useState(false);
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [confirmReq, setConfirmReq] = useState<ConfirmReq | null>(null);
  const [askReq, setAskReq] = useState<AskReq | null>(null);
  const seq = useRef(0);

  const refresh = useCallback(() => {
    getJSON<State>("/api/state")
      .then((s) => {
        setState(s);
        setOffline(false);
      })
      .catch(() => setOffline(true));
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 1000);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    if (!EMBEDDED) return;
    const on = (e: MessageEvent) => {
      if (!fromConsole(e.origin) || e.data?.type !== "x2-theme") return;
      document.documentElement.classList.toggle("dark", !!e.data.dark);
      setDark(!!e.data.dark);
    };
    window.addEventListener("message", on);
    return () => window.removeEventListener("message", on);
  }, []);

  const toggleDark = useCallback(() => {
    const next = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", next);
    try {
      localStorage.setItem("x2-theme", next ? "dark" : "light");
    } catch {
      /* storage blocked: the theme just isn't remembered */
    }
    setDark(next);
  }, []);

  const dismiss = useCallback((id: number) => {
    setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, leaving: true } : t)));
    setTimeout(() => setToasts((ts) => ts.filter((t) => t.id !== id)), 220);
  }, []);

  const pin = useCallback((id: number) => setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, pinned: true } : t))), []);

  const notify = useCallback((kind: ToastKind, input: ToastInput) => {
    const v = typeof input === "string" ? { title: input } : input;
    const key = `${kind}|${v.title}|${v.reason ?? ""}`;
    setToasts((ts) => {
      const same = ts.find((t) => t.key === key && !t.leaving);
      if (same) return ts.map((t) => (t === same ? { ...t, count: t.count + 1, born: Date.now(), pinned: false } : t));
      const live = ts.filter((t) => !t.leaving);
      const drop = live.length >= MAX_TOASTS ? new Set(live.slice(0, live.length - MAX_TOASTS + 1).map((t) => t.id)) : new Set<number>();
      const next: Toast = { id: ++seq.current, kind, ...v, duration: DURATION[kind], count: 1, pinned: false, leaving: false, key, born: Date.now() };
      return [...ts.map((t) => (drop.has(t.id) ? { ...t, leaving: true } : t)), next];
    });
    setTimeout(() => setToasts((ts) => ts.filter((t) => !t.leaving)), 240);
  }, []);

  const confirm = useCallback((o: ConfirmOpts) => new Promise<boolean>((resolve) => setConfirmReq({ ...o, resolve })), []);
  const closeConfirm = useCallback(
    (v: boolean) => {
      confirmReq?.resolve(v);
      setConfirmReq(null);
    },
    [confirmReq],
  );
  const ask = useCallback((o: AskOpts) => new Promise<string | null>((resolve) => setAskReq({ ...o, resolve })), []);
  const closeAsk = useCallback(
    (v: string | null) => {
      askReq?.resolve(v);
      setAskReq(null);
    },
    [askReq],
  );

  const act = useCallback(
    async <T,>(path: string, body: object, ok: ToastInput | ((r: T) => ToastInput), failTitle: string) => {
      try {
        const r = await post<T>(path, body);
        notify("success", typeof ok === "function" ? ok(r) : ok);
        refresh();
        return r;
      } catch (e) {
        const msg = (e as Error).message;
        notify("error", /failed to fetch|networkerror|load failed/i.test(msg)
          ? { title: failTitle, reason: "The browser can't reach X2 On-Prem on this PC (its window was closed, or it stopped).", hint: "Start it again with Start-OnPrem.bat." }
          : { title: failTitle, reason: msg });
        refresh();
        return null;
      }
    },
    [notify, refresh],
  ) as Ctx["act"];

  return (
    <AppContext.Provider
      value={{ state, offline, refresh, dark, toggleDark, toasts, notify, dismiss, pin, confirm, confirmReq, closeConfirm, ask, askReq, closeAsk, act }}
    >
      {children}
    </AppContext.Provider>
  );
}
