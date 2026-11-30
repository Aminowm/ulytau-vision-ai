// Редактор зон (Y1, P1): линия с полосой или полигон прямо на кадре камеры; несколько зон на камеру;
// добавление, правка (перетаскивание вершин), удаление; версии с If-Match.
import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../../api/client";
import type { Camera, Pt, Zone } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, PageHead, useErrorText } from "../../components/ui";
import { lineToPolygon, toPoints } from "../../lib/geometry";

interface Draft {
  id: string | null;
  version: number | null;
  name: string;
  address: string;
  kind: "line" | "polygon";
  points: Pt[];
  line_width: number;
  line_side: "left" | "right" | "both";
  is_active: boolean;
  closed: boolean;
}

const PALETTE = ["#f2b705", "#4d8df0", "#22b38a", "#ee7fac", "#9887ef", "#f47230"];

function emptyDraft(module: "yellow" | "parking"): Draft {
  return {
    id: null,
    version: null,
    name: "",
    address: "",
    kind: module === "yellow" ? "line" : "polygon",
    points: [],
    line_width: 0.06,
    line_side: "left",
    is_active: true,
    closed: false,
  };
}

function fromZone(z: Zone): Draft {
  return {
    id: z.id,
    version: z.version,
    name: z.name,
    address: z.address,
    kind: z.kind,
    points: z.points.map((p) => [p[0], p[1]] as Pt),
    line_width: z.line_width ?? 0.06,
    line_side: z.line_side ?? "left",
    is_active: z.is_active,
    closed: true,
  };
}

export function ZoneEditorPage() {
  const { id: cameraId = "" } = useParams();
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const cam = useQuery({ queryKey: ["camera", cameraId], queryFn: () => api<Camera>(`/cameras/${cameraId}`) });
  const zones = useQuery({ queryKey: ["zones", cameraId], queryFn: () => api<{ items: Zone[] }>(`/cameras/${cameraId}/zones`) });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [aspect, setAspect] = useState(16 / 9);
  const [snapOk, setSnapOk] = useState(true);
  const [snapVer, setSnapVer] = useState(0);
  const [msg, setMsg] = useState<{ kind: "ok" | "error" | "warn"; text: string } | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<number | null>(null);
  const module = cam.data?.module ?? "yellow";

  // Выбор другой зоны пользователем сбрасывает сообщение; сохранение — нет (id новой зоны меняется с null).
  const select = (d: Draft | null) => {
    setMsg(null);
    setDraft(d);
  };

  const preview: Pt[] = useMemo(() => {
    if (!draft) return [];
    if (draft.kind === "line") return lineToPolygon(draft.points, draft.line_width, draft.line_side, aspect);
    return draft.points.length >= 3 ? draft.points : [];
  }, [draft, aspect]);

  const save = useMutation({
    mutationFn: async (d: Draft) => {
      const body = {
        name: d.name.trim(),
        address: d.address.trim(),
        kind: d.kind,
        points: d.points,
        line_width: d.kind === "line" ? d.line_width : null,
        line_side: d.kind === "line" ? d.line_side : null,
        frame_aspect: aspect,
        is_active: d.is_active,
      };
      if (d.id) return api<Zone>(`/zones/${d.id}`, { method: "PUT", body, headers: { "If-Match": String(d.version) } });
      return api<Zone>(`/cameras/${cameraId}/zones`, { method: "POST", body });
    },
    onSuccess: (z) => {
      setDraft(fromZone(z));
      setMsg({ kind: "ok", text: `${t("common.saved")} · ${t("common.version", { v: z.version })}` });
      void qc.invalidateQueries({ queryKey: ["zones", cameraId] });
      void qc.invalidateQueries({ queryKey: ["cameras"] });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "zone_overlap") {
        const name = (e.details as { name?: string })?.name ?? "";
        setMsg({ kind: "error", text: t("zone.overlap", { name }) });
      } else if (e instanceof ApiError && e.code === "version_conflict") {
        const current = (e.details as { current?: Zone })?.current;
        if (current) setDraft(fromZone(current));
        setMsg({ kind: "warn", text: t("zone.conflict") });
        void qc.invalidateQueries({ queryKey: ["zones", cameraId] });
      } else setMsg({ kind: "error", text: errText(e) });
    },
  });

  const remove = useMutation({
    mutationFn: (d: Draft) => api(`/zones/${d.id}`, { method: "DELETE", headers: { "If-Match": String(d.version) } }),
    onSuccess: () => {
      setDraft(null);
      setMsg({ kind: "ok", text: t("zone.deleted_note") });
      void qc.invalidateQueries({ queryKey: ["zones", cameraId] });
    },
    onError: (e) => setMsg({ kind: "error", text: errText(e) }),
  });

  const upload = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return api(`/cameras/${cameraId}/snapshot`, { method: "POST", form: fd });
    },
    onSuccess: () => {
      setSnapOk(true);
      setSnapVer((v) => v + 1);
    },
    onError: (e) => setMsg({ kind: "error", text: errText(e) }),
  });

  function toNorm(e: React.PointerEvent | React.MouseEvent): Pt {
    const r = svgRef.current!.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    return [Math.round(x * 10000) / 10000, Math.round(y * 10000) / 10000];
  }

  function onStageClick(e: React.MouseEvent) {
    if (!draft || draft.closed || drag.current !== null) return;
    const p = toNorm(e);
    if (draft.kind === "polygon" && draft.points.length >= 3) {
      const [fx, fy] = draft.points[0];
      const r = svgRef.current!.getBoundingClientRect();
      if (Math.hypot((p[0] - fx) * r.width, (p[1] - fy) * r.height) < 12) {
        setDraft({ ...draft, closed: true });
        return;
      }
    }
    setDraft({ ...draft, points: [...draft.points, p] });
  }

  function onDouble() {
    if (draft && !draft.closed && draft.points.length >= (draft.kind === "line" ? 2 : 3)) setDraft({ ...draft, closed: true });
  }

  if (cam.isLoading) return <Loading />;
  if (cam.error || !cam.data) return <ErrorBox error={cam.error} />;
  const others = (zones.data?.items ?? []).filter((z) => z.id !== draft?.id);
  const zoneColor = (zid: string) => PALETTE[(zones.data?.items.findIndex((z) => z.id === zid) ?? 0) % PALETTE.length];
  const editColor = module === "yellow" ? "#f2b705" : "#4d8df0";
  const canSave = !!draft && draft.name.trim() && draft.points.length >= (draft.kind === "line" ? 2 : 3) && preview.length >= 3;

  return (
    <>
      <div style={{ marginBottom: 10 }}>
        <Link to="/admin/cameras" className="small">
          <Icon name="arrowLeft" size={14} /> {t("nav.cameras")}
        </Link>
      </div>
      <PageHead
        title={`${t("zone.editor")} · ${cam.data.name}`}
        sub={`${cam.data.module === "yellow" ? "Yellow Line Guard" : "Smart Parking"} · ${cam.data.address || cam.data.id}. ${t("zone.frame_note")}`}
        actions={
          <label className="btn">
            <Icon name="upload" />
            {t("camera.upload_snapshot")}
            <input type="file" accept="image/jpeg,image/png" hidden onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
          </label>
        }
      />
      <div className="grid grid-main-side">
        <div className="card">
          <div className="card-body">
            <div className="zone-stage">
              {snapOk ? (
                <img
                  key={snapVer}
                  src={`/api/v1/cameras/${cameraId}/snapshot?v=${snapVer}`}
                  alt={t("camera.snapshot")}
                  draggable={false}
                  onLoad={(e) => {
                    const im = e.currentTarget;
                    if (im.naturalWidth && im.naturalHeight) setAspect(im.naturalWidth / im.naturalHeight);
                  }}
                  onError={() => setSnapOk(false)}
                />
              ) : (
                <div className="placeholder">
                  <div>
                    <Icon name="camera" size={32} />
                    <div style={{ fontWeight: 600, marginTop: 6 }}>{t("camera.no_snapshot")}</div>
                    <div className="small" style={{ maxWidth: 420 }}>{t("camera.snapshot_hint")}</div>
                  </div>
                </div>
              )}
              <svg
                ref={svgRef}
                viewBox="0 0 1 1"
                preserveAspectRatio="none"
                onClick={onStageClick}
                onDoubleClick={onDouble}
                onPointerMove={(e) => {
                  if (drag.current === null || !draft) return;
                  const p = toNorm(e);
                  const pts = draft.points.slice();
                  pts[drag.current] = p;
                  setDraft({ ...draft, points: pts });
                }}
                onPointerUp={() => setTimeout(() => (drag.current = null), 0)}
                role="application"
                aria-label={t("zone.editor")}
              >
                {others.map((z) => (
                  <g key={z.id} onClick={(e) => { if (!draft || draft.closed) { e.stopPropagation(); select(fromZone(z)); } }} style={{ cursor: "pointer" }}>
                    <polygon points={toPoints(z.polygon)} fill={zoneColor(z.id)} fillOpacity={z.is_active ? 0.22 : 0.08} stroke={zoneColor(z.id)} strokeWidth={2} strokeDasharray={z.is_active ? undefined : "6 4"} vectorEffect="non-scaling-stroke" />
                  </g>
                ))}
                {preview.length >= 3 && (
                  <polygon points={toPoints(preview)} fill={editColor} fillOpacity={0.3} stroke={editColor} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                )}
                {draft && draft.points.length >= 2 && (
                  draft.kind === "line" || !draft.closed ? (
                    <polyline points={toPoints(draft.points)} fill="none" stroke="#fff" strokeWidth={2.5} strokeDasharray={draft.kind === "line" ? undefined : "5 4"} vectorEffect="non-scaling-stroke" />
                  ) : null
                )}
                {draft?.points.map((p, i) => (
                  <ellipse
                    key={i}
                    cx={p[0]}
                    cy={p[1]}
                    rx={7 / ((svgRef.current?.getBoundingClientRect().width || 800))}
                    ry={7 / ((svgRef.current?.getBoundingClientRect().height || 450))}
                    fill={i === 0 ? editColor : "#fff"}
                    stroke="#0b0f16"
                    strokeWidth={1.5}
                    vectorEffect="non-scaling-stroke"
                    style={{ cursor: "grab" }}
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      (e.target as Element).setPointerCapture?.(e.pointerId);
                      drag.current = i;
                    }}
                    onClick={(e) => e.stopPropagation()}
                  />
                ))}
              </svg>
            </div>
            {draft && (
              <div className="row small muted" style={{ marginTop: 10, justifyContent: "space-between" }}>
                <span>
                  <Icon name="info" size={14} /> {draft.kind === "line" ? t("zone.draw_hint_line") : t("zone.draw_hint_polygon")}
                </span>
                <span className="row" style={{ gap: 6 }}>
                  {t("zone.points", { n: draft.points.length })}
                  <button className="btn btn-sm" onClick={() => setDraft({ ...draft, points: draft.points.slice(0, -1), closed: false })} disabled={!draft.points.length}>
                    <Icon name="undo" />
                    {t("zone.undo")}
                  </button>
                  <button className="btn btn-sm" onClick={() => setDraft({ ...draft, points: [], closed: false })}>
                    {t("zone.clear")}
                  </button>
                </span>
              </div>
            )}
          </div>
        </div>
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <h2>{t("zone.list")}</h2>
              <div className="spacer" />
              <button className="btn btn-sm btn-primary" onClick={() => select(emptyDraft(module))}>
                <Icon name="plus" />
                {t("zone.new")}
              </button>
            </div>
            {zones.isLoading && <Loading />}
            <ul className="zone-list">
              {zones.data?.items.map((z) => (
                <li key={z.id} className={draft?.id === z.id ? "sel" : ""} onClick={() => select(fromZone(z))}>
                  <span className="zone-swatch" style={{ background: zoneColor(z.id) }} />
                  <span style={{ flex: 1 }}>
                    <strong>{z.name}</strong>
                    <div className="small muted">
                      {t(`zone.${z.kind}`)} · {t("common.version", { v: z.version })}
                    </div>
                  </span>
                  <span className={`badge ${z.is_active ? "b-ok" : "b-unread"}`}>{z.is_active ? t("common.active") : t("common.inactive")}</span>
                </li>
              ))}
              {zones.data && !zones.data.items.length && <li className="muted small">{t("zone.select_or_new")}</li>}
            </ul>
          </div>
          {draft ? (
            <div className="card">
              <div className="card-head">
                <h2>{draft.id ? draft.name || t("zone.editor") : t("zone.new")}</h2>
                {draft.version && <span className="faint small">{t("common.version", { v: draft.version })}</span>}
              </div>
              <div className="card-body stack" style={{ gap: 12 }}>
                <label className="field">
                  <span>{t("zone.name")} *</span>
                  <input className="input" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
                </label>
                <label className="field">
                  <span>{t("zone.address")}</span>
                  <input className="input" value={draft.address} onChange={(e) => setDraft({ ...draft, address: e.target.value })} />
                </label>
                {module === "yellow" && (
                  <div className="field">
                    <span>{t("zone.kind")}</span>
                    <div className="seg" role="group">
                      {(["line", "polygon"] as const).map((k) => (
                        <button key={k} type="button" aria-pressed={draft.kind === k} onClick={() => setDraft({ ...draft, kind: k, closed: draft.kind === k ? draft.closed : false })}>
                          {t(`zone.${k}`)}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {draft.kind === "line" && (
                  <>
                    <label className="field">
                      <span>
                        {t("zone.width")}: {(draft.line_width * 100).toFixed(1)}%
                      </span>
                      <input type="range" min={0.01} max={0.3} step={0.005} value={draft.line_width} onChange={(e) => setDraft({ ...draft, line_width: Number(e.target.value) })} />
                    </label>
                    <label className="field">
                      <span>{t("zone.side")}</span>
                      <select className="select" value={draft.line_side} onChange={(e) => setDraft({ ...draft, line_side: e.target.value as Draft["line_side"] })}>
                        {(["left", "right", "both"] as const).map((s) => (
                          <option key={s} value={s}>
                            {t(`zone.${s}`)}
                          </option>
                        ))}
                      </select>
                    </label>
                  </>
                )}
                <label className="check">
                  <input type="checkbox" checked={draft.is_active} onChange={(e) => setDraft({ ...draft, is_active: e.target.checked })} />
                  {t("zone.is_active")}
                </label>
                {msg && <div className={`banner banner-${msg.kind === "ok" ? "ok" : msg.kind === "warn" ? "warn" : "error"}`}>{msg.text}</div>}
                <div className="row">
                  <button className="btn btn-primary" disabled={!canSave || save.isPending} onClick={() => save.mutate(draft)}>
                    {save.isPending ? t("common.saving") : t("common.save")}
                  </button>
                  <button className="btn" onClick={() => select(null)}>
                    {t("common.cancel")}
                  </button>
                  <div style={{ flex: 1 }} />
                  {draft.id && (
                    <button
                      className="btn btn-danger"
                      onClick={() => window.confirm(t("common.confirm_delete", { name: draft.name })) && remove.mutate(draft)}
                      disabled={remove.isPending}
                    >
                      <Icon name="trash" />
                      {t("common.delete")}
                    </button>
                  )}
                </div>
              </div>
            </div>
          ) : (
            msg && <div className={`banner banner-${msg.kind === "ok" ? "ok" : "error"}`}>{msg.text}</div>
          )}
        </div>
      </div>
    </>
  );
}
