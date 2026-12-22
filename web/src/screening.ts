// Visitor screening (x2console/screening.py): tiers from what people wear in the D1 camera, and red alerts.
import { useCallback, useEffect, useRef, useState } from "react";
import { getJSON, type ScreeningAlert, type ScreeningTier } from "./api";

export type ScreeningItem = "sunglasses" | "glasses" | "hat" | "helmet" | "face_mask" | "balaclava" | "gun" | "knife";
export type RedSource = "auto" | "d1" | "console" | "both";
export type ScreeningRules = {
  items: Record<ScreeningItem, { tier: ScreeningTier; conceals: boolean }>;
  combo: number; confirm: number; window: number; hold_s: number; scores: Record<string, number>;
};
export type ScreeningPerson = { id: number; box: number[]; tier: ScreeningTier; items: ScreeningItem[]; item_boxes: Record<string, number[]> };
export type ScreeningEvent = { id: string; time: number; tier: ScreeningTier; items: ScreeningItem[]; person: number; source: string; review: string };
export type ScreeningState = {
  on: boolean; status: string; detail: string; source: string; model: string | null; model_found: boolean;
  fps: number; infer_ms: number; size: [number, number] | null; people: ScreeningPerson[];
  loose: { cls: string; score: number; box: number[] }[]; rules: ScreeningRules; items_th: Record<string, string>;
  totals: Record<ScreeningTier, number>; events: ScreeningEvent[]; alerts: ScreeningAlert[]; red_watch: boolean;
  /** the console's own gun/knife model (data/models/screening/weapons.onnx), if present */
  weapons_model: string | null; red_source: RedSource; red_now: "console" | "d1" | "both";
};

export const ITEMS: ScreeningItem[] = ["sunglasses", "glasses", "hat", "helmet", "face_mask", "balaclava", "gun", "knife"];
export const WEAPON_ITEMS: ScreeningItem[] = ["gun", "knife"];
export const ITEM_LABEL: Record<ScreeningItem, string> = {
  sunglasses: "แว่นดำ", glasses: "แว่นสายตา", hat: "หมวก / แก๊ป", helmet: "หมวกกันน็อค", face_mask: "หน้ากาก (PM2.5)", balaclava: "ไอ้โม่ง (ski mask)",
  gun: "ปืน", knife: "มีด",
};
export const RED_SOURCES: { value: RedSource; label: string; hint: string }[] = [
  { value: "auto", label: "อัตโนมัติ", hint: "ใช้โมเดลอาวุธใหม่ของ console ตอนเปิด Screening อยู่ ถ้าปิดอยู่ใช้ event ของ D1" },
  { value: "console", label: "โมเดลใหม่", hint: "เฉพาะโมเดลอาวุธของ console (ต้องเปิด Screening ไว้)" },
  { value: "d1", label: "โมเดล D1", hint: "เฉพาะ event จาก models/best.pt ของ D1 (แบบเดิม)" },
  { value: "both", label: "ทั้งคู่", hint: "ทั้งสองแหล่ง - อาวุธชิ้นเดียวอาจเตือนสองครั้ง" },
];
export const TIERS: ScreeningTier[] = ["green", "yellow", "orange", "red"];
export const TIER_LABEL: Record<ScreeningTier, string> = { green: "เขียว", yellow: "เหลือง", orange: "ส้ม", red: "แดง" };
export const TIER_MEANING: Record<ScreeningTier, string> = {
  green: "ไม่มีของในรายการ", yellow: "สวมของในรายการ - บันทึกไว้", orange: "ปิดหน้าเกือบหมด - ให้เจ้าหน้าที่ดู", red: "อาวุธ - เตือนทันที",
};
/** Pastel tier colours (the user, 2026-12-20) - the same as the boxes the console draws on the picture
 *  (x2console/screening.py TIER_RGB): pastel fill, a darker pastel edge, dark text for a clear read. */
export const TIER_CLS: Record<ScreeningTier, string> = {
  green: "bg-[#dcfce7] text-[#166534] ring-1 ring-inset ring-[#86efac] dark:bg-[#86efac]/15 dark:text-[#bbf7d0] dark:ring-[#86efac]/40",
  yellow: "bg-[#fef9c3] text-[#854d0e] ring-1 ring-inset ring-[#fcd34d] dark:bg-[#fcd34d]/15 dark:text-[#fef08a] dark:ring-[#fcd34d]/40",
  orange: "bg-[#ffedd5] text-[#9a3412] ring-1 ring-inset ring-[#fdba74] dark:bg-[#fdba74]/15 dark:text-[#fed7aa] dark:ring-[#fdba74]/40",
  red: "bg-[#fee2e2] text-[#991b1b] ring-1 ring-inset ring-[#fca5a5] dark:bg-[#fca5a5]/15 dark:text-[#fecaca] dark:ring-[#fca5a5]/40",
};
export const TIER_HEX: Record<ScreeningTier, string> = { green: "#86efac", yellow: "#fcd34d", orange: "#fdba74", red: "#fca5a5" };

/** What someone wears, in Thai - an empty string when nothing on the list (then nothing is written). */
export const itemText = (items: string[]) => items.map((i) => ITEM_LABEL[i as ScreeningItem] ?? i).join(", ");

/** The Screening page's data: polled twice a second while the page is open (one request at a time). */
export function useScreening() {
  const [data, setData] = useState<ScreeningState | null>(null);
  const [failed, setFailed] = useState(false);
  const waiting = useRef(false);
  const load = useCallback(() => {
    if (waiting.current) return;
    waiting.current = true;
    getJSON<ScreeningState>("/api/screening")
      .then((d) => {
        setData(d);
        setFailed(false);
      })
      .catch(() => setFailed(true))
      .finally(() => {
        waiting.current = false;
      });
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(load, 500);
    return () => clearInterval(id);
  }, [load]);
  return { data, failed, reload: load };
}
