import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Delivery } from "../api/types";
import { Icon } from "../components/Icon";
import { DeliveryBadge, Empty, ErrorBox, Loading, PageHead, TestBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDateTime } from "../lib/format";
import { useFilterParams } from "./yellow/Violations";

export function DeliveriesPage() {
  const { t } = useTranslation();
  const { can } = useAuth();
  const qc = useQueryClient();
  const f = useFilterParams();
  const q = useQuery({
    queryKey: ["deliveries", f.get("status")],
    queryFn: () => api<{ items: Delivery[]; smtp_configured: boolean }>("/deliveries", { params: { status: f.get("status"), limit: 300 } }),
    refetchInterval: 10_000,
  });
  const retry = useMutation({ mutationFn: (id: number) => api(`/deliveries/${id}/retry`, { method: "POST" }), onSuccess: () => void qc.invalidateQueries({ queryKey: ["deliveries"] }) });
  return (
    <>
      <PageHead title={t("delivery.title")} />
      {q.data && !q.data.smtp_configured && (
        <div className="banner banner-warn"><Icon name="alert" />{t("delivery.smtp_off")}</div>
      )}
      <div className="card">
        <div className="filters">
          <label className="field">
            <span>{t("parking.status")}</span>
            <select className="select" value={f.get("status")} onChange={(e) => f.set({ status: e.target.value })}>
              <option value="">{t("common.all")}</option>
              {["pending", "sent", "failed"].map((s) => <option key={s} value={s}>{t(`delivery.${s}`)}</option>)}
            </select>
          </label>
        </div>
        {q.isLoading && <Loading />}
        {q.error && <div className="card-body"><ErrorBox error={q.error} /></div>}
        {q.data && !q.data.items.length && <Empty hint="" />}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t("delivery.object")}</th>
                  <th>{t("delivery.recipient")}</th>
                  <th>{t("parking.status")}</th>
                  <th className="num">{t("delivery.attempts")}</th>
                  <th>{t("delivery.error")}</th>
                  <th>{t("delivery.sent_at")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <span className={`badge ${d.module === "yellow" ? "b-yellow" : "b-parking"}`}>{d.module === "yellow" ? "Y" : "P"}</span>{" "}
                      <Link to={d.object_type === "yellow_violation" ? `/yellow/violations/${d.object_id}` : `/parking/sessions/${encodeURIComponent(d.object_id)}`}>
                        {d.object_type === "yellow_violation" ? `№${d.object_id}` : d.object_id.slice(0, 14)}
                      </Link>{" "}
                      <TestBadge show={d.synthetic} />
                      <div className="small faint mono">{fmtDateTime(d.created_at)}</div>
                    </td>
                    <td>{d.address}<div className="small faint">{d.channel}</div></td>
                    <td><DeliveryBadge status={d.status} /></td>
                    <td className="num">{d.attempts}</td>
                    <td className="small">{d.last_error ? t(`delivery.errors.${d.last_error}`, { defaultValue: d.last_error }) : "—"}</td>
                    <td className="mono small">{fmtDateTime(d.sent_at)}</td>
                    <td className="num">
                      {d.status !== "sent" && !d.synthetic && can("admin", "operator") && (
                        <button className="btn btn-sm" onClick={() => retry.mutate(d.id)} disabled={retry.isPending}>
                          <Icon name="refresh" />{t("delivery.retry")}
                        </button>
                      )}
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
