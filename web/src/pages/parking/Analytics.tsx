import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { Occupancy, ParkingAnalytics } from "../../api/types";
import { ChartOrTable, ColumnChart } from "../../components/Charts";
import { ErrorBox, Kpi, Loading, PageHead, PeriodFields } from "../../components/ui";
import { fmtDuration, fmtKzt, fmtNum, todayLocal } from "../../lib/format";
import { useFilterParams } from "../yellow/Violations";

export function ParkingAnalyticsPage() {
  const { t } = useTranslation();
  const f = useFilterParams({ from: todayLocal(-29), to: todayLocal() });
  const params = { from: f.get("from"), to: f.get("to") };
  const q = useQuery({ queryKey: ["parking", "analytics", params], queryFn: () => api<ParkingAnalytics>("/parking/analytics", { params }) });
  const occ = useQuery({ queryKey: ["kpi", "occupancy"], queryFn: () => api<Occupancy>("/parking/occupancy"), refetchInterval: 15_000 });
  const a = q.data;
  const amountSeries = [{ key: "amount_kzt", label: t("parking.amount_total"), color: "var(--viz-seq)" }];
  const occSeries = [{ key: "avg_occupied", label: t("parking.avg_cars"), color: "var(--viz-seq)" }];
  return (
    <>
      <PageHead title={t("parking.analytics")} sub={t("parking.analytics_sub")} />
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="filters" style={{ borderRadius: "var(--radius)", borderBottom: 0 }}>
          <PeriodFields value={params} onChange={(v) => f.set(v)} />
        </div>
      </div>
      <div className="kpis">
        <Kpi accent="p" icon="car" label={t("parking.occupied")} value={occ.data?.occupied ?? "—"} sub={[occ.data?.capacity ? `${t("parking.capacity")}: ${occ.data.capacity}` : null, occ.data?.uncertain ? t("parking.uncertain", { n: occ.data.uncertain }) : null].filter(Boolean).join(" · ") || undefined} />
        <Kpi accent="p" label={t("parking.free_est")} value={occ.data?.free_estimate ?? "—"} sub={t("parking.estimate_note")} />
        {a && (
          <>
            <Kpi accent="p" icon="parking" label={t("parking.sessions")} value={a.totals.sessions} sub={`${t("parking.paid_sessions")}: ${a.totals.paid_sessions} · ${t("parking.free_sessions")}: ${a.totals.free_sessions}`} />
            <Kpi accent="p" icon="wallet" label={t("parking.amount_total")} value={fmtKzt(a.totals.amount_kzt)} />
            <Kpi accent="p" icon="clock" label={t("parking.avg_duration")} value={fmtDuration(a.totals.avg_duration_ms, t)} />
          </>
        )}
      </div>
      {q.isLoading && <Loading />}
      {q.error && <ErrorBox error={q.error} />}
      {a && (
        <div className="grid grid-2">
          <div className="card">
            <div className="card-head">
              <h2>{t("parking.by_day")}</h2>
            </div>
            <div className="card-body">
              <ChartOrTable
                chart={<ColumnChart data={a.by_day} series={amountSeries} xLabel={(d) => d.day.slice(8) + "." + d.day.slice(5, 7)} valueFmt={(n) => fmtNum(n)} ariaLabel={t("parking.by_day")} />}
                table={
                  <table className="table">
                    <thead>
                      <tr>
                        <th>{t("time.day")}</th>
                        <th className="num">{t("parking.sessions")}</th>
                        <th className="num">{t("parking.amount_total")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {a.by_day.map((d) => (
                        <tr key={d.day}>
                          <td className="mono">{d.day.split("-").reverse().join(".")}</td>
                          <td className="num">{d.sessions}</td>
                          <td className="num">{fmtKzt(d.amount_kzt)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                }
              />
            </div>
          </div>
          <div className="card">
            <div className="card-head">
              <h2>{t("parking.by_hour")}</h2>
            </div>
            <div className="card-body">
              <ChartOrTable
                chart={<ColumnChart data={a.by_hour} series={occSeries} xLabel={(d) => String(d.hour).padStart(2, "0")} valueFmt={(n) => fmtNum(n, 1)} integer={false} ariaLabel={t("parking.by_hour")} />}
                table={
                  <table className="table">
                    <thead>
                      <tr>
                        <th>{t("time.h")}</th>
                        <th className="num">{t("parking.avg_cars")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {a.by_hour.map((d) => (
                        <tr key={d.hour}>
                          <td className="mono">{String(d.hour).padStart(2, "0")}:00</td>
                          <td className="num">{fmtNum(d.avg_occupied, 2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                }
              />
            </div>
          </div>
        </div>
      )}
    </>
  );
}
