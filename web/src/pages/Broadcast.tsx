import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { setLocale } from "../i18n";

/** Страница трансляции по временной ссылке: задняя камера телефона → JPEG-кадры по HTTPS на сервер.
 * Без входа в систему: доступ даёт токен ссылки (после «#», в запрос страницы не попадает). Микрофон не запрашивается. */

type Phase = "loading" | "ready" | "starting" | "live" | "reconnecting" | "stopped" | "denied" | "invalid" | "unsupported";
interface Session { camera: { id: string; name: string; module: string }; expires_at: string; min_interval_ms: number; max_bytes: number; max_side: number; analysis_running: boolean }

const TARGET_INTERVAL_MS = 200;   // до 5 кадров/с; воркер анализирует 5 кадров/с
const MAX_WIDTH = 1280;
const QUALITY = 0.72;
const TOKEN_KEY = "uv_broadcast_token";

function takeToken(): string | null {
  const m = /[#&]t=([A-Za-z0-9_-]{20,128})/.exec(window.location.hash);
  if (m) {
    sessionStorage.setItem(TOKEN_KEY, m[1]);
    history.replaceState(null, "", window.location.pathname);   // токен не остаётся в адресной строке и на снимках экрана
    return m[1];
  }
  return sessionStorage.getItem(TOKEN_KEY);
}

export function BroadcastPage() {
  const { t, i18n } = useTranslation();
  const [token] = useState(takeToken);
  const [phase, setPhase] = useState<Phase>("loading");
  const [session, setSession] = useState<Session | null>(null);
  const [stats, setStats] = useState({ sent: 0, fps: 0, kb: 0, analysis: false, lastOk: 0 });
  const [now, setNow] = useState(Date.now());
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const running = useRef(false);
  const wake = useRef<{ release: () => Promise<void> } | null>(null);

  const auth = { Authorization: `Bearer ${token ?? ""}` };

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!token) { setPhase("invalid"); return; }
    if (!navigator.mediaDevices?.getUserMedia) { setPhase("unsupported"); return; }
    fetch("/api/v1/broadcast/session", { headers: auth })
      .then(async (r) => {
        if (!r.ok) throw new Error(String(r.status));
        setSession(await r.json());
        setPhase("ready");
      })
      .catch(() => setPhase("invalid"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  async function openCamera(): Promise<boolean> {
    try {
      const s = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 15, max: 30 } },
      });
      stream.current = s;
      if (video.current) {
        video.current.srcObject = s;
        await video.current.play().catch(() => undefined);
      }
      return true;
    } catch {
      setPhase("denied");
      return false;
    }
  }

  function closeCamera() {
    stream.current?.getTracks().forEach((tr) => tr.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
  }

  async function grab(canvas: HTMLCanvasElement): Promise<Blob | null> {
    const v = video.current;
    if (!v || !v.videoWidth) return null;
    const scale = Math.min(1, MAX_WIDTH / Math.max(v.videoWidth, v.videoHeight));
    canvas.width = Math.round(v.videoWidth * scale);
    canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext("2d")!.drawImage(v, 0, 0, canvas.width, canvas.height);
    return new Promise((res) => canvas.toBlob(res, "image/jpeg", QUALITY));
  }

  async function loop() {
    const canvas = document.createElement("canvas");
    let backoff = 1000;
    const times: number[] = [];
    while (running.current) {
      const started = performance.now();
      if (!stream.current || stream.current.getVideoTracks().every((tr) => tr.readyState === "ended")) {
        if (!(await openCamera())) { running.current = false; break; }
      }
      const blob = await grab(canvas);
      if (!blob) { await sleep(200); continue; }
      try {
        const r = await fetch("/api/v1/broadcast/frame", { method: "POST", headers: { ...auth, "Content-Type": "image/jpeg" }, body: blob, cache: "no-store" });
        if (r.status === 401 || r.status === 409) { running.current = false; setPhase("invalid"); break; }
        if (r.status === 429) { await sleep(session?.min_interval_ms ?? 150); continue; }
        if (!r.ok) throw new Error(String(r.status));
        const body = await r.json();
        times.push(performance.now());
        while (times.length > 10) times.shift();
        const fps = times.length > 1 ? (times.length - 1) / ((times[times.length - 1] - times[0]) / 1000) : 0;
        setStats((s) => ({ sent: s.sent + 1, fps, kb: Math.round(blob.size / 1024), analysis: !!body.analysis_running, lastOk: Date.now() }));
        setPhase("live");
        backoff = 1000;
      } catch {
        setPhase("reconnecting");   // сеть пропала: камера остаётся включённой, повтор с паузой
        await sleep(backoff);
        backoff = Math.min(backoff * 2, 8000);
        continue;
      }
      const wait = TARGET_INTERVAL_MS - (performance.now() - started);
      if (wait > 0) await sleep(wait);
    }
  }

  async function start() {
    setPhase("starting");
    if (!(await openCamera())) return;
    try { wake.current = await (navigator as unknown as { wakeLock?: { request: (k: string) => Promise<{ release: () => Promise<void> }> } }).wakeLock?.request("screen") ?? null; } catch { wake.current = null; }
    running.current = true;
    void loop();
  }

  function stop() {
    running.current = false;
    closeCamera();
    void wake.current?.release().catch(() => undefined);
    wake.current = null;
    setPhase("stopped");
  }

  // iOS выключает камеру в фоне: при возвращении на страницу продолжаем сами
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "visible" && running.current && !stream.current?.active) void openCamera();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => { document.removeEventListener("visibilitychange", onVis); running.current = false; closeCamera(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const live = phase === "live" || phase === "reconnecting";
  const stale = phase === "live" && stats.lastOk > 0 && now - stats.lastOk > 3000;
  const lang = i18n.language === "kk" ? "kk" : "ru";

  return (
    <div className="broadcast" data-testid="broadcast" data-phase={phase}>
      <header className="broadcast-head">
        <strong>Ulytau Vision · {t("broadcast.title")}</strong>
        <button className="btn btn-sm" onClick={() => setLocale(lang === "kk" ? "ru" : "kk")}>{lang === "kk" ? "РУС" : "ҚАЗ"}</button>
      </header>
      {session && <div className="small">{t("broadcast.camera")}: <strong>{session.camera.name}</strong></div>}
      <div className="broadcast-video">
        <video ref={video} playsInline muted autoPlay />
        {live && <span className={`badge ${phase === "live" && !stale ? "b-live" : "b-detected"}`} style={{ position: "absolute", top: 8, left: 8 }}>
          {phase === "live" && !stale ? "LIVE" : t("broadcast.reconnecting")}</span>}
      </div>
      {phase === "invalid" && <div className="banner banner-error" role="alert">{t("broadcast.invalid")}</div>}
      {phase === "denied" && <div className="banner banner-error" role="alert">{t("broadcast.denied")}</div>}
      {phase === "unsupported" && <div className="banner banner-error" role="alert">{t("broadcast.unsupported")}</div>}
      {session && !live && phase !== "invalid" && (
        <button className="btn btn-primary broadcast-btn" disabled={phase === "starting" || phase === "loading"} onClick={() => void start()}>
          {phase === "starting" ? t("broadcast.starting") : t("broadcast.start")}
        </button>
      )}
      {live && <button className="btn btn-danger broadcast-btn" onClick={stop}>{t("broadcast.stop")}</button>}
      {live && (
        <div className="small mono" role="status" data-testid="broadcast-stats">
          {t("broadcast.stats", { sent: stats.sent, fps: stats.fps.toFixed(1), kb: stats.kb })}
          {" · "}{stats.analysis ? t("broadcast.analysis_on") : t("broadcast.analysis_off")}
        </div>
      )}
      {phase === "stopped" && <div className="banner banner-info">{t("broadcast.stopped")}</div>}
      {session && <ul className="small muted broadcast-tips">
        <li>{t("broadcast.tip_hold")}</li>
        <li>{t("broadcast.tip_screen")}</li>
        <li>{t("broadcast.tip_privacy")}</li>
        <li>{t("broadcast.expires", { at: new Date(session.expires_at).toLocaleString(lang === "kk" ? "kk-KZ" : "ru-RU") })}</li>
      </ul>}
    </div>
  );
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}
