import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { api, downloadUrl } from "../../api/client";
import type { Delivery, EvidenceItem, ViolationDetail } from "../../api/types";
import { Icon } from "../../components/Icon";
import { EvidenceViewer } from "../../components/Frame";
import { DeliveryBadge, ErrorBox, Loading, PageHead, PlateBadge, ReviewBadge, StatusBadge, TestBanner, useErrorText } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { fmtDateTime, fmtDuration } from "../../lib/format";

function deltaMs(a: string, b: string) {
  return new Date(b).getTime() - new Date(a).getTime();
}

export function DeliveriesTable({ items }: { items: Delivery[] }) {
  const { t } = useTranslation();
  const { can } = useAuth();
  const qc = useQueryClient();
  const retry = useMutation({
    mutationFn: (id: number) => api(`/deliveries/${id}/retry`, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries(),
  });
  if (!items.length) return <div className="muted small card-body">{t("delivery.none")}</div>;
  return (
    <table className="table">
      <tbody>
        {items.map((d) => (
          <tr key={d.id}>
            <td>
              <div>{d.address}</div>
              <div className="small faint">
                {d.channel} · {t("delivery.attempts")}: {d.attempts}
              </div>
            </td>
            <td>
              <DeliveryBadge status={d.status} />
              {d.last_error && <div className="small muted">{t(`delivery.errors.${d.last_error}`, { defaultValue: d.last_error })}</div>}
              {d.sent_at && <div className="small faint mono">{fmtDateTime(d.sent_at)}</div>}
            </td>
            <td className="num">
              {d.status !== "sent" && can("admin", "operator") && (
                <button className="btn btn-sm" onClick={() => retry.mutate(d.id)} disabled={retry.isPending}>
                  <Icon name="refresh" />
                  {t("delivery.retry")}
                </button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Шкала нарушения по фактическим отметкам: неподвижность до порога N → окно на устранение → исход. */
function PhaseBar({ v }: { v: ViolationDetail }) {
  const { t } = useTranslation();
  const end = v.fixed_at ?? v.resolved_at;
  if (!v.still_since || !end) return null;
  const still = Math.max(0, deltaMs(v.still_since, v.detected_at));
  const win = Math.max(0, deltaMs(v.detected_at, end));
  const total = still + win || 1;
  return (
    <div style={{ marginBottom: 18 }}>
      <div className="phase" role="img" aria-label={`${t("card.phase_still")}: ${fmtDuration(still, t)}; ${t("card.phase_window")}: ${fmtDuration(win, t)}`}>
        <span className="p-still" style={{ width: `${(still / total) * 100}%` }} />
        <span className={`p-window ${v.status === "resolved" ? "ok" : ""}`} style={{ width: `${(win / total) * 100}%` }} />
      </div>
      <div className="phase-legend">
        <span>{t("card.phase_still")} · {fmtDuration(still, t)}</span>
        <span>
          {t(v.status === "resolved" ? "card.phase_resolved" : "card.phase_window")} · {fmtDuration(win, t)}
        </span>
      </div>
    </div>
  );
}

function ReviewForm({ v }: { v: ViolationDetail }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const [plate, setPlate] = useState("");
  const [comment, setComment] = useState("");
  const m = useMutation({
    mutationFn: (decision: "confirmed" | "rejected") =>
      api(`/yellow/violations/${v.id}/review`, { method: "POST", body: { decision, manual_plate: plate || null, comment: comment || null } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["yellow"] }),
  });
  if (v.review_status)
    return (
      <div className="stack" style={{ gap: 6 }}>
        <span className={`badge ${v.review_status === "confirmed" ? "b-ok" : "b-fixed"}`}>{t("card.review_done", { d: t(`card.decision.${v.review_status}`) })}</span>
        {v.review_comment && <div className="small">{v.review_comment}</div>}
        <div className="small faint mono">{fmtDateTime(v.reviewed_at)}</div>
      </div>
    );
  return (
    <div className="stack" style={{ gap: 10 }}>
      <label className="field">
        <span>{t("card.manual_plate")}</span>
        <input className="input" value={plate} onChange={(e) => setPlate(e.target.value)} placeholder={v.plate.text ?? t("plate.search_placeholder")} />
      </label>
      <label className="field">
        <span>{t("card.comment")}</span>
        <textarea className="input" rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      {m.error && <div className="banner banner-error">{errText(m.error)}</div>}
      <div className="row">
        <button className="btn btn-primary" onClick={() => m.mutate("confirmed")} disabled={m.isPending}>
          <Icon name="check" />
          {t("card.confirm")}
        </button>
        <button className="btn btn-danger" onClick={() => m.mutate("rejected")} disabled={m.isPending}>
          <Icon name="x" />
          {t("card.reject")}
        </button>
      </div>
    </div>
  );
}

export function ViolationCardPage() {
  const { id } = useParams();
  const { t } = useTranslation();
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["yellow", "violation", id], queryFn: () => api<ViolationDetail>(`/yellow/violations/${id}`) });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const v = q.data;

  const labelFor = (e: EvidenceItem) =>
    ({
      "yellow.detected": t("card.frame_detected"),
      "yellow.fixed": t("card.frame_fixed"),
      "yellow.resolved": t("card.frame_resolved"),
      "visit.entered": t("card.frame_entered"),
      "visit.left": t("card.frame_resolved"),
    })[e.event_type ?? ""] ?? t("card.frame");
  // Y4: сначала кадры обнаружения и фиксации
  const order = ["yellow.detected", "yellow.fixed", "yellow.resolved", "visit.entered", "visit.left"];
  const evidence = [...v.evidence].sort((a, b) => order.indexOf(a.event_type ?? "") - order.indexOf(b.event_type ?? ""));
  const place = [v.camera.name, v.camera.address, v.zone.name].filter(Boolean).join(" · ");
  const first = v.timeline[0]?.at;

  return (
    <>
      <div className="no-print" style={{ marginBottom: 10 }}>
        <Link to={can("inspector") ? "/yellow/queue" : "/yellow/violations"} className="small">
          <Icon name="arrowLeft" size={14} /> {t("card.back")}
        </Link>
      </div>
      <PageHead
        title={
          <span className="row" style={{ gap: 12 }}>
            {t("card.title", { id: v.id })} <StatusBadge status={v.status} />
          </span>
        }
        eyebrow="Yellow Line Guard"
        sub={t("card.fine_note")}
        actions={
          <>
            <a className="btn" href={downloadUrl(`/yellow/violations/${v.id}/export`, { format: "xlsx" })}>
              <Icon name="download" />
              {t("common.export_xlsx")}
            </a>
            <button className="btn" onClick={() => window.print()}>
              PDF / {t("common.open")}
            </button>
          </>
        }
      />
      <TestBanner show={v.synthetic} />
      {v.status === "fixed" &&
        (v.evidence_complete ? (
          <div className="banner banner-ok">
            <Icon name="check" />
            {t("card.complete")}
          </div>
        ) : (
          <div className="banner banner-warn">
            <Icon name="bang" />
            {t("card.incomplete")}
          </div>
        ))}
      {v.visit?.needs_review && (
        <div className="banner banner-info">
          <Icon name="bang" />
          {t("status.review")}: {t(`review_reason.${v.visit.review_reason ?? "unknown"}`, { defaultValue: v.visit.review_reason ?? "" })}
        </div>
      )}
      <div className="grid grid-main-side">
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <h2>{t("card.photos")}</h2>
              <span className="sub">{t("card.photos_hint")}</span>
            </div>
            <div className="card-body">
              <EvidenceViewer items={evidence} module="yellow" labelFor={labelFor} />
            </div>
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
                  <PlateBadge plate={v.plate} />
                </dd>
                <dt>{t("plate.confidence")}</dt>
                <dd className="mono">{v.plate.confidence != null ? v.plate.confidence.toFixed(2) : "—"}</dd>
                {v.plate.raw && (
                  <>
                    <dt>{t("plate.raw")}</dt>
                    <dd className="mono">{v.plate.raw}</dd>
                  </>
                )}
                <dt>{t("yellow.detected_at")}</dt>
                <dd className="mono">{fmtDateTime(v.detected_at)}</dd>
                <dt>{v.status === "resolved" ? t("yellow.resolved_at") : t("yellow.fixed_at")}</dt>
                <dd className="mono">{fmtDateTime(v.fixed_at ?? v.resolved_at)}</dd>
                <dt>{t("yellow.place")}</dt>
                <dd>{place}</dd>
                <dt>{t("yellow.zone")}</dt>
                <dd>
                  {v.zone.name} <span className="faint small">({t("card.zone_version", { v: v.zone.version })})</span>
                </dd>
                <dt>{t("yellow.evidence")}</dt>
                <dd>{v.evidence_complete ? t("yellow.evidence_ok") : <ReviewBadge />}</dd>
              </dl>
            </div>
          </div>
          <div className="card">
            <div className="card-head">
              <h2>{t("card.timeline")}</h2>
            </div>
            <div className="card-body">
              <PhaseBar v={v} />
              <ol className="timeline">
                {v.timeline.map((s) => (
                  <li key={s.kind + s.at}>
                    <span className={`node ${s.kind}`} />
                    <div style={{ fontWeight: 600 }}>{t(`card.steps.${s.kind}`, { n: s.kind === "detected" ? v.threshold_s ?? "—" : s.kind === "fixed" ? v.fix_window_s ?? "—" : "" })}</div>
                    <div className="mono small">{fmtDateTime(s.at)}</div>
                    {first && s.at !== first && <div className="delta">+{fmtDuration(deltaMs(first, s.at), t)}</div>}
                  </li>
                ))}
              </ol>
            </div>
          </div>
          {v.status === "fixed" && can("inspector", "admin") && (
            <div className="card no-print">
              <div className="card-head">
                <h2>{t("card.review_title")}</h2>
              </div>
              <div className="card-body">
                <ReviewForm v={v} />
              </div>
            </div>
          )}
          {v.status === "fixed" && (
            <div className="card">
              <div className="card-head">
                <h2>{t("card.deliveries")}</h2>
              </div>
              <DeliveriesTable items={v.deliveries} />
            </div>
          )}
        </div>
      </div>
    </>
  );
}
