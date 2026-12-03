import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { Camera, Locale, Module, Role } from "../api/types";
import { useAuth } from "../lib/auth";
import { TZ } from "../lib/format";
import { applyTheme, moduleOn, PRODUCT, storedTheme, uiMode, type Theme } from "../lib/mode";
import { ErrorBoundary } from "./ErrorBoundary";
import { BrandMark, Icon } from "./Icon";

interface Item {
  to: string;
  key: string;
  icon: string;
  roles: Role[];
  end?: boolean;
}
interface Group {
  key?: string;
  module?: Module;
  items: Item[];
}

const OPS: Role[] = ["admin", "operator", "presenter"];

const NAV: Group[] = [
  { items: [
    { to: "/", key: "nav.monitor", icon: "monitor", roles: OPS, end: true },
    { to: "/connect", key: "nav.connect", icon: "camera", roles: ["admin"] },
    { to: "/demo", key: "nav.demo", icon: "presenter", roles: ["admin", "presenter"] },
  ] },
  {
    key: "nav.yellow",
    module: "yellow",
    items: [
      { to: "/yellow/violations", key: "nav.yellow_journal", icon: "alert", roles: OPS },
      { to: "/yellow/queue", key: "nav.yellow_queue", icon: "inbox", roles: ["admin", "inspector"] },
      { to: "/yellow/visits", key: "nav.yellow_visits", icon: "car", roles: OPS },
      { to: "/yellow/analytics", key: "nav.yellow_analytics", icon: "chart", roles: OPS },
    ],
  },
  {
    key: "nav.parking",
    module: "parking",
    items: [
      { to: "/parking/sessions", key: "nav.parking_journal", icon: "parking", roles: OPS },
      { to: "/parking/analytics", key: "nav.parking_analytics", icon: "chart", roles: OPS },
      { to: "/cabinet", key: "nav.cabinet", icon: "wallet", roles: ["recipient"] },
    ],
  },
  {
    key: "nav.admin",
    items: [
      { to: "/recognitions", key: "nav.recognitions", icon: "scan", roles: OPS },
      { to: "/deliveries", key: "nav.deliveries", icon: "send", roles: OPS },
      { to: "/admin/cameras", key: "nav.cameras", icon: "camera", roles: ["admin"] },
      { to: "/admin/settings", key: "nav.settings", icon: "sliders", roles: ["admin"] },
      { to: "/admin/recipients", key: "nav.recipients", icon: "mail", roles: ["admin"] },
      { to: "/admin/users", key: "nav.users", icon: "users", roles: ["admin"] },
    ],
  },
];

export function LangSwitch() {
  const { i18n } = useTranslation();
  const { changeLocale } = useAuth();
  return (
    <div className="lang-switch" role="group" aria-label="Язык / Тіл">
      {(["kk", "ru"] as Locale[]).map((l) => (
        <button key={l} type="button" aria-pressed={i18n.language === l} onClick={() => changeLocale(l)}>
          {l === "kk" ? "ҚАЗ" : "РУС"}
        </button>
      ))}
    </div>
  );
}

export function ThemeSwitch() {
  const { t } = useTranslation();
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme as Theme) || storedTheme());
  useEffect(() => applyTheme(theme), [theme]);
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button type="button" className="icon-btn" onClick={() => setTheme(next)} title={t(`theme.${next}`)} aria-label={t(`theme.${next}`)}>
      <Icon name={theme === "dark" ? "sun" : "moon"} />
    </button>
  );
}

const clockFmt = new Intl.DateTimeFormat("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false });

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 15_000);
    return () => window.clearInterval(id);
  }, []);
  return (
    <span className="clock hide-sm" title={TZ}>
      {clockFmt.format(now)}
    </span>
  );
}

/** Камеры в сети — по фактическому статусу от воркеров (health), без догадок. */
function SystemPill() {
  const { t } = useTranslation();
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras"), refetchInterval: 15_000 });
  if (!cams.data) return null;
  const items = cams.data.items.filter((c) => c.is_active && moduleOn(c.module));
  const online = items.filter((c) => c.status === "online").length;
  const cls = !items.length ? "idle" : online === items.length ? "" : online ? "off" : "bad";
  return (
    <span className="sys-pill hide-sm" title={t("system.cameras_hint")}>
      <span className={`live-dot ${cls}`} />
      {t("system.cameras_online", { n: online, total: items.length })}
    </span>
  );
}

export function sectionModule(path: string): Module | null {
  if (path.startsWith("/parking") || path.startsWith("/cabinet")) return "parking";
  if (path.startsWith("/yellow")) return "yellow";
  return null;
}

export function Layout({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  const { user, logout, can } = useAuth();
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  const mode = uiMode();
  if (!user) return null;
  const groups = NAV.filter((g) => !g.module || moduleOn(g.module))
    .map((g) => ({ ...g, items: g.items.filter((i) => i.roles.includes(user.role)) }))
    .filter((g) => g.items.length);
  const section = sectionModule(loc.pathname) ?? (mode === "both" ? null : mode);
  const product = mode === "both" ? t("app.name") : PRODUCT[mode];

  return (
    <div className={`shell ${open ? "nav-open" : ""}`} data-module={section ?? undefined}>
      <aside className="sidebar" aria-label={t("nav.aria")} data-module={mode === "both" ? undefined : mode}>
        <div className="brand">
          <BrandMark module={mode} />
          <div style={{ minWidth: 0 }}>
            <div className="brand-name">{product}</div>
            <div className="brand-sub">{mode === "both" ? t("app.region") : `${t("app.name")} · ${t("app.region")}`}</div>
          </div>
        </div>
        {mode !== "both" && (
          <div className="product-chip">
            <span className="bar" />
            <div>
              <strong>{t(`product.${mode}.title`)}</strong>
              {t(`product.${mode}.short`)}
            </div>
          </div>
        )}
        <nav className="nav" onClick={() => setOpen(false)}>
          {groups.map((g, i) => (
            <div key={g.key ?? i} style={{ display: "contents" }}>
              {g.key && !(g.module && mode !== "both") && (
                <div className="nav-group">
                  {g.module && <span className="dot" style={{ background: g.module === "yellow" ? "var(--accent)" : "var(--pk)" }} />}
                  {t(g.key)}
                </div>
              )}
              {g.items.map((it) => (
                <NavLink
                  key={it.to}
                  to={it.to}
                  end={it.end}
                  style={g.module ? ({ "--nav-accent": g.module === "yellow" ? "var(--accent)" : "var(--pk)" } as CSSProperties) : undefined}
                >
                  <Icon name={it.icon} />
                  {t(it.key)}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot">
          <span>{t("app.tagline")}</span>
          <span style={{ opacity: 0.75 }}>{t("app.local_ai")}</span>
        </div>
      </aside>
      <div className="scrim" onClick={() => setOpen(false)} aria-hidden />
      <div className="main">
        <header className="topbar">
          <button className="btn btn-ghost menu-btn" onClick={() => setOpen(!open)} aria-label="menu" aria-expanded={open}>
            <Icon name="menu" />
          </button>
          <span className="crumb hide-sm">
            {section && <span className="mod-dot" />}
            <strong>{section ? PRODUCT[section] : product}</strong>
          </span>
          <div className="spacer" />
          {can("admin", "operator", "presenter") && <SystemPill />}
          <Clock />
          <LangSwitch />
          <ThemeSwitch />
          <div className="user-chip">
            <div className="avatar" aria-hidden>
              {(user.display_name || user.username).slice(0, 2).toUpperCase()}
            </div>
            <div className="hide-sm" style={{ minWidth: 0 }}>
              <div className="ellipsis" style={{ fontWeight: 600, fontSize: 13, maxWidth: 160 }}>
                {user.display_name || user.username}
              </div>
              <div className="faint" style={{ fontSize: 11.5 }}>
                {t(`roles.${user.role}`)}
              </div>
            </div>
          </div>
          <button className="btn btn-ghost" onClick={() => void logout()} title={t("nav.logout")} aria-label={t("nav.logout")}>
            <Icon name="logout" />
            <span className="hide-sm">{t("nav.logout")}</span>
          </button>
        </header>
        <main className="content">
          <ErrorBoundary resetKey={loc.pathname}>{children ?? <Outlet />}</ErrorBoundary>
        </main>
      </div>
    </div>
  );
}
