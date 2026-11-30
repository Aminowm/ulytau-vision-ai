import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { ParkingSettings, SettingsResp, YellowSettings } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, PageHead, useErrorText } from "../../components/ui";
import { fmtDateTime } from "../../lib/format";
import { moduleOn } from "../../lib/mode";

function useSettings<T>(key: "yellow" | "parking") {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["settings", key], queryFn: () => api<SettingsResp<T>>(`/settings/${key}`) });
  const m = useMutation({
    mutationFn: (value: T) => api<SettingsResp<T>>(`/settings/${key}`, { method: "PUT", body: value }),
    onSuccess: (r) => qc.setQueryData(["settings", key], r),
  });
  return { q, m };
}

function NumField({ label, hint, value, onChange, min, step = 1, def, allowEmpty }: { label: string; hint: string; value: number | null; onChange: (v: number | null) => void; min: number; step?: number; def?: string; allowEmpty?: boolean }) {
  const { t } = useTranslation();
  return (
    <label className="field">
      <span>
        {label} {def && <span className="faint">({t("settings.pdf_default", { v: def })})</span>}
      </span>
      <input
        className="input"
        type="number"
        min={min}
        step={step}
        value={value ?? ""}
        required={!allowEmpty}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
      <span className="hint">{hint}</span>
    </label>
  );
}

function Panel<T extends object>({ k, title, render }: { k: "yellow" | "parking"; title: string; render: (v: T, set: (p: Partial<T>) => void) => React.ReactNode }) {
  const { t } = useTranslation();
  const errText = useErrorText();
  const { q, m } = useSettings<T>(k);
  const [v, setV] = useState<T | null>(null);
  useEffect(() => {
    if (q.data) setV(q.data.value);
  }, [q.data]);
  if (q.isLoading || !v) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <form className="card" onSubmit={(e) => { e.preventDefault(); m.mutate(v); }}>
      <div className="card-head">
        <h2>{title}</h2>
        <div className="spacer" />
        <span className="small faint">
          {t("common.version", { v: q.data!.version })} · {fmtDateTime(q.data!.updated_at)}
        </span>
      </div>
      <div className="card-body stack">
        <div className="form-grid">{render(v, (p) => setV({ ...v, ...p }))}</div>
        {m.error && <div className="banner banner-error">{errText(m.error)}</div>}
        {m.isSuccess && <div className="banner banner-ok"><Icon name="check" />{t("common.saved")}</div>}
        <div className="row">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{t("common.save")}</button>
        </div>
      </div>
    </form>
  );
}

export function SettingsPage() {
  const { t } = useTranslation();
  return (
    <>
      <PageHead title={t("settings.title")} sub={t("settings.applies_note")} />
      <div className="grid grid-2">
        {moduleOn("yellow") && <Panel<YellowSettings>
          k="yellow"
          title={t("settings.yellow")}
          render={(v, set) => (
            <>
              <NumField label={`${t("settings.threshold")}, ${t("common.seconds")}`} hint={t("settings.threshold_hint")} def="120" min={1} value={v.threshold_s} onChange={(n) => set({ threshold_s: n ?? 0 })} />
              <NumField label={`${t("settings.fix_window")}, ${t("common.seconds")}`} hint={t("settings.fix_window_hint")} def="60" min={1} value={v.fix_window_s} onChange={(n) => set({ fix_window_s: n ?? 0 })} />
            </>
          )}
        />}
        {moduleOn("parking") && <Panel<ParkingSettings>
          k="parking"
          title={t("settings.parking")}
          render={(v, set) => (
            <>
              <NumField label={t("settings.free_min")} hint={t("settings.free_min_hint")} def="15" min={0} value={v.free_min} onChange={(n) => set({ free_min: n ?? 0 })} />
              <NumField label={t("settings.rate")} hint={t("settings.rate_hint")} def="100" min={0} value={v.rate_kzt} onChange={(n) => set({ rate_kzt: n ?? 0 })} />
              <NumField label={t("settings.time_scale")} hint={t("settings.time_scale_hint")} def="1" min={1} value={v.time_scale} onChange={(n) => set({ time_scale: n ?? 1 })} />
              <NumField label={t("settings.capacity")} hint={t("settings.capacity_hint")} min={1} allowEmpty value={v.capacity} onChange={(n) => set({ capacity: n })} />
            </>
          )}
        />}
      </div>
    </>
  );
}
