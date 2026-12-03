import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, useErrorText } from "../../components/ui";
import { fmtDateTime } from "../../lib/format";

type Kind = "rtsp" | "hls" | "iphone" | "browser";
const PUSH: Kind[] = ["iphone", "browser"];

interface SourceState {
  source: { kind: Kind; url_masked: string; has_credentials: boolean; updated_at: string | null; updated_by: string | null } | null;
  analysis_running: boolean;
  gateway_running: boolean;
  status: "online" | "degraded" | "offline" | "unknown";
  last_seen_at: string | null;
  fps: number | null;
}

interface Probe { ok: boolean; width?: number; height?: number; codec?: string; fps?: number; first_frame_ms?: number; measured_fps?: number | null; brightness?: number; sharpness?: number; error?: string; checked_at: string }

const STATUS_BADGE = { online: "b-resolved", degraded: "b-detected", offline: "b-fixed", unknown: "b-unread" } as const;

/** Источник прямого эфира камеры: тип и адрес (секрет не возвращается), проверка, кадр, запуск анализа ИИ. */
export function CameraSourcePanel({ cameraId, onClose }: { cameraId: string; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const key = ["camera-source", cameraId];
  const q = useQuery({ queryKey: key, queryFn: () => api<SourceState>(`/cameras/${cameraId}/source`), refetchInterval: 3000, retry: false });
  const [kind, setKind] = useState<Kind | null>(null);
  const [url, setUrl] = useState("");
  const [probe, setProbe] = useState<Probe | null>(null);
  const [frameTs, setFrameTs] = useState(0);
  const [larix, setLarix] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const refresh = () => { void qc.invalidateQueries({ queryKey: key }); void qc.invalidateQueries({ queryKey: ["cameras"] }); };
  const onError = (e: unknown) => setErr(errText(e));
  const save = useMutation({
    mutationFn: () => api(`/cameras/${cameraId}/source`, { method: "PUT", body: { kind: curKind, url: PUSH.includes(curKind) ? null : url } }),
    onSuccess: () => { setUrl(""); setErr(null); setProbe(null); setLarix(null); refresh(); },
    onError,
  });
  const remove = useMutation({
    mutationFn: () => api(`/cameras/${cameraId}/source`, { method: "DELETE" }),
    onSuccess: () => { setErr(null); setProbe(null); setLarix(null); refresh(); },
    onError,
  });
  const test = useMutation({
    mutationFn: () => api<Probe>(`/cameras/${cameraId}/source/test`, { method: "POST" }),
    onSuccess: (r) => { setErr(null); setProbe(r); if (r.ok) setFrameTs(Date.now()); },
    onError,
  });
  const run = useMutation({
    mutationFn: (action: "start" | "stop") => api(`/cameras/${cameraId}/analysis/${action}`, { method: "POST" }),
    onSuccess: () => { setErr(null); refresh(); },
    onError,
  });
  const showLarix = useMutation({
    mutationFn: () => api<{ rtmp_url: string }>(`/cameras/${cameraId}/source/publish`),
    onSuccess: (r) => { setErr(null); setLarix(r.rtmp_url); },
    onError,
  });

  if (q.isLoading) return <div className="card" style={{ marginBottom: 16 }}><Loading /></div>;
  if (q.error) return <div className="card" style={{ marginBottom: 16 }}><div className="card-body"><ErrorBox error={q.error} /><button className="btn" onClick={onClose}>{t("common.cancel")}</button></div></div>;
  const s = q.data!;
  const curKind: Kind = kind ?? s.source?.kind ?? "rtsp";
  const busy = save.isPending || remove.isPending || test.isPending || run.isPending;
  const urlRequired = !PUSH.includes(curKind) && !(s.source && s.source.kind === curKind && !url);

  return (
    <div className="card" style={{ marginBottom: 16 }} data-testid="camera-source">
      <div className="card-head">
        <h2>{t("source.title")}: <span className="mono">{cameraId}</span></h2>
        <div className="row">
          {s.analysis_running && <span className="badge b-live">{t("source.live_badge")}</span>}
          <span className={`badge ${STATUS_BADGE[s.status]}`}>{t(`camera.${s.status}`)}</span>
          <button className="btn btn-sm" onClick={onClose} aria-label={t("common.cancel")}><Icon name="x" /></button>
        </div>
      </div>
      <div className="card-body stack">
        <div className="small muted">{t("source.security")}</div>
        {s.source
          ? <div className="row wrap small">
              <span><strong>{t(`source.kind_${s.source.kind}`)}</strong>{s.source.url_masked && <> · <span className="mono">{s.source.url_masked}</span></>}</span>
              <span className="muted">· {t("source.gateway")}: {s.gateway_running ? t("source.gateway_on") : t("source.gateway_off")}</span>
              <span className="muted">· {s.analysis_running ? t("source.running") : t("source.stopped")}{s.fps ? ` · ${t("source.fps", { fps: s.fps.toFixed(1) })}` : ""}</span>
              <span className="muted">· {t("camera.last_seen")}: {fmtDateTime(s.last_seen_at)}</span>
            </div>
          : <div className="banner banner-info">{t("source.none")}</div>}

        <form className="stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="form-grid">
            <label className="field">
              <span>{t("source.kind")}</span>
              <select className="select" value={curKind} onChange={(e) => { setKind(e.target.value as Kind); setUrl(""); }}>
                {(["browser", "rtsp", "hls", "iphone"] as Kind[]).map((k) => <option key={k} value={k}>{t(`source.kind_${k}`)}</option>)}
              </select>
            </label>
            {!PUSH.includes(curKind) && (
              <label className="field" style={{ gridColumn: "span 2" }}>
                <span>{t("source.url")}{urlRequired ? " *" : ""}</span>
                <input className="input mono" type="password" autoComplete="off" spellCheck={false} required={urlRequired}
                  placeholder={curKind === "rtsp" ? "rtsp://user:password@host:554/stream" : "https://host/path/index.m3u8"}
                  value={url} onChange={(e) => setUrl(e.target.value)} />
                <span className="hint">{s.source && s.source.kind === curKind && s.source.url_masked ? t("source.url_keep", { url: s.source.url_masked }) : t("source.url_hint")}</span>
              </label>
            )}
          </div>
          <div className="row wrap">
            <button className="btn btn-primary" type="submit" disabled={busy || (!PUSH.includes(curKind) && !url)}>{t("source.save")}</button>
            {s.source && <>
              <button className="btn" type="button" disabled={busy} onClick={() => test.mutate()}><Icon name="test" />{test.isPending ? t("source.testing") : t("source.test")}</button>
              {s.analysis_running
                ? <button className="btn" type="button" disabled={busy} onClick={() => run.mutate("stop")}><Icon name="stop" />{t("source.stop")}</button>
                : <button className="btn btn-primary" type="button" disabled={busy} onClick={() => run.mutate("start")}><Icon name="play" />{t("source.start")}</button>}
              <Link className="btn" to={`/admin/cameras/${cameraId}/zones`}><Icon name="pin" />{t("camera.edit_zones")}</Link>
              <button className="btn btn-danger" type="button" disabled={busy}
                onClick={() => { if (window.confirm(t("source.remove_confirm", { id: cameraId }))) remove.mutate(); }}>
                <Icon name="trash" />{t("source.remove")}</button>
            </>}
          </div>
        </form>

        {err && <div className="banner banner-error" role="alert">{err}</div>}
        {probe && (probe.ok
          ? <div className="banner banner-ok" role="status"><Icon name="check" />{t("source.test_ok", { w: probe.width, h: probe.height, codec: probe.codec, fps: probe.fps, ms: probe.first_frame_ms })}</div>
          : <div className="banner banner-error" role="alert"><Icon name="alert" />{t("source.test_fail", { reason: t(`source.reasons.${probe.error}`, { defaultValue: probe.error }) })}</div>)}
        {probe?.ok && probe.brightness != null && (
          <div className="small" data-testid="quality">
            <strong>{t("source.quality")}:</strong>{" "}
            {t("source.q_fps", { v: probe.measured_fps ?? "—" })} · {t("source.q_brightness", { v: probe.brightness })}
            {probe.brightness < 50 ? ` (${t("source.q_dark")})` : probe.brightness > 210 ? ` (${t("source.q_bright")})` : ""} · {t("source.q_sharpness", { v: probe.sharpness })}
            {probe.sharpness! < 30 ? ` (${t("source.q_blurry")})` : ""}
            {(probe.width ?? 0) < 1280 && ` · ${t("source.q_lowres")}`}
            <div className="muted">{t("source.q_note")}</div>
          </div>
        )}
        {frameTs > 0 && (
          <figure className="stack" style={{ margin: 0 }}>
            <figcaption className="small muted">{t("source.frame")} · {fmtDateTime(probe?.checked_at ?? null)}</figcaption>
            <img src={`/api/v1/cameras/${encodeURIComponent(cameraId)}/snapshot?t=${frameTs}`} alt={t("source.frame")}
              style={{ maxWidth: "100%", maxHeight: 360, borderRadius: 8, objectFit: "contain", background: "#000" }} />
          </figure>
        )}

        {s.source?.kind === "browser" && <BrowserLink cameraId={cameraId} />}

        {s.source?.kind === "iphone" && (
          <div className="stack">
            <h3 style={{ margin: 0 }}>{t("source.larix")}</h3>
            <div className="small muted">{t("source.larix_steps")}</div>
            {larix
              ? <div className="stack">
                  <code className="mono small" style={{ wordBreak: "break-all" }}>{larix}</code>
                  <div className="row">
                    <button className="btn btn-sm" type="button" onClick={() => { void navigator.clipboard?.writeText(larix); setCopied(true); setTimeout(() => setCopied(false), 2000); }}>
                      {copied ? t("source.copied") : t("source.copy")}</button>
                  </div>
                  <div className="banner banner-error small">{t("source.larix_note")}</div>
                </div>
              : <button className="btn btn-sm" type="button" disabled={showLarix.isPending} onClick={() => showLarix.mutate()}><Icon name="eye" />{t("source.larix_show")}</button>}
          </div>
        )}
      </div>
    </div>
  );
}

interface BrowserState { links: { expires_at: string }[]; connected: boolean; received: number; last_frame_age_s: number | null; size: [number, number] | null }

/** Временная ссылка для камеры телефона в браузере и состояние приёма кадров. */
function BrowserLink({ cameraId }: { cameraId: string }) {
  const { t } = useTranslation();
  const errText = useErrorText();
  const [ttl, setTtl] = useState(240);
  const [link, setLink] = useState<{ url: string; expires_at: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const st = useQuery({ queryKey: ["browser-status", cameraId], queryFn: () => api<BrowserState>(`/cameras/${cameraId}/browser-status`), refetchInterval: 2000 });
  const create = useMutation({
    mutationFn: () => api<{ url: string; expires_at: string }>(`/cameras/${cameraId}/browser-link`, { method: "POST", body: { ttl_minutes: ttl } }),
    onSuccess: (r) => { setLink(r); setErr(null); void st.refetch(); },
    onError: (e) => setErr(errText(e)),
  });
  const revoke = useMutation({
    mutationFn: () => api(`/cameras/${cameraId}/browser-link`, { method: "DELETE" }),
    onSuccess: () => { setLink(null); void st.refetch(); },
    onError: (e) => setErr(errText(e)),
  });
  const s = st.data;
  return (
    <div className="stack" data-testid="browser-link">
      <h3 style={{ margin: 0 }}>{t("source.browser_title")}</h3>
      <div className="small muted">{t("source.browser_hint")}</div>
      <div className="row wrap">
        <label className="field" style={{ minWidth: 160 }}>
          <span>{t("source.browser_ttl")}</span>
          <select className="select" value={ttl} onChange={(e) => setTtl(Number(e.target.value))}>
            {[[60, "h1"], [240, "h4"], [720, "h12"], [1440, "h24"]].map(([v, k]) => <option key={v} value={v}>{t(`source.${k}`)}</option>)}
          </select>
        </label>
        <button className="btn btn-primary" type="button" disabled={create.isPending} onClick={() => create.mutate()}>{t("source.browser_create")}</button>
        {(s?.links.length ?? 0) > 0 && <button className="btn btn-danger" type="button" disabled={revoke.isPending} onClick={() => revoke.mutate()}>{t("source.browser_revoke")}</button>}
      </div>
      {link && (
        <div className="stack">
          <code className="mono small" style={{ wordBreak: "break-all" }} data-testid="browser-url">{link.url}</code>
          <div className="row">
            <button className="btn btn-sm" type="button" onClick={() => { void navigator.clipboard?.writeText(link.url); setCopied(true); setTimeout(() => setCopied(false), 2000); }}>
              {copied ? t("source.copied") : t("source.copy")}</button>
            <span className="small muted">{t("broadcast.expires", { at: fmtDateTime(link.expires_at) })}</span>
          </div>
          <div className="banner banner-error small">{t("source.browser_link_note")}</div>
        </div>
      )}
      {err && <div className="banner banner-error" role="alert">{err}</div>}
      {s && <div className="small" data-testid="browser-status">
        {t("source.browser_links", { n: s.links.length })} · {t("source.browser_status", { state: s.connected ? t("source.browser_on") : t("source.browser_off"), n: s.received, age: s.last_frame_age_s ?? "—" })}
        {s.size && ` · ${s.size[0]}×${s.size[1]}`}
      </div>}
    </div>
  );
}
