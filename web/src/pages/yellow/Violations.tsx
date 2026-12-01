import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, downloadUrl } from "../../api/client";
import type { Camera, Violation } from "../../api/types";
import { Icon } from "../../components/Icon";
import { Empty, ErrorBox, Loading, LoadMore, PageHead, PeriodFields, PlateBadge, ReviewBadge, StatusBadge, TestBadge, TestBanner } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { fmtDateTime } from "../../lib/format";
import { cleanParams, usePaged } from "../../lib/hooks";

export function useFilterParams(defaults: Record<string, string> = {}) {
  const [sp, setSp] = useSearchParams();
  const get = (k: string) => sp.get(k) ?? defaults[k] ?? "";
  const set = (patch: Record<string, string>) => {
    const next = { ...Object.fromEntries(sp.entries()), ...patch };
    setSp(cleanParams(next), { replace: true });
  };
  return { get, set, all: cleanParams({ ...defaults, ...Object.fromEntries(sp.entries()) }) };
}

export function CameraSelect({ module, value, onChange }: { module: "yellow" | "parking"; value: string; onChange: (v: string) => void }) {
  const { t } = useTranslation();
  const { can } = useAuth();
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras"), enabled: can("admin", "operator", "presenter") });
  if (!can("admin", "operator", "presenter")) return null;
  return (
    <label className="field">
      <span>{t("yellow.camera")}</span>
      <select className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("common.all")}</option>
        {cams.data?.items
          .filter((c) => c.module === module)
          .map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
      </select>
    </label>
  );
}

export function ViolationsPage({ queue = false }: { queue?: boolean }) {
  const { t } = useTranslation();
  const nav = useNavigate();
  const f = useFilterParams(queue ? { status: "fixed" } : {});
  const params = {
    status: f.get("status"),
    plate: f.get("plate"),
    from: f.get("from"),
    to: f.get("to"),
    camera: f.get("camera"),
  };
  const q = usePaged<Violation>(["yellow", "violations"], "/yellow/violations", params);
  const rows = queue && f.get("reviewed") !== "all" ? q.items.filter((v) => !v.review_status) : q.items;

  return (
    <>
      <PageHead
        title={queue ? t("yellow.queue") : t("yellow.journal")}
        sub={queue ? t("yellow.queue_sub") : t("yellow.journal_sub")}
        actions={
          <a className="btn" href={downloadUrl("/yellow/violations/export", params)}>
            <Icon name="download" />
            {t("common.export_xlsx")}
          </a>
        }
      />
      <TestBanner show={q.items.some((v) => v.synthetic)} />
      <div className="card">
        <form className="filters" onSubmit={(e) => e.preventDefault()}>
          <label className="field grow">
            <span>{t("plate.label")}</span>
            <input className="input" placeholder={t("plate.search_placeholder")} value={f.get("plate")} onChange={(e) => f.set({ plate: e.target.value })} />
          </label>
          {!queue && (
            <label className="field">
              <span>{t("parking.status")}</span>
              <select className="select" value={f.get("status")} onChange={(e) => f.set({ status: e.target.value })}>
                <option value="">{t("common.all")}</option>
                {["detected", "resolved", "fixed"].map((s) => (
                  <option key={s} value={s}>
                    {t(`status.${s}`)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {queue && (
            <label className="field">
              <span>{t("yellow.review")}</span>
              <select className="select" value={f.get("reviewed") || "open"} onChange={(e) => f.set({ reviewed: e.target.value })}>
                <option value="open">{t("yellow.not_reviewed")}</option>
                <option value="all">{t("common.all")}</option>
              </select>
            </label>
          )}
          <CameraSelect module="yellow" value={f.get("camera")} onChange={(v) => f.set({ camera: v })} />
          <PeriodFields value={{ from: f.get("from"), to: f.get("to") }} onChange={(v) => f.set(v)} />
          <button type="button" className="btn btn-ghost" onClick={() => f.set({ plate: "", status: queue ? "fixed" : "", camera: "", from: "", to: "" })}>
            {t("common.reset")}
          </button>
        </form>
        {q.isLoading && <Loading />}
        {q.error && (
          <div className="card-body">
            <ErrorBox error={q.error} onRetry={() => void q.refetch()} />
          </div>
        )}
        {q.data && !rows.length && <Empty />}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="table cards">
              <thead>
                <tr>
                  <th>№</th>
                  <th>{t("plate.label")}</th>
                  <th>{t("parking.status")}</th>
                  <th>{t("yellow.detected_at")}</th>
                  <th>{t("yellow.fixed_at")} / {t("yellow.resolved_at")}</th>
                  <th>{t("yellow.place")}</th>
                  <th>{t("yellow.evidence")}</th>
                  {queue && <th>{t("yellow.review")}</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((v) => (
                  <tr key={v.id} className="clickable" onClick={() => nav(`/yellow/violations/${v.id}`)}>
                    <td data-label="№">
                      <span className="idcell mono">
                        №{v.id} <TestBadge show={v.synthetic} />
                      </span>
                    </td>
                    <td data-label={t("plate.label")}>
                      <PlateBadge plate={v.plate} />
                    </td>
                    <td data-label={t("parking.status")}>
                      <StatusBadge status={v.status} />
                    </td>
                    <td className="mono nowrap" data-label={t("yellow.detected_at")}>{fmtDateTime(v.detected_at)}</td>
                    <td className="mono nowrap" data-label={`${t("yellow.fixed_at")} / ${t("yellow.resolved_at")}`}>{fmtDateTime(v.fixed_at ?? v.resolved_at)}</td>
                    <td className="place wide" data-label={t("yellow.place")}>
                      <span className="ellipsis" title={v.camera.name}>{v.camera.name}</span>
                      <span className="ellipsis small muted" title={[v.zone.name, v.camera.address].filter(Boolean).join(" · ")}>
                        {v.zone.name}
                        {v.camera.address ? ` · ${v.camera.address}` : ""}
                      </span>
                    </td>
                    <td data-label={t("yellow.evidence")}>
                      {v.status === "fixed" ? (
                        v.evidence_complete ? (
                          <span className="badge b-ok">
                            <Icon name="check" />
                            {t("yellow.evidence_ok")}
                          </span>
                        ) : (
                          <ReviewBadge />
                        )
                      ) : (
                        <span className="faint">—</span>
                      )}
                    </td>
                    {queue && <td data-label={t("yellow.review")}>{v.review_status ? <span className="badge b-ok">{t(`card.decision.${v.review_status}`)}</span> : <span className="badge b-pending">{t("yellow.not_reviewed")}</span>}</td>}
                  </tr>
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
