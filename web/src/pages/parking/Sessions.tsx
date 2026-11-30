import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { downloadUrl } from "../../api/client";
import type { ParkingSession } from "../../api/types";
import { Icon } from "../../components/Icon";
import { DeliveryBadge, DemoScaleBanner, Empty, ErrorBox, Loading, LoadMore, PageHead, PeriodFields, PlateBadge, ReviewBadge, StatusBadge, TestBadge, TestBanner } from "../../components/ui";
import { fmtDateTime, fmtDuration, fmtKzt } from "../../lib/format";
import { usePaged } from "../../lib/hooks";
import { useFilterParams } from "../yellow/Violations";

export function SessionsTable({ rows, onOpen }: { rows: ParkingSession[]; onOpen?: (s: ParkingSession) => void }) {
  const { t } = useTranslation();
  return (
    <div className="table-wrap">
      <table className="table cards">
        <thead>
          <tr>
            <th>{t("plate.label")}</th>
            <th>{t("parking.zone")}</th>
            <th>{t("parking.entry")}</th>
            <th>{t("parking.exit")}</th>
            <th className="num">{t("parking.duration")}</th>
            <th className="num">{t("parking.paid")}</th>
            <th className="num">{t("parking.amount")}</th>
            <th>{t("parking.status")}</th>
            {onOpen && <th>{t("parking.delivery")}</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.id} className={onOpen ? "clickable" : ""} onClick={() => onOpen?.(s)}>
              <td className="wide" data-label={t("plate.label")}>
                <PlateBadge plate={s.plate} /> <TestBadge show={s.synthetic} />
                {s.time_scale > 1 && <span className="badge b-yellow" style={{ marginLeft: 4 }}>×{s.time_scale}</span>}
              </td>
              <td className="place" data-label={t("parking.zone")}>
                <span className="ellipsis" title={s.zone.name}>{s.zone.name}</span>
              </td>
              <td className="mono nowrap" data-label={t("parking.entry")}>{fmtDateTime(s.entry_at)}</td>
              <td className="mono nowrap" data-label={t("parking.exit")}>{fmtDateTime(s.exit_at)}</td>
              <td className="num" data-label={t("parking.duration")}>{fmtDuration(s.duration_ms, t)}</td>
              <td className="num" data-label={t("parking.paid")}>{fmtDuration(s.paid_ms, t)}</td>
              <td className="num" data-label={t("parking.amount")}>
                <strong>{fmtKzt(s.amount_kzt)}</strong>
              </td>
              <td data-label={t("parking.status")}>
                <div className="row" style={{ gap: 4 }}>
                  {s.status === "review" ? <ReviewBadge /> : <StatusBadge status={s.status} />}
                  {s.needs_review && s.status !== "review" && <ReviewBadge />}
                </div>
              </td>
              {onOpen && <td data-label={t("parking.delivery")}>{s.status === "closed" ? <DeliveryBadge status={s.delivery_status} /> : <span className="faint">—</span>}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SessionsPage() {
  const { t } = useTranslation();
  const nav = useNavigate();
  const f = useFilterParams();
  const params = { plate: f.get("plate"), from: f.get("from"), to: f.get("to"), status: f.get("status"), delivery_status: f.get("delivery_status") };
  const q = usePaged<ParkingSession>(["parking", "sessions"], "/parking/sessions", params);
  const scale = Math.max(1, ...q.items.map((s) => s.time_scale));
  return (
    <>
      <PageHead
        title={t("parking.journal")}
        sub={t("parking.journal_sub")}
        actions={
          <a className="btn" href={downloadUrl("/parking/sessions/export", { ...params, format: "xlsx" })}>
            <Icon name="download" />
            {t("common.export_xlsx")}
          </a>
        }
      />
      <DemoScaleBanner scale={scale} />
      <TestBanner show={q.items.some((s) => s.synthetic)} />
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
              <option value="open">{t("status.open")}</option>
              <option value="closed">{t("status.closed")}</option>
              <option value="review">{t("status.review")}</option>
            </select>
          </label>
          <label className="field">
            <span>{t("parking.delivery")}</span>
            <select className="select" value={f.get("delivery_status")} onChange={(e) => f.set({ delivery_status: e.target.value })}>
              <option value="">{t("common.all")}</option>
              {["pending", "sent", "failed", "none"].map((s) => (
                <option key={s} value={s}>
                  {t(`delivery.${s}`)}
                </option>
              ))}
            </select>
          </label>
          <PeriodFields value={{ from: f.get("from"), to: f.get("to") }} onChange={(v) => f.set(v)} />
        </div>
        {q.isLoading && <Loading />}
        {q.error && (
          <div className="card-body">
            <ErrorBox error={q.error} />
          </div>
        )}
        {q.data && !q.items.length && <Empty />}
        {q.items.length > 0 && <SessionsTable rows={q.items} onOpen={(s) => nav(`/parking/sessions/${encodeURIComponent(s.id)}`)} />}
        {q.data && <LoadMore shown={q.items.length} total={q.total} hasMore={!!q.hasNextPage} onMore={() => void q.fetchNextPage()} loading={q.isFetchingNextPage} />}
      </div>
    </>
  );
}
