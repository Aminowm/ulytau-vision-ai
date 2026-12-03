// Панель показа (M19): ведущий запускает только разрешённые сервером сценарии своего стенда.
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import type { Camera } from "../api/types";
import { CameraPreview } from "../components/CameraPreview";
import { Icon } from "../components/Icon";
import { ErrorBox, Loading, PageHead } from "../components/ui";
import { fmtDateTime } from "../lib/format";
import { useAuth } from "../lib/auth";
import { enabledModules, PRODUCT } from "../lib/mode";
import { Link } from "react-router-dom";

type Kind = "live" | "video" | "synthetic";
type Scenario = {
  id: string; kind: Kind; camera: string; title: Record<string, string>; note: Record<string, string>;
  camera_status: Camera["status"] | null; fps: number | null; last_seen_at: string | null;
  position_ms: number | null; duration_ms: number | null; stream: string | null; uploaded?: boolean;
};
type Phase = "idle" | "starting" | "running" | "stopping" | "finished" | "stopped" | "failed" | "running_external";
type DemoState = {
  module: string; mail: "blocked"; scenarios: Scenario[];
  state: { phase: Phase; scenario: string | null; started_at: string | null; by: string | null; error: string | null; busy_camera: string | null };
};

const rid = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`).slice(0, 64);
const BUSY: Phase[] = ["starting", "stopping"];
const ACTIVE: Phase[] = ["starting", "running", "stopping", "running_external"];

function KindBadge({ kind }: { kind: Kind }) {
  const { t } = useTranslation();
  return <span className={`badge demo-kind demo-${kind}`}>{kind === "live" && <i className="demo-dot" />}{t(`demo.kind.${kind}`)}</span>;
}

async function apiPart(id: string, offset: number, chunk: Blob, attempt = 0): Promise<{ size: number }> {
  try {
    return await api<{ size: number }>("/demo/uploads/parts", { method: "POST", raw: chunk,
      headers: { "Content-Type": "application/octet-stream", "X-Upload-Id": id, "X-Offset": String(offset) } });
  } catch (e) {
    if (attempt >= 3) throw e;
    await new Promise((r) => setTimeout(r, 1500 * (attempt + 1)));   // обрыв связи: повтор той же части
    return apiPart(id, offset, chunk, attempt + 1);
  }
}

/** Загрузка собственной записи (резервная демонстрация): обрабатывается ИИ с меткой «ЗАПИСЬ», письма не отправляются. */
function Upload({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation();
  const mods = enabledModules();
  const [module, setModule] = useState(mods[0]);
  const [title, setTitle] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [progress, setProgress] = useState(0);
  async function send() {
    if (!file) return;
    setBusy(true); setErr(null); setProgress(0);
    try {
      // частями по 16 МБ: прокси перед сервером (временный HTTPS-туннель) не пропускает большие запросы целиком
      const id = (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, "");
      const PART = 16 * 1024 * 1024;
      let off = 0;
      while (off < file.size) {
        const chunk = file.slice(off, Math.min(off + PART, file.size));
        const r = await apiPart(id, off, chunk);
        off = r.size;
        setProgress(Math.round((off / file.size) * 100));
      }
      await api("/demo/uploads/complete", { method: "POST", body: { upload_id: id, module, title, filename: file.name } });
      setFile(null); setTitle(""); onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="card" data-testid="demo-upload"><div className="card-body stack">
      <h3 style={{ margin: 0 }}>{t("demo.upload_title")}</h3>
      <div className="small muted">{t("demo.upload_hint")}</div>
      <div className="row wrap">
        {mods.length > 1 && <select className="select" value={module} onChange={(e) => setModule(e.target.value as typeof module)}>
          {mods.map((m) => <option key={m} value={m}>{PRODUCT[m]}</option>)}</select>}
        <input className="input" style={{ flex: 1, minWidth: 180 }} placeholder={t("demo.upload_name")} value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} />
        <input type="file" accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.m4v,.webm,.mkv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="demo-upload-file" />
        <button className="btn btn-primary" disabled={!file || busy} onClick={() => void send()}>{busy ? `${t("demo.uploading")} ${progress}%` : t("demo.upload")}</button>
      </div>
      {err != null && <ErrorBox error={err} />}
    </div></div>
  );
}

function mmss(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function DemoPage() {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [fails, setFails] = useState(0);
  const [back, setBack] = useState(false);
  const wasDown = useRef(false);
  const q = useQuery({
    queryKey: ["demo"],
    queryFn: () => api<DemoState>("/demo"),
    refetchInterval: 2000,                 // и при ошибке: опрос продолжается — интерфейс восстанавливается сам
    refetchIntervalInBackground: true,
    retry: false,
    networkMode: "always",                 // без сети у браузера — ошибка и баннер «Нет связи», а не застывшее «связь есть»
  });
  useEffect(() => {
    if (q.isError) { setFails(n => n + 1); wasDown.current = true; }
    else if (q.isSuccess && wasDown.current) { wasDown.current = false; setFails(0); setBack(true); setTimeout(() => setBack(false), 4000); }
  }, [q.errorUpdatedAt, q.dataUpdatedAt]); // eslint-disable-line react-hooks/exhaustive-deps

  const { can } = useAuth();
  const del = useMutation({
    mutationFn: (sid: string) => api(`/demo/uploads/${sid}`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["demo"] }),
  });
  const act = useMutation({
    mutationFn: (v: { action: "start" | "stop" | "restart"; scenario_id?: string }) =>
      api(`/demo/${v.action}`, { method: "POST", body: { scenario_id: v.scenario_id, request_id: rid() } }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["demo"] }),
  });

  const d = q.data;
  const st = d?.state;
  const loc = i18n.language.startsWith("kk") ? "kk" : "ru";
  const title = (s: Scenario) => s.title[loc] || s.title.ru || s.id;
  const current = d?.scenarios.find(s => s.id === st?.scenario) ?? null;
  const active = !!st && ACTIVE.includes(st.phase);
  const locked = act.isPending || (!!st && BUSY.includes(st.phase)) || q.isError;
  const camQ = useQuery({
    queryKey: ["camera", current?.camera ?? d?.scenarios[0]?.camera],
    queryFn: () => api<Camera>(`/cameras/${current?.camera ?? d?.scenarios[0]?.camera}`),
    enabled: !!(current?.camera ?? d?.scenarios[0]?.camera),
    refetchInterval: 5000,
  });

  if (!d && q.isLoading) return <Loading />;
  const progress = current && current.kind !== "live" && current.duration_ms && current.position_ms != null
    ? Math.min(100, (current.position_ms / current.duration_ms) * 100) : null;

  return (
    <div className="demo-page">
      <PageHead eyebrow={t("demo.eyebrow")} title={t("demo.title")} sub={t("demo.sub")} />

      {q.isError
        ? <div className="banner banner-error" role="alert" aria-live="assertive"><Icon name="alert" /><span>{t("demo.conn_lost", { n: fails })}</span></div>
        : back
          ? <div className="banner banner-ok" role="status"><Icon name="check" /><span>{t("demo.conn_back")}</span></div>
          : <div className="demo-conn" role="status"><i className="demo-dot ok" />{t("demo.conn_ok", { t: new Date(q.dataUpdatedAt).toLocaleTimeString(loc === "kk" ? "kk-KZ" : "ru-RU") })}</div>}
      <div className="banner banner-info" role="note"><Icon name="mail" /><span>{t("demo.mail_blocked")}</span></div>
      {act.isError && <ErrorBox error={act.error} />}

      {d && (
        <div className="demo-grid">
          <section className="card demo-now" aria-labelledby="demo-now-h">
            <div className="demo-now-head">
              <h2 id="demo-now-h">{t("demo.now")}</h2>
              <span className={`badge demo-phase ph-${st!.phase}`} data-testid="demo-phase">{t(`demo.phase.${st!.phase}`)}</span>
            </div>
            {current ? (
              <>
                <div className="demo-now-title"><KindBadge kind={current.kind} /><strong>{title(current)}</strong></div>
                <dl className="demo-stats">
                  <div><dt>{t("demo.ai")}</dt><dd><i className={`demo-dot ${current.camera_status === "online" ? "ok" : "off"}`} />{t(`demo.cam.${current.camera_status ?? "unknown"}`)}</dd></div>
                  <div><dt>{t("demo.fps")}</dt><dd data-testid="demo-fps">{current.fps != null && active ? current.fps.toFixed(1) : "—"}</dd></div>
                  <div><dt>{t("demo.started")}</dt><dd>{st!.started_at ? fmtDateTime(st!.started_at) : "—"}</dd></div>
                  <div><dt>{t("demo.by")}</dt><dd>{st!.by ?? "—"}</dd></div>
                </dl>
                <div className="demo-progress">
                  <div className="demo-progress-label"><span>{t("demo.progress")}</span>
                    <span>{current.kind === "live" ? t("demo.live_progress")
                      : progress != null ? `${mmss(current.position_ms!)} / ${mmss(current.duration_ms!)}` : "—"}</span></div>
                  <div className={`demo-bar ${current.kind === "live" ? "live" : ""}`} role="progressbar" aria-valuemin={0} aria-valuemax={100}
                    aria-valuenow={progress != null ? Math.round(progress) : undefined}>
                    <span style={{ width: current.kind === "live" ? "100%" : `${progress ?? (st!.phase === "finished" ? 100 : 0)}%` }} />
                  </div>
                </div>
                <div className="demo-actions">
                  <button className="btn btn-danger" disabled={locked || !active}
                    onClick={() => window.confirm(t("demo.confirm_stop")) && act.mutate({ action: "stop" })}>
                    <Icon name="stop" />{t("demo.stop")}</button>
                  <button className="btn" disabled={locked} onClick={() => act.mutate({ action: "restart", scenario_id: current.id })}>
                    <Icon name="refresh" />{t("demo.restart")}</button>
                </div>
              </>
            ) : <p className="muted">{t(`demo.phase.idle`)}</p>}
          </section>

          <section className="card demo-preview" aria-label={t("demo.preview")}>
            {camQ.data ? <CameraPreview cam={camQ.data} /> : <Loading />}
          </section>

          <section className="demo-list" aria-labelledby="demo-list-h">
            <h2 id="demo-list-h">{t("demo.scenarios")}</h2>
            {can("admin") && <Upload onDone={() => void qc.invalidateQueries({ queryKey: ["demo"] })} />}
            {d.scenarios.length === 0 && <p className="muted">{t("demo.no_scenarios")}</p>}
            {active && <p className="muted">{t("demo.busy_other")}</p>}
            {d.scenarios.map(s => {
              const isCur = s.id === st!.scenario && active;
              return (
                <article key={s.id} className={`card demo-sc ${isCur ? "is-current" : ""}`} data-testid={`demo-sc-${s.id}`}>
                  <div className="demo-sc-main">
                    <KindBadge kind={s.kind} />
                    <strong>{title(s)}</strong>
                    <span className="muted">{s.note[loc] || t(`demo.kind_hint.${s.kind}`)}</span>
                  </div>
                  <div className="row">
                    <button className="btn btn-primary" disabled={locked || active}
                      onClick={() => act.mutate({ action: "start", scenario_id: s.id })}>
                      <Icon name="play" />{t("demo.start")}</button>
                    {s.uploaded && can("admin") && <>
                      <Link className="btn btn-sm" to={`/admin/cameras/${s.camera}/zones`}>{t("connect.edit_zone")}</Link>
                      <button className="btn btn-sm btn-danger" disabled={isCur || del.isPending}
                        onClick={() => window.confirm(t("demo.upload_delete_confirm")) && del.mutate(s.id)}>{t("demo.upload_delete")}</button>
                    </>}
                  </div>
                </article>
              );
            })}
          </section>
        </div>
      )}
    </div>
  );
}
