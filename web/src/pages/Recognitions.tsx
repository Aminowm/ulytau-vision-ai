import { useTranslation } from "react-i18next";
import type { Recognition } from "../api/types";
import { Empty, ErrorBox, Loading, LoadMore, PageHead, PeriodFields, PlateBadge, TestBadge, TestBanner } from "../components/ui";
import { fmtDateTime } from "../lib/format";
import { useCameraNames, usePaged } from "../lib/hooks";
import { useFilterParams } from "./yellow/Violations";

export function RecognitionsPage() {
  const { t } = useTranslation();
  const cameraName = useCameraNames();
  const f = useFilterParams();
  const params = { plate: f.get("plate"), status: f.get("status"), from: f.get("from"), to: f.get("to") };
  const q = usePaged<Recognition>(["recognitions"], "/recognitions", params);
  return (
    <>
      <PageHead title={t("recognitions.title")} sub={t("recognitions.sub")} />
      <TestBanner show={q.items.some((r) => r.synthetic)} />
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
              <option value="read">{t("plate.label")}</option>
              <option value="unreadable">{t("plate.unreadable")}</option>
            </select>
          </label>
          <PeriodFields value={{ from: f.get("from"), to: f.get("to") }} onChange={(v) => f.set(v)} />
        </div>
        {q.isLoading && <Loading />}
        {q.error && <div className="card-body"><ErrorBox error={q.error} /></div>}
        {q.data && !q.items.length && <Empty />}
        {q.items.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t("recognitions.observed")}</th>
                  <th>{t("plate.label")}</th>
                  <th className="num">{t("plate.confidence")}</th>
                  <th>{t("yellow.camera")}</th>
                  <th>{t("recognitions.track")}</th>
                  <th>{t("card.frame")}</th>
                  <th>{t("card.plate_crop")}</th>
                </tr>
              </thead>
              <tbody>
                {q.items.map((r) => (
                  <tr key={r.id}>
                    <td className="mono nowrap">{fmtDateTime(r.observed_at)}</td>
                    <td><PlateBadge plate={r.plate} /> <TestBadge show={r.synthetic} /></td>
                    <td className="num">{r.plate.confidence != null ? r.plate.confidence.toFixed(2) : "—"}</td>
                    <td>{cameraName(r.camera_id)}</td>
                    <td className="mono">{r.track_id ?? "—"}</td>
                    <td>{r.frame_url ? <a href={r.frame_url} target="_blank" rel="noreferrer"><img src={r.frame_url} alt="" style={{ height: 40, borderRadius: 4 }} loading="lazy" /></a> : "—"}</td>
                    <td>{r.crop_url ? <img src={r.crop_url} alt="" style={{ height: 28, borderRadius: 3 }} loading="lazy" /> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {q.data && <LoadMore shown={q.items.length} total={q.total} hasMore={!!q.hasNextPage} onMore={() => void q.fetchNextPage()} />}
      </div>
    </>
  );
}
