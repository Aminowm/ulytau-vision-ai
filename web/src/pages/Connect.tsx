import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import qrcode from "qrcode-generator";
import { api } from "../api/client";
import type { Camera, Module } from "../api/types";
import { PageHead, useErrorText } from "../components/ui";
import { fmtDateTime } from "../lib/format";
import { enabledModules, PRODUCT } from "../lib/mode";

/** Подключение камеры телефона в один шаг: камера → источник «браузер» → зона → анализ ИИ → ссылка и QR-код. */

interface SourceState { source: { kind: string } | null; analysis_running: boolean; status: string; fps: number | null }
interface BrowserState { connected: boolean; received: number; last_frame_age_s: number | null }

function Qr({ text }: { text: string }) {
  const svg = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    return q.createSvgTag({ cellSize: 6, margin: 2, scalable: true });
  }, [text]);
  return <div className="qr" data-testid="connect-qr" role="img" aria-label="QR" dangerouslySetInnerHTML={{ __html: svg }} />;
}

export function ConnectPage() {
  const { t } = useTranslation();
  const errText = useErrorText();
  const [params] = useSearchParams();
  const mods = enabledModules();
  const [module, setModule] = useState<Module>(mods[0]);
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras") });
  const own = (cams.data?.items ?? []).filter((c) => c.module === module && !c.demo && c.is_active);
  const [camId, setCamId] = useState<string>(params.get("camera") ?? "");
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [link, setLink] = useState<{ url: string; expires_at: string; camera: string } | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!camId && own.length) setCamId(own[0].id);
  }, [own.length]); // eslint-disable-line react-hooks/exhaustive-deps

  async function connect() {
    setBusy(true);
    setErr(null);
    try {
      let cam = own.find((c) => c.id === camId);
      if (!cam) {
        const id = `cam-${module[0]}-${Math.random().toString(16).slice(2, 8)}`;
        cam = await api<Camera>("/cameras", { method: "POST", body: { id, module, name: name.trim() || t("connect.default_name"), city: city.trim(), address: address.trim() } });
      }
      const src = await api<SourceState>(`/cameras/${cam.id}/source`);
      if (src.source?.kind !== "browser") await api(`/cameras/${cam.id}/source`, { method: "PUT", body: { kind: "browser", url: null } });
      if (!src.analysis_running) await api(`/cameras/${cam.id}/analysis/start`, { method: "POST" });
      const r = await api<{ url: string; expires_at: string }>(`/cameras/${cam.id}/browser-link`, { method: "POST", body: { ttl_minutes: 240 } });
      setLink({ ...r, camera: cam.id });
      setCamId(cam.id);
      void cams.refetch();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => { if (link) { const id = window.setInterval(() => void cams.refetch(), 5000); return () => window.clearInterval(id); } }, [link]); // eslint-disable-line react-hooks/exhaustive-deps
  const st = useQuery({
    queryKey: ["connect-status", link?.camera],
    enabled: !!link,
    refetchInterval: 2000,
    queryFn: async () => {
      const [b, s] = await Promise.all([
        api<BrowserState>(`/cameras/${link!.camera}/browser-status`),
        api<SourceState>(`/cameras/${link!.camera}/source`),
      ]);
      return { b, s };
    },
  });
  const receiving = !!st.data?.b.connected;
  const analysing = receiving && st.data?.s.status === "online" && (st.data?.s.fps ?? 0) > 0;
  const zoneMissing = !!link && (cams.data?.items.find((c) => c.id === link.camera)?.zones_count ?? 0) === 0;

  return (
    <>
      <PageHead title={t("connect.title")} sub={t("connect.sub")} />
      <div className="grid grid-2">
        <div className="card">
          <div className="card-body stack">
            {mods.length > 1 && (
              <label className="field">
                <span>{t("connect.module")}</span>
                <select className="select" value={module} onChange={(e) => { setModule(e.target.value as Module); setCamId(""); setLink(null); }}>
                  {mods.map((m) => <option key={m} value={m}>{PRODUCT[m]}</option>)}
                </select>
              </label>
            )}
            <label className="field">
              <span>{t("connect.camera")}</span>
              <select className="select" value={camId} onChange={(e) => { setCamId(e.target.value); setLink(null); }} data-testid="connect-camera">
                {own.map((c) => <option key={c.id} value={c.id}>{c.name}{c.city ? ` · ${c.city}` : ""}</option>)}
                <option value="">{t("connect.new_camera")}</option>
              </select>
            </label>
            {!own.some((c) => c.id === camId) && (
              <>
                <label className="field"><span>{t("connect.name")}</span>
                  <input className="input" value={name} placeholder={t("connect.default_name")} onChange={(e) => setName(e.target.value)} maxLength={128} /></label>
                <div className="row wrap">
                  <label className="field" style={{ flex: 1 }}><span>{t("connect.city")}</span>
                    <input className="input" value={city} onChange={(e) => setCity(e.target.value)} maxLength={64} /></label>
                  <label className="field" style={{ flex: 2 }}><span>{t("connect.address")}</span>
                    <input className="input" value={address} onChange={(e) => setAddress(e.target.value)} maxLength={255} /></label>
                </div>
              </>
            )}
            <button className="btn btn-primary broadcast-btn" disabled={busy} onClick={() => void connect()} data-testid="connect-go">
              {busy ? t("connect.preparing") : link ? t("connect.again") : t("connect.go")}
            </button>
            {err && <div className="banner banner-error" role="alert">{err}</div>}
            <ol className="small muted" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
              <li>{t("connect.step1")}</li>
              <li>{t("connect.step2")}</li>
              <li>{t("connect.step3")}</li>
              <li>{t("connect.step4")}</li>
            </ol>
          </div>
        </div>
        <div className="card">
          <div className="card-body stack" style={{ alignItems: "center", textAlign: "center" }}>
            {!link && <div className="muted" style={{ padding: 40 }}>{t("connect.qr_placeholder")}</div>}
            {link && (
              <>
                <Qr text={link.url} />
                <div className="small muted">{t("connect.scan")}</div>
                <code className="mono small" style={{ wordBreak: "break-all" }} data-testid="connect-url">{link.url}</code>
                <div className="row">
                  <button className="btn btn-sm" type="button" onClick={() => { void navigator.clipboard?.writeText(link.url); setCopied(true); setTimeout(() => setCopied(false), 2000); }}>
                    {copied ? t("source.copied") : t("source.copy")}</button>
                  <span className="small muted">{t("broadcast.expires", { at: fmtDateTime(link.expires_at) })}</span>
                </div>
                <div className={`banner ${analysing ? "banner-ok" : receiving ? "banner-info" : "banner-info"}`} role="status" data-testid="connect-status" style={{ width: "100%" }}>
                  {analysing ? t("connect.st_analysing", { fps: (st.data?.s.fps ?? 0).toFixed(1) }) : receiving ? t("connect.st_receiving") : t("connect.st_waiting")}
                </div>
                {zoneMissing && <div className="banner banner-error" data-testid="connect-zone-missing" style={{ width: "100%" }}>
                  {t("zone_gate.text")} <Link to={`/admin/cameras/${link.camera}/zones`}>{t("zone_gate.action")}</Link></div>}
                {receiving && <Link className="btn btn-primary" to="/">{t("connect.open_monitor")}</Link>}
                <div className="small muted">{t("source.browser_link_note")}</div>
                <Link className="small" to={`/admin/cameras/${link.camera}/zones`}>{t("connect.edit_zone")}</Link>
              </>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
