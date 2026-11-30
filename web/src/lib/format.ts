// Отображение: Asia/Almaty, ДД.ММ.ГГГГ ЧЧ:ММ:СС; длительности «1 ч 16 мин»; суммы «200 ₸».
import type { TFunction } from "i18next";

export const TZ = "Asia/Almaty";

const dtf = new Intl.DateTimeFormat("ru-RU", {
  timeZone: TZ,
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const tf = new Intl.DateTimeFormat("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parts = Object.fromEntries(dtf.formatToParts(new Date(iso)).map((p) => [p.type, p.value]));
  return `${parts.day}.${parts.month}.${parts.year} ${parts.hour}:${parts.minute}:${parts.second}`;
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return tf.format(new Date(iso));
}

export function fmtDuration(ms: number | null | undefined, t: TFunction): string {
  if (ms === null || ms === undefined) return "—";
  const total = Math.floor(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  // Секунды не скрываются: иначе «1 ч 15 мин → 200 ₸» выглядит как ошибка тарифа (на деле 1 ч 15 мин 30 с).
  const out: string[] = [];
  if (h) out.push(`${h} ${t("time.h")}`, `${m} ${t("time.min")}`);
  else if (m) out.push(`${m} ${t("time.min")}`);
  if (s || (!h && !m)) out.push(`${s} ${t("time.s")}`);
  return out.join(" ");
}

export function fmtKzt(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return `${new Intl.NumberFormat("ru-RU").format(n)} ₸`;
}

export function fmtNum(n: number | null | undefined, digits = 0): string {
  if (n === null || n === undefined) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(n);
}

export function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `${fmtNum(v * 100, 1)}%`;
}

/** Сегодняшняя дата в Asia/Almaty, YYYY-MM-DD. */
export function todayLocal(offsetDays = 0): string {
  const d = new Date(Date.now() + offsetDays * 86_400_000);
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(d)
      .map((x) => [x.type, x.value]),
  );
  return `${p.year}-${p.month}-${p.day}`;
}

export function monthStartLocal(): string {
  return `${todayLocal().slice(0, 8)}01`;
}

/** Нормализация ввода номера для поиска (как на сервере). */
export function normalizePlate(s: string): string {
  const map: Record<string, string> = { А: "A", В: "B", Е: "E", К: "K", М: "M", Н: "H", О: "O", Р: "P", С: "C", Т: "T", Х: "X", У: "Y", І: "I", Ү: "Y" };
  return s
    .toUpperCase()
    .replace(/[\s\-_.·]+/g, "")
    .split("")
    .map((c) => map[c] ?? c)
    .join("");
}
