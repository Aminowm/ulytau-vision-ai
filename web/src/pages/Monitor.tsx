import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Camera, Module, Occupancy, Page, ParkingAnalytics, ParkingSession, Violation, YellowAnalytics } from "../api/types";
import { FeedList } from "../components/Feed";
import { Icon } from "../components/Icon";
import { Empty, ErrorBox, Kpi, Loading, PageHead, PlateBadge, StatusBadge, TestBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDateTime, fmtDuration, fmtKzt, fmtPct, todayLocal } from "../lib/format";
import { enabledModules, PRODUCT, uiMode } from "../lib/mode";

import { CameraPreview } from "../components/CameraPreview";

/** «Прямо сейчас»: ТС в зонах Y и открытые стоянки P — один запрос (/monitor/now). */
function useMonitorNow() {
  return useQuery({
    queryKey: ["kpi", "monitor-now"],
    queryFn: () => api<{ yellow: { in_zone: number }; parking: { open_total: number; review_open?: number; open: (ParkingSession & { estimate_kzt?: number | null })[] } }>("/monitor/now"),
    refetchInterval: 15_000,
  });
}

function CameraWall({ module }: { module?: Module }) {
  const { t } = useTranslation();
  const { can } = useAuth();
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras"), refetchInterval: 15_000 });
  // Мониторинг — только камеры прямого эфира; записи (резервная демонстрация) — в разделе «Свои записи»
  const items = (cams.data?.items ?? []).filter((c) => c.is_active && !c.demo && (!module || c.module === module));
  const silent = items.filter((c) => c.status !== "online");
  const noZone = items.filter((c) => (c.zones_count ?? 0) === 0);
  return (
    <div className="card">
      <div className="card-head">
        <h2>{t("monitor.cameras")}</h2>
        <span className="sub">{t("monitor.cameras_hint")}</span>
        <div className="spacer" />
        {can("admin") && (
          <Link to="/admin/cameras" className="small">
            <Icon name="camera" size={14} /> {t("nav.cameras")}
          </Link>
        )}
      </div>
      <div className="card-body stack">
        {cams.data && items.length > 0 && (() => {
          const on = items.filter((c) => c.status === "online").length;
          return <div className={`banner ${on ? "banner-ok" : "banner-info"}`} data-testid="live-summary" role="status">
            {on ? t("monitor.live_on", { n: on, total: items.length }) : t("monitor.live_none")}
          </div>;
        })()}
        {noZone.length > 0 && (
          <div className="banner banner-error row wrap" data-testid="zone-missing" style={{ justifyContent: "space-between" }}>
            <span><strong>{noZone.map((c) => c.name).join(", ")}:</strong> {t("zone_gate.text")}</span>
            {can("admin") && <Link className="btn btn-sm" to={`/admin/cameras/${encodeURIComponent(noZone[0].id)}/zones`}>{t("zone_gate.action")}</Link>}
          </div>
        )}
        {silent.length > 0 && (
          <div className="banner banner-info row wrap" data-testid="no-signal" style={{ justifyContent: "space-between" }}>
            <span>{t("monitor.no_signal", { names: silent.map((c) => c.name).join(", ") })}</span>
            {can("admin") && <Link className="btn btn-sm btn-primary" to={`/connect?camera=${encodeURIComponent(silent[0].id)}`}>{t("monitor.connect_camera")}</Link>}
          </div>
        )}
        {cams.isLoading && <Loading />}
        {cams.error && <ErrorBox error={cams.error} />}
        {cams.data && !items.length && (
          <Empty
            icon="camera"
            title={t("monitor.no_cameras")}
            hint={t("monitor.no_cameras_hint")}
            action={can("admin") ? <Link className="btn btn-primary" to="/connect" data-testid="connect-cta">{t("monitor.connect_camera")}</Link> : undefined}
          />
        )}
        {items.length > 0 && (
          <div className="cam-grid">
            {items.map((c) => (
              <CameraPreview key={c.id} cam={c} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function YellowSection({ today }: { today: string }) {
  const { t } = useTranslation();
  const ya = useQuery({
    queryKey: ["kpi", "yellow", today],
    queryFn: () => api<YellowAnalytics>("/yellow/analytics", { params: { from: today, to: today } }),
    refetchInterval: 30_000,
  });
  const now = useMonitorNow();
  const latest = useQuery({
    queryKey: ["yellow", "violations", "latest"],
    queryFn: () => api<Page<Violation>>("/yellow/violations", { params: { limit: 6 } }),
    refetchInterval: 30_000,
  });
  const tot = ya.data?.totals;
  const share = ya.data?.resolved_share;
  const none = t("monitor.none_today");
  return (
    <>
      <div className="kpis">
        <Kpi accent="y" icon="car" label={t("monitor.y_in_zone")} value={now.data?.yellow.in_zone ?? "—"} sub={t("monitor.y_in_zone_hint")} />
        <Kpi accent="y" icon="clock" label={t("monitor.y_detected")} value={tot?.total ?? "—"} sub={tot && !tot.total ? none : undefined} />
        <Kpi accent="y" icon="flag" label={t("monitor.y_fixed")} value={tot?.fixed ?? "—"} />
        <Kpi accent="y" icon="check" label={t("monitor.y_resolved")} value={tot?.resolved ?? "—"} />
        <Kpi
          accent="y"
          icon="chart"
          label={t("monitor.y_resolved_share")}
          value={share ? (share.value === null ? "—" : fmtPct(share.value)) : "—"}
          dim={!share || share.value === null}
          sub={share ? (share.denominator ? `${share.numerator} / ${share.denominator}` : t("analytics.no_data")) : undefined}
        />
      </div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <h2>{t("monitor.y_latest")}</h2>
          <div className="spacer" />
          <Link to="/yellow/violations" className="small">
            {t("monitor.open_journal")} →
          </Link>
        </div>
        {latest.isLoading && <Loading />}
        {latest.error && (
          <div className="card-body">
            <ErrorBox error={latest.error} />
          </div>
        )}
        {latest.data && !latest.data.items.length && <Empty icon="alert" title={t("monitor.y_no_violations")} hint={t("monitor.y_no_violations_hint")} />}
        {latest.data && latest.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="table cards">
              <tbody>
                {latest.data.items.map((v) => (
                  <tr key={v.id}>
                    <td data-label={t("common.id")}>
                      <Link className="idcell" to={`/yellow/violations/${v.id}`}>
                        №{v.id} <TestBadge show={v.synthetic} />
                      </Link>
                    </td>
                    <td data-label={t("plate.label")}>
                      <PlateBadge plate={v.plate} />
                    </td>
                    <td data-label={t("parking.status")}>
                      <StatusBadge status={v.status} />
                    </td>
                    <td className="place wide" data-label={t("yellow.place")}>
                      <span className="ellipsis" title={`${v.camera.name} · ${v.zone.name}`}>
                        {v.camera.name} · {v.zone.name}
                      </span>
                    </td>
                    <td className="mono small num" data-label={t("yellow.detected_at")}>
                      {fmtDateTime(v.detected_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

function ParkingSection({ today }: { today: string }) {
  const { t } = useTranslation();
  const pa = useQuery({
    queryKey: ["kpi", "parking", today],
    queryFn: () => api<ParkingAnalytics>("/parking/analytics", { params: { from: today, to: today } }),
    refetchInterval: 30_000,
  });
  const occ = useQuery({ queryKey: ["kpi", "occupancy"], queryFn: () => api<Occupancy>("/parking/occupancy"), refetchInterval: 15_000 });
  const live = useMonitorNow();
  const open = { isLoading: live.isLoading, data: live.data ? { items: live.data.parking.open, total: live.data.parking.open_total } : undefined };
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);
  const o = occ.data;
  const cap = o?.capacity ?? null;
  const tot = pa.data?.totals;
  return (
    <>
      <div className="kpis">
        <Kpi accent="p" icon="car" label={t("parking.occupied")} value={o?.occupied ?? "—"} sub={cap ? t("monitor.of_capacity", { n: cap }) : t("monitor.no_capacity")} />
        <Kpi accent="p" icon="parking" label={t("parking.free_est")} value={o?.free_estimate ?? "—"} dim={o?.free_estimate == null} sub={t("parking.estimate_note")} />
        <Kpi accent="p" icon="check" label={t("monitor.p_sessions")} value={tot?.sessions ?? "—"} sub={tot && !tot.sessions ? t("monitor.none_today") : undefined} />
        <Kpi accent="p" icon="wallet" label={t("monitor.p_amount")} value={tot ? fmtKzt(tot.amount_kzt) : "—"} />
        <Kpi accent="p" icon="clock" label={t("parking.avg_duration")} value={tot ? fmtDuration(tot.avg_duration_ms, t) : "—"} dim={!tot?.avg_duration_ms} />
      </div>
      <div className="grid grid-2" style={{ marginBottom: 16 }}>
        <div className="card">
          <div className="card-head">
            <h2>{t("monitor.p_occupancy")}</h2>
          </div>
          <div className="card-body">
            {o ? (
              <div className="gauge">
                {cap ? (
                  <div className="gauge-bar" role="img" aria-label={`${o.occupied} / ${cap}`}>
                    <span className="occ" style={{ width: `${Math.min(100, (o.occupied / cap) * 100)}%` }} />
                    {o.uncertain > 0 && <span className="unc" style={{ width: `${Math.min(100, (o.uncertain / cap) * 100)}%` }} />}
                  </div>
                ) : (
                  <div className="banner banner-info" style={{ margin: 0 }}>
                    <Icon name="info" />
                    {t("monitor.no_capacity_hint")}
                  </div>
                )}
                <div className="gauge-nums">
                  <span>
                    <span className="sw" style={{ background: "var(--pk)" }} />
                    {t("parking.occupied")}: <strong>{o.occupied}</strong>
                  </span>
                  <span>
                    <span className="sw" style={{ background: "var(--st-review)" }} />
                    {t("monitor.p_uncertain")}: <strong>{o.uncertain}</strong>
                  </span>
                  {cap !== null && (
                    <span>
                      {t("parking.capacity")}: <strong>{cap}</strong>
                    </span>
                  )}
                </div>
                <div className="ai-note">{t("monitor.p_uncertain_hint")}</div>
              </div>
            ) : (
              <Loading />
            )}
          </div>
        </div>
        <div className="card">
          <div className="card-head">
            <h2>{t("monitor.p_now")}</h2>
            <div className="spacer" />
            <Link to="/parking/sessions?status=open" className="small">
              {t("monitor.open_journal")} →
            </Link>
          </div>
          {open.isLoading && <Loading />}
          {(live.data?.parking.review_open ?? 0) > 0 && <div className="banner banner-info small" data-testid="review-open" style={{ margin: 12 }}>{t("monitor.p_review_open", { n: live.data!.parking.review_open })}</div>}
          {open.data && !open.data.items.length && <Empty icon="parking" title={t("monitor.p_nobody")} hint={t("monitor.p_nobody_hint")} />}
          {open.data && open.data.items.length > 0 && (
            <ul className="parked">
              {open.data.items.map((s) => (
                <li key={s.id}>
                  <div className="row" style={{ gap: 8, minWidth: 0 }}>
                    <Link to={`/parking/sessions/${encodeURIComponent(s.id)}`}>
                      <PlateBadge plate={s.plate} />
                    </Link>
                    {s.needs_review && <span className="badge b-review">{t("status.review")}</span>}
                    <TestBadge show={s.synthetic} />
                  </div>
                  {/* текущая длительность имеет смысл только для живого потока; у записи время — время ролика */}
                  <span className="mono small num">
                    {s.source_kind === "live" && s.entry_at ? fmtDuration(Math.max(0, now - new Date(s.entry_at).getTime()), t) : <span className="badge b-closed">{t("monitor.p_from_file")}</span>}
                    {s.estimate_kzt != null && <div className="small" data-testid="estimate" title={t("monitor.p_estimate_hint")}>{t("monitor.p_estimate")}: <strong>{fmtKzt(s.estimate_kzt)}</strong></div>}
                  </span>
                  <span className="small faint mono" style={{ gridColumn: "1 / -1" }}>
                    {t("parking.entry")}: {fmtDateTime(s.entry_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </>
  );
}

export function MonitorPage() {
  const { t } = useTranslation();
  const today = todayLocal();
  const mode = uiMode();
  const mods = enabledModules();
  const single = mode === "both" ? undefined : mode;
  return (
    <>
      <PageHead
        eyebrow={single ? PRODUCT[single] : undefined}
        title={t("monitor.title")}
        sub={`${t("monitor.today")}: ${today.split("-").reverse().join(".")} · ${t("monitor.sub")}`}
      />
      <div className="grid grid-main-side" data-module={single} style={{ marginBottom: 16 }}>
        <CameraWall module={single} />
        <FeedList module={single} />
      </div>
      {mods.map((m) => (
        <section key={m} data-module={m} aria-label={PRODUCT[m]}>
          {mode === "both" && (
            <div className="section-title">
              <span className="bar" />
              <h2>{PRODUCT[m]}</h2>
            </div>
          )}
          {m === "yellow" ? <YellowSection today={today} /> : <ParkingSection today={today} />}
        </section>
      ))}
    </>
  );
}
