import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import ru from "./ru.json";
import kk from "./kk.json";
import type { Locale } from "../api/types";

const KEY = "uv.locale";

export function storedLocale(): Locale {
  try {
    const v = localStorage.getItem(KEY);
    if (v === "ru" || v === "kk") return v;
  } catch {
    /* private mode */
  }
  return navigator.language?.startsWith("kk") ? "kk" : "ru";
}

export function setLocale(l: Locale) {
  try {
    localStorage.setItem(KEY, l);
  } catch {
    /* ignore */
  }
  document.documentElement.lang = l;
  void i18n.changeLanguage(l);
}

void i18n.use(initReactI18next).init({
  resources: { ru: { translation: ru }, kk: { translation: kk } },
  lng: storedLocale(),
  fallbackLng: "ru",
  interpolation: { escapeValue: false },
  returnNull: false,
});
document.documentElement.lang = i18n.language;

export default i18n;
