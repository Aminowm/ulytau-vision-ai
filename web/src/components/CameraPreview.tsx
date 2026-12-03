import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import type { Camera, Pt } from "../api/types";
import { fmtDateTime, fmtDuration, fmtKzt, fmtNum } from "../lib/format";
import { pct } from "./Frame";
import { useZoneNames } from "../lib/hooks";

type Origin = "live" | "recorded" | "synthetic";
type Index = {run: string | null; source: "file" | "live" | null; status: string; frames: number[]; origin?: Origin | null};
const ORIGIN_CLS: Record<Origin, string> = {live: "b-live", recorded: "b-recorded", synthetic: "b-synthetic"};
type Visit = {zone_id: string; status: string; still_ms?: number | null; duration_ms?: number | null;
  amount_kzt?: number | null; time_scale?: number; since_detected_ms?: number | null; threshold_ms?: number; fix_ms?: number};
type Track = {track_id: number | null; bbox: [number, number, number, number]; score: number; class_id: number;
  plates: {quad: Pt[]; score: number}[]; plate: string | null; ocr_confidence: number | null; visits: Visit[]};
type Shape = {type: "Polygon"; coordinates: Pt[][]} | {type: "MultiPolygon"; coordinates: Pt[][][]};
type Packet = {run: string; source: "file" | "live"; ms: number; captured_at: string; width: number; height: number;
  jpeg: string; tracks: Track[]; lost: number[]; zones: {id: string; version: number; shape: Shape}[]};

function points(ring: Pt[], frame: Packet) {
  return ring.map(([x,y]) => `${x*frame.width},${y*frame.height}`).join(" ");
}

function Scene({frame, module}: {frame: Packet; module: Camera["module"]}) {
  const { t } = useTranslation();
  return <svg viewBox={`0 0 ${frame.width} ${frame.height}`} className="cv-scene"
    role="img" aria-label={t("preview.processed")} data-ms={frame.ms} data-run={frame.run}>
    <image width={frame.width} height={frame.height} href={`data:image/jpeg;base64,${frame.jpeg}`}/>
    {frame.zones.map(z => <g key={z.id + z.version} className={module === "yellow" ? "cv-yellow" : "cv-parking"}>
      {(z.shape.type === "Polygon" ? [z.shape.coordinates] : z.shape.coordinates).map((poly,i) =>
        <path key={i} d={poly.map(r => "M" + points(r,frame) + "Z").join(" ")} fillRule="evenodd"/>)}
    </g>)}
    {frame.tracks.map((track,i) => {
      const [l,top,r,b] = track.bbox;
      const x = l * frame.width, y = top * frame.height;
      return <g key={i}>
        <rect className="cv-box" x={x} y={y} width={(r-l)*frame.width} height={(b-top)*frame.height}/>
        <text className="cv-label" x={x} y={Math.max(16,y-3)}>{track.track_id !== null ? "#" + track.track_id + " · " : ""}{pct(track.score)}</text>
        {track.plates.map((p,j) => <g key={j}><polygon className="cv-plate" points={points(p.quad,frame)}/>
          <text className="cv-label" x={p.quad[0][0]*frame.width} y={p.quad[0][1]*frame.height}>LPD {pct(p.score)}</text></g>)}
      </g>;
    })}
  </svg>;
}

function ReferenceFrame({cam}: {cam: Camera}) {
  const {t} = useTranslation();
  const [missing,setMissing] = useState(false);
  return <div className="cam-thumb">
    {!missing && <img src={`/api/v1/cameras/${encodeURIComponent(cam.id)}/snapshot`}
      alt={t("preview.reference")} onError={() => setMissing(true)}/>}
    <span className="osd"><span className="osd-tag">{t("preview.no_signal")}
      {!missing && " · " + t("preview.reference")}</span></span>
  </div>;
}

/** Строка состояния: у записи — ход обработки, а не связь камеры (после конца файла воркер штатно
 * завершается, и «нет связи» вводило в заблуждение); у потока и без прогона — статус камеры. */
export function sourceStatus(cam: Camera, info: Index | undefined, t: (k: string) => string): {text: string; cls: string} {
  if (info?.source === "file" && info.run) {
    if (info.status === "processing" || info.status === "starting") return {text: t("preview.file_processing"), cls: "b-info"};
    if (info.status === "complete") return {text: t("preview.file_complete"), cls: "b-resolved"};
    return {text: t("preview.file_stopped"), cls: "b-detected"};
  }
  const cls = {online: "b-resolved", degraded: "b-detected", offline: "b-fixed", unknown: "b-unread"}[cam.status];
  return {text: t(`camera.${cam.status}`), cls};
}

export function CameraPreview({cam}: {cam: Camera}) {
  const {t} = useTranslation();
  const zoneName = useZoneNames(cam.id);
  const path = "/cameras/" + encodeURIComponent(cam.id) + "/preview";
  const index = useQuery({queryKey:["preview-index", cam.id], queryFn:() => api<Index>(path),
    retry:false, refetchInterval:q => q.state.data?.status === "processing" ? 500 : 1500});
  const info = index.isError ? undefined : index.data;
  const [position,setPosition] = useState(0);
  const [playing,setPlaying] = useState(false);
  const [packet,setPacket] = useState<Packet | null>(null);
  const [failed,setFailed] = useState(false);
  const run = info?.run;
  const replay = info?.source === "file" && info.status === "complete";
  const times = info?.frames ?? [];
  const pos = replay ? Math.min(position, times.length-1) : times.length-1;
  const ms = times[pos];
  useEffect(() => {setPosition(0); setPlaying(false);}, [run]);
  const retryAt = failed ? index.dataUpdatedAt : 0;
  useEffect(() => {
    let active = true;
    if (run && ms !== undefined) {
      api<Packet>(`${path}/${run}/${ms}`).then(async p => {
        const img = new Image();
        img.src = "data:image/jpeg;base64," + p.jpeg;
        await img.decode();
        if (active && p.run === run && p.ms === ms) {setPacket(p); setFailed(false);}
      }).catch(() => {if (active) {setPacket(null); setFailed(true);}});
    } else setPacket(null);
    return () => {active = false;};
  }, [run,ms,path,retryAt]);
  const frame = !failed && info && info.status !== "no_signal" && packet?.run === run ? packet : null;
  const next = times[pos+1];
  useEffect(() => {
    if (!playing || !replay || !frame || frame.ms !== ms) return;
    if (next === undefined) {setPlaying(false); return;}
    const timer = window.setTimeout(() => setPosition(pos+1), next-ms);
    return () => window.clearTimeout(timer);
  }, [playing,replay,frame,ms,pos,next]);
  return <div className="cam-tile">
    {frame ? <Scene frame={frame} module={cam.module}/> : info?.run === null
      ? <ReferenceFrame cam={cam}/> : <div className="cam-thumb">{t("preview.no_signal")}</div>}
    <div className="cam-meta">
      <strong>{cam.name}</strong>
      <div className="small muted row" style={{gap: 6}}>
        {info?.origin && info.run && !(info.origin === "live" && cam.status !== "online") && <span className={`badge ${ORIGIN_CLS[info.origin]}`} data-testid="origin" title={t(`preview.origin_${info.origin}_hint`)}>{t(`preview.origin_${info.origin}`)}</span>}
        {(cam.city || cam.address) && <span>{[cam.city, cam.address].filter(Boolean).join(" · ")}</span>}
        <span className={`badge ${sourceStatus(cam, info, t).cls}`} data-testid="source-status">{sourceStatus(cam, info, t).text}</span>
        {cam.status === "online" && typeof cam.health?.fps === "number" && <span className="mono">{fmtNum(cam.health.fps,1)} fps</span>}
      </div>
      {frame && <>
        <div className="small mono">{t(frame.source === "file" ? "preview.file" : "preview.live")} · {fmtDateTime(frame.captured_at)} · {fmtNum(frame.ms/1000,3)} {t("time.s")}</div>
        {frame.source === "live" && <Freshness at={frame.captured_at}/>}
        {replay && <div className="row">
          <button className="btn btn-sm" onClick={() => {
            if (!playing && pos === times.length-1) setPosition(0);
            setPlaying(!playing);
          }}>{t(playing ? "preview.pause" : "preview.play")}</button>
          <input aria-label={t("preview.seek")} type="range" min={0} max={Math.max(0,times.length-1)} value={pos}
            onChange={e => {setPlaying(false); setPosition(Number(e.target.value));}}/>
        </div>}
        {frame.tracks.filter(s=>s.track_id !== null).map(s=><div className="small cv-track" key={s.track_id}>
          <b>#{s.track_id}</b> · YOLOX {pct(s.score)} · {s.plate ?? t("plate.unreadable")}
          {s.ocr_confidence !== null && ` · OCR ${pct(s.ocr_confidence)}`}
          {s.visits.map(v=><div key={v.zone_id}>{t("preview."+v.status)} · {zoneName(v.zone_id)}
            {v.still_ms != null && ` · ${t("preview.still")} ${fmtDuration(v.still_ms,t)}`}
            {v.status === "in_zone" && v.still_ms != null && v.threshold_ms != null && ` · ${t("preview.to_detect")} ${fmtDuration(Math.max(0, v.threshold_ms - v.still_ms),t)}`}
            {v.status === "detected" && v.since_detected_ms != null && v.fix_ms != null && <strong className="cure-timer"> · {t("preview.cure_left")} {fmtDuration(Math.max(0, v.fix_ms - v.since_detected_ms),t)}</strong>}
            {v.duration_ms != null && ` · ${fmtDuration(v.duration_ms,t)}`}
            {v.amount_kzt != null && ` · ${t(v.status === "closed" ? "parking.amount" : "preview.estimate")} ${fmtKzt(v.amount_kzt)}`}
            {(v.time_scale ?? 1)>1 && ` · ×${v.time_scale}`}</div>)}
        </div>)}
        {frame.lost.length>0 && <div className="small muted">{t("preview.lost")} · {frame.lost.map(id=>"#"+id).join(", ")}</div>}
      </>}
    </div>
  </div>;
}

/** Свежесть кадра прямого эфира: сколько секунд назад снят последний обработанный кадр. */
function Freshness({at}: {at: string}) {
  const {t} = useTranslation();
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const id = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(id); }, []);
  const age = Math.max(0, Math.round((now - new Date(at).getTime())/1000));
  const cls = age <= 5 ? "b-resolved" : age <= 30 ? "b-detected" : "b-fixed";
  return <div><span className={`badge ${cls}`} data-testid="freshness" style={{display: "inline-flex"}}>{t("preview.fresh", {s: age})}</span></div>;
}
