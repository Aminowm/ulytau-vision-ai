// Режим экземпляра: один кейс (отдельный демонстрационный стенд) или оба. Задаётся сервером
// метатегом <meta name="uv-module"> (UV_UI_MODULE), поэтому одна сборка web/dist обслуживает оба стенда.
import type { Module } from "../api/types";

export type UiMode = "both" | Module;

export function readMode(doc: Document = document): UiMode {
  const v = doc.querySelector('meta[name="uv-module"]')?.getAttribute("content");
  return v === "yellow" || v === "parking" ? v : "both";
}

let cached: UiMode | null = null;
export function uiMode(): UiMode {
  if (cached === null) cached = readMode();
  return cached;
}
/** Только для тестов. */
export function _setMode(m: UiMode | null) {
  cached = m;
}

export function moduleOn(m: Module): boolean {
  const mode = uiMode();
  return mode === "both" || mode === m;
}

export function enabledModules(): Module[] {
  return (["yellow", "parking"] as Module[]).filter(moduleOn);
}

export const PRODUCT: Record<Module, string> = { yellow: "Yellow Line Guard", parking: "Smart Parking" };

// ───── Тема: светлая (по умолчанию для проектора) / тёмная («ситуационный центр») ─────
export type Theme = "light" | "dark";
const THEME_KEY = "uv.theme";

export function storedTheme(): Theme {
  try {
    const v = localStorage.getItem(THEME_KEY);
    if (v === "light" || v === "dark") return v;
  } catch {
    /* private mode */
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
  try {
    localStorage.setItem(THEME_KEY, t);
  } catch {
    /* ignore */
  }
}
