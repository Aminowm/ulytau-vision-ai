import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { Camera } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, PageHead, useErrorText } from "../../components/ui";
import { fmtDateTime } from "../../lib/format";
import { enabledModules, PRODUCT, uiMode } from "../../lib/mode";
import { CameraSourcePanel } from "./CameraSource";

interface Form {
  id: string;
  module: "yellow" | "parking";
  name: string;
  city: string;
  address: string;
  lat: string;
  lon: string;
}

const blank: Form = { id: "", module: uiMode() === "parking" ? "parking" : "yellow", name: "", city: "", address: "", lat: "", lon: "" };

export function CamerasPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras"), refetchInterval: 5000 });
  const [form, setForm] = useState<Form | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sourceFor, setSourceFor] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (f: Form) => {
      const body = { name: f.name, city: f.city, address: f.address, lat: f.lat ? Number(f.lat) : null, lon: f.lon ? Number(f.lon) : null };
      return editing ? api(`/cameras/${editing}`, { method: "PATCH", body }) : api("/cameras", { method: "POST", body: { ...body, id: f.id, module: f.module } });
    },
    onSuccess: () => {
      setForm(null);
      setEditing(null);
      setError(null);
      void qc.invalidateQueries({ queryKey: ["cameras"] });
    },
    onError: (e) => setError(errText(e)),
  });
  const toggle = useMutation({
    mutationFn: (c: Camera) => api(`/cameras/${c.id}`, { method: "PATCH", body: { is_active: !c.is_active } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["cameras"] }),
  });

  return (
    <>
      <PageHead
        title={t("camera.title")}
        sub={t("camera.stream_note")}
        actions={
          <button className="btn btn-primary" onClick={() => { setForm(blank); setEditing(null); setError(null); }}>
            <Icon name="plus" />
            {t("camera.new")}
          </button>
        }
      />
      {form && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-head">
            <h2>{editing ? `${t("common.edit")}: ${editing}` : t("camera.new")}</h2>
          </div>
          <form className="card-body stack" onSubmit={(e) => { e.preventDefault(); save.mutate(form); }}>
            <div className="form-grid">
              {!editing && (
                <>
                  <label className="field">
                    <span>{t("common.id")} *</span>
                    <input className="input" required pattern="[a-z0-9][a-z0-9\-_]{2,63}" value={form.id} onChange={(e) => setForm({ ...form, id: e.target.value })} />
                    <span className="hint">{t("camera.id_hint")}</span>
                  </label>
                  <label className="field">
                    <span>{t("camera.module")}</span>
                    <select className="select" value={form.module} onChange={(e) => setForm({ ...form, module: e.target.value as Form["module"] })}>
                      {enabledModules().map((m) => (
                        <option key={m} value={m}>
                          {PRODUCT[m]}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              )}
              <label className="field">
                <span>{t("common.name")} *</span>
                <input className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </label>
              <label className="field">
                <span>{t("camera.city")}</span>
                <input className="input" maxLength={64} value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
              </label>
              <label className="field">
                <span>{t("common.address")}</span>
                <input className="input" value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} />
              </label>
              <label className="field">
                <span>{t("camera.lat")}</span>
                <input className="input" type="number" step="any" value={form.lat} onChange={(e) => setForm({ ...form, lat: e.target.value })} />
              </label>
              <label className="field">
                <span>{t("camera.lon")}</span>
                <input className="input" type="number" step="any" value={form.lon} onChange={(e) => setForm({ ...form, lon: e.target.value })} />
              </label>
            </div>
            {error && <div className="banner banner-error">{error}</div>}
            <div className="row">
              <button className="btn btn-primary" type="submit" disabled={save.isPending}>{t("common.save")}</button>
              <button className="btn" type="button" onClick={() => setForm(null)}>{t("common.cancel")}</button>
            </div>
          </form>
        </div>
      )}
      {sourceFor && <CameraSourcePanel key={sourceFor} cameraId={sourceFor} onClose={() => setSourceFor(null)} />}
      <div className="card">
        {cams.isLoading && <Loading />}
        {cams.error && <div className="card-body"><ErrorBox error={cams.error} /></div>}
        {cams.data && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t("common.id")}</th>
                  <th>{t("common.name")}</th>
                  <th>{t("camera.module")}</th>
                  <th>{t("camera.status")}</th>
                  <th className="num">{t("camera.zones")}</th>
                  <th>{t("camera.last_seen")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {cams.data.items.map((c) => (
                  <tr key={c.id}>
                    <td className="mono">{c.id}</td>
                    <td>
                      <strong>{c.name}</strong>
                      <div className="small muted">{[c.city, c.address].filter(Boolean).join(" · ")}</div>
                    </td>
                    <td><span className={`badge ${c.module === "yellow" ? "b-yellow" : "b-parking"}`}>{c.module === "yellow" ? "Yellow Line Guard" : "Smart Parking"}</span></td>
                    <td>
                      <span className={`badge ${({ online: "b-resolved", degraded: "b-detected", offline: "b-fixed", unknown: "b-unread" } as const)[c.status]}`}>{t(`camera.${c.status}`)}</span>
                      {!c.is_active && <span className="badge b-unread" style={{ marginLeft: 4 }}>{t("common.inactive")}</span>}
                    </td>
                    <td className="num">{c.zones_count ?? 0}</td>
                    <td className="mono small">{fmtDateTime(c.last_seen_at)}</td>
                    <td className="num nowrap">
                      <Link className="btn btn-sm btn-primary" to={`/admin/cameras/${c.id}/zones`}>
                        <Icon name="pin" />
                        {t("camera.edit_zones")}
                      </Link>{" "}
                      <button className="btn btn-sm" onClick={() => { setSourceFor(c.id); window.scrollTo({ top: 0, behavior: "smooth" }); }}>
                        <Icon name="video" />
                        {t("source.button")}
                      </button>{" "}
                      <button className="btn btn-sm" onClick={() => { setEditing(c.id); setError(null); setForm({ id: c.id, module: c.module, name: c.name, city: c.city ?? "", address: c.address, lat: c.lat?.toString() ?? "", lon: c.lon?.toString() ?? "" }); }}>
                        <Icon name="edit" />
                      </button>{" "}
                      <button className="btn btn-sm" onClick={() => toggle.mutate(c)}>{c.is_active ? t("common.inactive") : t("common.active")}</button>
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
