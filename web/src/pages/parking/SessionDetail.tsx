import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api/client";
import type { EvidenceItem, ParkingDetail } from "../../api/types";
import { Icon } from "../../components/Icon";
import { EvidenceViewer } from "../../components/Frame";
import { DemoScaleBanner, ErrorBox, Loading, PageHead, PlateBadge, ReviewBadge, StatusBadge, TestBanner } from "../../components/ui";
import { fmtDateTime, fmtDuration, fmtKzt } from "../../lib/format";
import { DeliveriesTable } from "../yellow/ViolationCard";
import { useCameraNames } from "../../lib/hooks";

export function SessionView({ s, back }: { s: ParkingDetail; back: string }) {
  const { t } = useTranslation();
  const cameraName = useCameraNames();
  const c = s.calculation;
  const frames = s.evidence.filter((e) => e.kind === "frame");
  // P3: кадр въезда (первый) и кадр выезда (последний)
  const keyFrames = frames.length > 1 ? [frames[0], frames[frames.length - 1]] : frames;
  const crops = s.evidence.filter((e) => e.kind === "plate_crop");
  // Подпись — по событию, к которому относится кадр: незавершённая стоянка не получает «кадр выезда»
  const labelFor = (e: EvidenceItem) =>
    e.kind === "plate_crop"
      ? t("card.plate_crop")
      : ({
          "visit.entered": t("parking.entry_frame"),
          "parking.session_closed": t("parking.exit_frame"),
          "visit.left": t("parking.exit_frame"),
          "visit.uncertain": t("parking.lost_frame"),
        } as Record<string, string>)[e.event_type ?? ""] ?? t("card.frame");
  return (
    <>
      <div style={{ marginBottom: 10 }}>
        <Link to={back} className="small">
          <Icon name="arrowLeft" size={14} /> {t("common.back")}
        </Link>
      </div>
      <PageHead
        title={
          <span className="row" style={{ gap: 12 }}>
            {t("parking.session")} <PlateBadge plate={s.plate} /> {s.status === "review" ? <ReviewBadge /> : <StatusBadge status={s.status} />}
          </span>
        }
        eyebrow="Smart Parking"
        sub={`${s.zone.name} · ${cameraName(s.camera_id)}`}
      />
      <DemoScaleBanner scale={s.time_scale} />
      <TestBanner show={s.synthetic} />
      {s.needs_review && (
        <div className="banner banner-info">
          <Icon name="bang" />
          {t("status.review")}: {t(`review_reason.${s.review_reason ?? "unknown"}`, { defaultValue: s.review_reason ?? "" })}
        </div>
      )}
      <div className="grid grid-main-side">
        <div className="card">
          <div className="card-head">
            <h2>{t("parking.frames")}</h2>
            <span className="sub">{t("parking.frames_hint")}</span>
          </div>
          <div className="card-body">
            <EvidenceViewer items={[...keyFrames, ...crops]} module="parking" labelFor={labelFor} />
          </div>
        </div>
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <h2>{t("card.summary")}</h2>
            </div>
            <div className="card-body">
              <dl className="props">
                <dt>{t("plate.label")}</dt>
                <dd>
                  <PlateBadge plate={s.plate} />
                </dd>
                <dt>{t("parking.zone")}</dt>
                <dd>{s.zone.name}</dd>
                <dt>{t("parking.entry")}</dt>
                <dd className="mono">{fmtDateTime(s.entry_at)}</dd>
                <dt>{t("parking.exit")}</dt>
                <dd className="mono">{fmtDateTime(s.exit_at)}</dd>
                <dt>{t("parking.duration")}</dt>
                <dd>{fmtDuration(s.duration_ms, t)}</dd>
                <dt>{t("parking.paid")}</dt>
                <dd>{fmtDuration(s.paid_ms, t)}</dd>
                <dt>{t("parking.amount")}</dt>
                <dd style={{ fontSize: 18, fontWeight: 700 }}>{fmtKzt(s.amount_kzt)}</dd>
              </dl>
              {s.status === "open" && <div className="muted small" style={{ marginTop: 10 }}>{t("parking.open_note")}</div>}
            </div>
          </div>
          {c && (
            <div className="card">
              <div className="card-head">
                <h2>{t("parking.calc")}</h2>
              </div>
              <div className="card-body">
                <p className="small muted" style={{ marginTop: 0 }}>
                  {t("parking.calc_formula")}
                </p>
                {c.duration_ms > 0 && (
                  <div style={{ marginBottom: 14 }}>
                    <div className="phase" role="img" aria-label={`${t("parking.free")}: ${fmtDuration(Math.min(c.free_ms, c.duration_ms), t)}; ${t("parking.paid")}: ${fmtDuration(c.paid_ms, t)}`}>
                      <span className="p-window ok" style={{ width: `${(Math.min(c.free_ms, c.duration_ms) / c.duration_ms) * 100}%` }} />
                      {c.paid_ms > 0 && <span style={{ width: `${(c.paid_ms / c.duration_ms) * 100}%`, background: "var(--pk)" }} />}
                    </div>
                    <div className="phase-legend">
                      <span>{t("parking.free")} · {fmtDuration(Math.min(c.free_ms, c.duration_ms), t)}</span>
                      <span>{t("parking.paid")} · {fmtDuration(c.paid_ms, t)}</span>
                    </div>
                  </div>
                )}
                <div className="calc">
                  {c.time_scale > 1 && (
                    <>
                      <span className="op">{t("parking.real_time")}</span>
                      <span>{fmtDuration(c.real_duration_ms, t)} × {c.time_scale}</span>
                    </>
                  )}
                  <span className="op">{c.time_scale > 1 ? t("parking.calc_time") : t("parking.duration")}</span>
                  <span>{fmtDuration(c.duration_ms, t)}</span>
                  <span className="op">− {t("parking.free")}</span>
                  <span>{fmtDuration(c.free_ms, t)}</span>
                  <span className="op">= {t("parking.paid")}</span>
                  <span>{fmtDuration(c.paid_ms, t)}</span>
                  <span className="op">⌈ ⌉ {t("parking.hours")}</span>
                  <span>{c.billable_hours}</span>
                  <span className="op">× {t("parking.rate")}</span>
                  <span>{fmtKzt(c.rate_kzt)}</span>
                  <span className="total">{t("parking.amount")}</span>
                  <span className="total">{fmtKzt(c.amount_kzt)}</span>
                </div>
                <div className={`banner ${c.matches_stored ? "banner-ok" : "banner-error"}`} style={{ marginTop: 12, marginBottom: 0 }}>
                  <Icon name={c.matches_stored ? "check" : "alert"} />
                  {c.matches_stored ? t("parking.calc_ok") : t("parking.calc_bad")}
                </div>
              </div>
            </div>
          )}
          {s.deliveries && s.status === "closed" && (
            <div className="card">
              <div className="card-head">
                <h2>{t("delivery.title")}</h2>
              </div>
              <DeliveriesTable items={s.deliveries} />
            </div>
          )}
        </div>
      </div>
    </>
  );
}

export function SessionDetailPage() {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["parking", "session", id], queryFn: () => api<ParkingDetail>(`/parking/sessions/${encodeURIComponent(id ?? "")}`) });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  return <SessionView s={q.data} back="/parking/sessions" />;
}
