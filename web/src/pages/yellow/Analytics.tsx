import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api, downloadUrl } from "../../api/client";
import type { YellowAnalytics } from "../../api/types";
import { BarList, ChartOrTable, ColumnChart, Heatmap, Legend, useStatusSeries } from "../../components/Charts";
import { Icon } from "../../components/Icon";
import { ErrorBox, Kpi, Loading, PageHead, PeriodFields } from "../../components/ui";
import { fmtDateTime, fmtPct, todayLocal } from "../../lib/format";
import { ViolationMap } from "../../components/ViolationMap";
import { CameraSelect, useFilterParams } from "./Violations";

function bucketLabel(b: string, g: string) {
  const [y, m, d] = b.split("-");
  return g === "month" ? `${m}.${y}` : `${d}.${m}`;
}

export function YellowAnalyticsPage() {
  const { t } = useTranslation();
  const series = useStatusSeries();
  const f = useFilterParams({ from: todayLocal(-29), to: todayLocal(), granularity: "day" });
  const params = { from: f.get("from"), to: f.get("to"), granularity: f.get("granularity"), camera: f.get("camera") };
  const q = useQuery({ queryKey: ["yellow", "analytics", params], queryFn: () => api<YellowAnalytics>("/yellow/analytics", { params }) });
  const a = q.data;
  const g = params.granularity;

  return (
    <>
      <PageHead
        title={t("analytics.title")}
        sub={t("analytics.sub", { tz: a?.period.timezone ?? "Asia/Almaty" })}
        actions={
          <a className="btn btn-primary" href={downloadUrl("/yellow/reports/summary", { ...params, format: "xlsx" })}>
            <Icon name="download" />
            {t("analytics.summary_xlsx")}
          </a>
        }
      />
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="filters" style={{ borderRadius: "var(--radius)", borderBottom: 0 }}>
          <PeriodFields value={{ from: f.get("from"), to: f.get("to") }} onChange={(v) => f.set(v)} />
          <div className="field">
            <span id="granularity-label">{t("time.granularity")}</span>
            <div className="seg" role="group" aria-labelledby="granularity-label">
              {(["day", "week", "month"] as const).map((k) => (
                <button key={k} type="button" aria-pressed={g === k} onClick={() => f.set({ granularity: k })}>
                  {t(k === "month" ? "time.month_g" : `time.${k}`)}
                </button>
              ))}
            </div>
          </div>
          <CameraSelect module="yellow" value={f.get("camera")} onChange={(v) => f.set({ camera: v })} />
        </div>
      </div>
      {q.isLoading && <Loading />}
      {q.error && <ErrorBox error={q.error} onRetry={() => void q.refetch()} />}
      {a && (
        <>
          <div className="kpis">
            <Kpi accent="y" label={t("analytics.total")} value={a.totals.total} />
            <Kpi accent="y" icon="flag" label={t("analytics.fixed")} value={a.totals.fixed} />
            <Kpi accent="y" icon="check" label={t("analytics.resolved")} value={a.totals.resolved} />
            <Kpi
              accent="y"
              label={t("analytics.resolved_share")}
              value={a.resolved_share.value === null ? t("analytics.no_data") : fmtPct(a.resolved_share.value)}
              sub={`${a.resolved_share.numerator} / ${a.resolved_share.denominator}`}
            />
            <Kpi accent="y" icon="clock" label={t("analytics.in_progress")} value={a.totals.detected} />
            <Kpi accent="y" icon="car" label={t("analytics.repeat")} value={a.repeat_offenders_count} />
          </div>
          <div className="stack">
            <div className="card">
              <div className="card-head">
                <h2>{t("analytics.by_period")}</h2>
                <div className="spacer" />
                <Legend series={series} />
              </div>
              <div className="card-body">
                <ChartOrTable
                  chart={<ColumnChart data={a.series} series={series} xLabel={(d) => bucketLabel(d.bucket, g)} ariaLabel={t("analytics.by_period")} />}
                  table={
                    <table className="table">
                      <thead>
                        <tr>
                          <th>{t("time.granularity")}</th>
                          <th className="num">{t("analytics.total")}</th>
                          {series.map((s) => (
                            <th key={s.key} className="num">
                              {s.label}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {a.series.map((r) => (
                          <tr key={r.bucket}>
                            <td className="mono">{bucketLabel(r.bucket, g)}</td>
                            <td className="num">{r.total}</td>
                            {series.map((s) => (
                              <td key={s.key} className="num">
                                {r[s.key as "fixed"]}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  }
                />
              </div>
            </div>
            <div className="grid grid-2">
              <div className="card">
                <div className="card-head">
                  <h2>{t("analytics.by_hour")}</h2>
                  <div className="spacer" />
                  <Legend series={series} />
                </div>
                <div className="card-body">
                  <ColumnChart data={a.by_hour} series={series} xLabel={(d) => String(d.hour).padStart(2, "0")} height={200} ariaLabel={t("analytics.by_hour")} />
                </div>
              </div>
              <div className="card">
                <div className="card-head">
                  <h2>{t("analytics.by_camera")}</h2>
                </div>
                <div className="card-body">
                  {a.by_camera.length ? (
                    <table className="table">
                      <thead>
                        <tr>
                          <th>{t("yellow.camera")}</th>
                          <th className="num">{t("analytics.total")}</th>
                          <th className="num">{t("status.fixed")}</th>
                          <th className="num">{t("status.resolved")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {a.by_camera.map((c) => (
                          <tr key={c.camera_id}>
                            <td>{c.name}</td>
                            <td className="num">{c.total}</td>
                            <td className="num">{c.fixed}</td>
                            <td className="num">{c.resolved}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="muted">{t("analytics.no_data")}</div>
                  )}
                  {a.by_camera.length > 1 && (
                    <div style={{ marginTop: 14 }}>
                      <BarList data={a.by_camera} label={(c) => c.name} value={(c) => c.total} color="var(--viz-seq)" />
                    </div>
                  )}
                  <h3 style={{ margin: "18px 0 8px" }}>{t("analytics.map")}</h3>
                  <ViolationMap rows={a.by_camera} />
                </div>
              </div>
            </div>
            <div className="grid grid-2">
              <div className="card">
                <div className="card-head">
                  <h2>{t("analytics.heatmap")}</h2>
                </div>
                <div className="card-body">
                  <Heatmap grid={a.heatmap} ariaLabel={t("analytics.heatmap")} />
                </div>
              </div>
              <div className="card">
                <div className="card-head">
                  <h2>{t("analytics.repeat")}</h2>
                </div>
                <div className="card-body">
                  <p className="small muted" style={{ marginTop: 0 }}>
                    {t("analytics.repeat_hint")}
                  </p>
                  {a.repeat_offenders.length ? (
                    <table className="table">
                      <thead>
                        <tr>
                          <th>{t("plate.label")}</th>
                          <th className="num">{t("analytics.fixed")}</th>
                          <th>{t("yellow.detected_at")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {a.repeat_offenders.map((r) => (
                          <tr key={r.plate}>
                            <td>
                              <Link to={`/yellow/violations?plate=${encodeURIComponent(r.plate)}&status=fixed`}>
                                <span className="plate">{r.plate}</span>
                              </Link>
                            </td>
                            <td className="num">{r.count}</td>
                            <td className="mono small">{fmtDateTime(r.last_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="muted">{t("analytics.no_data")}</div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </>
      )}
    </>
  );
}
