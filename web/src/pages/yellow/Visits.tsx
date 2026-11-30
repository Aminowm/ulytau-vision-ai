import { Fragment, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { EvidenceItem, Visit } from "../../api/types";
import { EvidenceViewer } from "../../components/Frame";
import { Empty, ErrorBox, Loading, LoadMore, PageHead, PeriodFields, PlateBadge, ReviewBadge, StatusBadge, TestBadge, TestBanner } from "../../components/ui";
import { fmtDateTime, fmtDuration } from "../../lib/format";
import { usePaged } from "../../lib/hooks";
import { CameraSelect, useFilterParams } from "./Violations";

/** Y2: кадры каждого визита, включая проезд. */
function VisitFrames({ id }: { id: string }) {
  const { t } = useTranslation();
  const q = useQuery({
    queryKey: ["yellow", "visit", id],
    queryFn: () => api<Visit & { evidence: EvidenceItem[]; violation_id: number | null }>(`/yellow/visits/${encodeURIComponent(id)}`),
  });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const label = (e: EvidenceItem) =>
    ({ "visit.entered": t("card.frame_entered"), "visit.left": t("card.frame_resolved"), "yellow.detected": t("card.frame_detected"), "yellow.fixed": t("card.frame_fixed"), "yellow.resolved": t("card.frame_resolved") })[e.event_type ?? ""] ?? t("card.frame");
  return (
    <div className="stack" style={{ gap: 10 }}>
      <EvidenceViewer items={q.data.evidence} module="yellow" labelFor={label} />
      {q.data.violation_id && (
        <Link to={`/yellow/violations/${q.data.violation_id}`}>{t("card.title", { id: q.data.violation_id })}</Link>
      )}
    </div>
  );
}

export function VisitsPage() {
  const { t } = useTranslation();
  const f = useFilterParams();
  const params = { status: f.get("status"), plate: f.get("plate"), from: f.get("from"), to: f.get("to"), camera: f.get("camera") };
  const q = usePaged<Visit>(["yellow", "visits"], "/yellow/visits", params);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <PageHead title={t("yellow.visits")} sub={t("yellow.visits_sub")} />
      <TestBanner show={q.items.some((v) => v.synthetic)} />
      <div className="card">
        <div className="filters">
          <label className="field grow">
            <span>{t("plate.label")}</span>
            <input className="input" placeholder={t("plate.search_placeholder")} value={f.get("plate")} onChange={(e) => f.set({ plate: e.target.value })} />
          </label>
          <label className="field">
            <span>{t("parking.status")}</span>
            <select className="select" value={f.get("status")} onChange={(e) => f.set({ status: e.target.value })}>
              <option value="">{t("common.all")}</option>
              {["in_zone", "passed", "detected", "resolved", "fixed"].map((s) => (
                <option key={s} value={s}>
                  {t(`status.${s}`)}
                </option>
              ))}
            </select>
          </label>
          <CameraSelect module="yellow" value={f.get("camera")} onChange={(v) => f.set({ camera: v })} />
          <PeriodFields value={{ from: f.get("from"), to: f.get("to") }} onChange={(v) => f.set(v)} />
        </div>
        {q.isLoading && <Loading />}
        {q.error && (
          <div className="card-body">
            <ErrorBox error={q.error} />
          </div>
        )}
        {q.data && !q.items.length && <Empty />}
        {q.items.length > 0 && (
          <div className="table-wrap">
            <table className="table cards">
              <thead>
                <tr>
                  <th>{t("plate.label")}</th>
                  <th>{t("parking.status")}</th>
                  <th>{t("yellow.entered_at")}</th>
                  <th>{t("yellow.left_at")}</th>
                  <th className="num">{t("yellow.duration")}</th>
                  <th>{t("yellow.camera")}</th>
                  <th>{t("yellow.zone")}</th>
                </tr>
              </thead>
              <tbody>
                {q.items.map((v) => (
                  <Fragment key={v.id}>
                  <tr className="clickable" onClick={() => setOpen(open === v.id ? null : v.id)} aria-expanded={open === v.id}>
                    <td data-label={t("plate.label")}>
                      <PlateBadge plate={v.plate} /> <TestBadge show={v.synthetic} />
                    </td>
                    <td data-label={t("parking.status")}>
                      <div className="row" style={{ gap: 6 }}>
                        <StatusBadge status={v.status} />
                        {v.needs_review && <ReviewBadge />}
                      </div>
                      {v.review_reason && <div className="small muted">{t(`review_reason.${v.review_reason}`, { defaultValue: v.review_reason })}</div>}
                    </td>
                    <td className="mono nowrap" data-label={t("yellow.entered_at")}>{fmtDateTime(v.entered_at)}</td>
                    <td className="mono nowrap" data-label={t("yellow.left_at")}>{fmtDateTime(v.left_at)}</td>
                    <td className="num" data-label={t("yellow.duration")}>{fmtDuration(v.duration_ms, t)}</td>
                    <td className="place" data-label={t("yellow.camera")}>
                      <span className="ellipsis" title={v.camera.name}>{v.camera.name}</span>
                      <span className="ellipsis small muted" title={v.camera.address}>{v.camera.address}</span>
                    </td>
                    <td className="place" data-label={t("yellow.zone")}>
                      <span className="ellipsis" title={v.zone.name}>{v.zone.name}</span>
                      <div className="small">
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0 }}>
                          {open === v.id ? t("common.collapse") : t("yellow.visit_frames")}
                        </button>
                      </div>
                    </td>
                  </tr>
                  {open === v.id && (
                    <tr>
                      <td colSpan={7} className="wide" style={{ background: "var(--surface-2)" }}>
                        <VisitFrames id={v.id} />
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {q.data && <LoadMore shown={q.items.length} total={q.total} hasMore={!!q.hasNextPage} onMore={() => void q.fetchNextPage()} loading={q.isFetchingNextPage} />}
      </div>
    </>
  );
}
