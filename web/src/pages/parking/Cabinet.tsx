import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../../api/client";
import type { Page, ParkingDetail, ParkingSession } from "../../api/types";
import { DemoScaleBanner, Empty, ErrorBox, Kpi, Loading, LoadMore, PageHead, PeriodFields, TestBanner } from "../../components/ui";
import { fmtKzt } from "../../lib/format";
import { usePaged } from "../../lib/hooks";
import { useFilterParams } from "../yellow/Violations";
import { SessionView } from "./SessionDetail";
import { SessionsTable } from "./Sessions";

export function CabinetPage() {
  const { t } = useTranslation();
  const nav = useNavigate();
  const f = useFilterParams();
  const params = { plate: f.get("plate"), from: f.get("from"), to: f.get("to") };
  const q = usePaged<ParkingSession>(["parking", "cabinet"], "/cabinet/records", params, { refetchInterval: 20_000 });
  const first = q.data?.pages[0] as (Page<ParkingSession> & { amount_total_kzt: number }) | undefined;
  return (
    <>
      <PageHead title={t("cabinet.title")} sub={t("cabinet.sub")} />
      <DemoScaleBanner scale={Math.max(1, ...q.items.map((s) => s.time_scale))} />
      <TestBanner show={q.items.some((s) => s.synthetic)} />
      <div className="kpis">
        <Kpi accent="p" label={t("cabinet.records")} value={q.total} />
        <Kpi accent="p" label={t("cabinet.total_amount")} value={first ? fmtKzt(first.amount_total_kzt) : "—"} />
      </div>
      <div className="card">
        <div className="filters">
          <label className="field grow">
            <span>{t("plate.label")}</span>
            <input className="input" placeholder={t("plate.search_placeholder")} value={f.get("plate")} onChange={(e) => f.set({ plate: e.target.value })} />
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
        {q.items.length > 0 && <SessionsTable rows={q.items} onOpen={(s) => nav(`/cabinet/${encodeURIComponent(s.id)}`)} />}
        {q.data && <LoadMore shown={q.items.length} total={q.total} hasMore={!!q.hasNextPage} onMore={() => void q.fetchNextPage()} />}
      </div>
    </>
  );
}

export function CabinetRecordPage() {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["parking", "cabinet", "record", id], queryFn: () => api<ParkingDetail>(`/cabinet/records/${encodeURIComponent(id ?? "")}`) });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  return <SessionView s={q.data} back="/cabinet" />;
}
