// Кадр-доказательство с разметкой AI. Рисуется ТОЛЬКО то, что передал CV в событии:
// зона (версия на момент события), рамка ТС и показание OCR — если событие снято с этого же кадра.
// Рамки номерной пластины и уверенности детектора ТС в контракте v1 нет — они не рисуются и не выдумываются.
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { EvidenceItem, FrameAnnotation, Module } from "../api/types";
import { fmtDateTime } from "../lib/format";
import { Icon } from "./Icon";

export function pct(v: number | null | undefined): string | null {
  return typeof v === "number" ? `${Math.round(v * 100)}%` : null;
}

export function AiOverlay({ ann, module }: { ann: FrameAnnotation; module: Module }) {
  const { t } = useTranslation();
  const v = ann.vehicle;
  const zoneCls = module === "yellow" ? "zone-y" : "zone-p";
  return (
    <>
      <svg className="ai" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden data-testid="ai-overlay">
        {ann.zone && (
          <polygon
            className={zoneCls}
            points={ann.zone.polygon.map((p) => p.join(",")).join(" ")}
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
          />
        )}
        {v && (
          <rect
            className="veh"
            data-testid="ai-vehicle"
            x={v.bbox[0]}
            y={v.bbox[1]}
            width={v.bbox[2] - v.bbox[0]}
            height={v.bbox[3] - v.bbox[1]}
            strokeWidth={2.5}
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>
      {v && (
        <div className="tags">
          <span className="ai-tag veh" style={{ left: `${v.bbox[0] * 100}%`, top: `${v.bbox[1] * 100}%` }}>
            {t("ai.vehicle")}
            {v.track_id !== null && ` #${v.track_id}`}
          </span>
          {ann.plate && (
            <span
              className={`ai-tag plate ${ann.plate.status === "read" && ann.plate.text ? "" : "unread"}`}
              style={{ left: `${v.bbox[0] * 100}%`, top: `${v.bbox[3] * 100}%` }}
            >
              {ann.plate.status === "read" && ann.plate.text ? ann.plate.text : t("plate.unreadable")}
              {pct(ann.plate.confidence) && <span style={{ opacity: 0.7 }}>OCR {pct(ann.plate.confidence)}</span>}
            </span>
          )}
        </div>
      )}
    </>
  );
}

/** Подпись под кадром: откуда разметка и чего в данных нет. */
export function AiNote({ ann }: { ann: FrameAnnotation | null | undefined }) {
  const { t } = useTranslation();
  if (!ann) return <div className="ai-note">{t("ai.no_event")}</div>;
  const src = t(`ai.events.${ann.event_type}`, { defaultValue: ann.event_type });
  if (!ann.same_frame) return <div className="ai-note">{t("ai.reused_frame", { src })}</div>;
  return (
    <div className="ai-note">
      {t("ai.source", { src })}
      {!ann.vehicle && ` ${t("ai.no_bbox")}`} {t("ai.not_in_contract")}
    </div>
  );
}

export function FrameView({
  item,
  module,
  label,
  showAi = true,
  onOpen,
}: {
  item: EvidenceItem;
  module: Module;
  label: string;
  showAi?: boolean;
  onOpen?: () => void;
}) {
  const { t } = useTranslation();
  if (item.integrity === "missing" || item.integrity === "purged")
    return (
      <div className="frame-missing">
        <span>
          <Icon name="alert" /> {item.integrity === "purged" ? t("card.purged") : t("card.missing")}
        </span>
      </div>
    );
  const body = (
    <div className="frame evidence">
      <img src={item.url} alt={label} />
      {showAi && item.annotation && <AiOverlay ann={item.annotation} module={module} />}
      <div className="corner-osd">
        <span className="osd-tag">{label}</span>
        <span className="osd-tag">{fmtDateTime(item.captured_at)}</span>
        {item.integrity === "hash_mismatch" && <span className="osd-tag" style={{ color: "#ff8a80" }}>{t("card.hash_mismatch")}</span>}
      </div>
    </div>
  );
  if (!onOpen) return body;
  return (
    <button type="button" onClick={onOpen} aria-label={`${label}: ${t("ai.enlarge")}`} style={{ all: "unset", cursor: "zoom-in", display: "block" }}>
      {body}
    </button>
  );
}

/** Доказательства: крупный кадр с разметкой, миниатюры остальных кадров, вырезки номера. */
export function EvidenceViewer({
  items,
  module,
  labelFor,
}: {
  items: EvidenceItem[];
  module: Module;
  labelFor: (e: EvidenceItem) => string;
}) {
  const { t } = useTranslation();
  const frames = items.filter((e) => e.kind === "frame");
  const crops = items.filter((e) => e.kind === "plate_crop");
  const [sel, setSel] = useState(0);
  const [ai, setAi] = useState(true);
  const [zoom, setZoom] = useState(false);
  if (!items.length)
    return (
      <div className="empty">
        <div className="ic">
          <Icon name="camera" />
        </div>
        <div className="title">{t("card.no_frames")}</div>
        <div className="hint">{t("card.missing")}</div>
      </div>
    );
  const cur = frames[Math.min(sel, frames.length - 1)];
  const hasAi = frames.some((f) => f.annotation);
  return (
    <div className="viewer">
      {cur && (
        <>
          <div className="viewer-bar">
            <span className="title">{labelFor(cur)}</span>
            {hasAi && (
              <button type="button" className="btn btn-sm" aria-pressed={ai} onClick={() => setAi(!ai)}>
                <Icon name="layers" />
                {t("ai.toggle")}
              </button>
            )}
          </div>
          <FrameView item={cur} module={module} label={labelFor(cur)} showAi={ai} onOpen={() => setZoom(true)} />
          {ai && (
            <div className="stack" style={{ gap: 4 }}>
              {cur.annotation && (
                <div className="ai-legend">
                  {cur.annotation.zone && (
                    <span>
                      <span className={`sw ${module === "yellow" ? "zone-y" : "zone-p"}`} />
                      {t("ai.zone", { v: cur.annotation.zone.version })}
                    </span>
                  )}
                  {cur.annotation.vehicle && (
                    <span>
                      <span className="sw veh" />
                      {t("ai.vehicle_box")}
                    </span>
                  )}
                </div>
              )}
              <AiNote ann={cur.annotation} />
            </div>
          )}
        </>
      )}
      {frames.length > 1 && (
        <div className="thumbs" role="list" aria-label={t("card.photos")}>
          {frames.map((f, i) => (
            <button key={f.id} type="button" role="listitem" className="thumb" aria-current={f === cur} onClick={() => setSel(i)}>
              {f.integrity === "missing" || f.integrity === "purged" ? (
                <span className="ph">{f.integrity === "purged" ? t("card.purged") : t("card.missing")}</span>
              ) : (
                // .evidence — общий селектор кадров-доказательств (e2e и integration/browser.cjs): каждый кадр
                // помечен ровно один раз — выбранный в крупном просмотре, остальные в миниатюрах
                <span className={f === cur ? "" : "evidence"} style={{ display: "block" }}>
                  <img src={f.url} alt="" loading="lazy" />
                </span>
              )}
              <span className="cap">
                <strong>{labelFor(f)}</strong>
                <span className="faint mono">{fmtDateTime(f.captured_at).slice(11)}</span>
              </span>
            </button>
          ))}
        </div>
      )}
      {crops.length > 0 && (
        <div className="stack" style={{ gap: 6 }}>
          <span className="small muted">{t("card.plate_crops")}</span>
          <div className="crops">
            {crops.map((c) => (
              <figure key={c.id} className="crop">
                {c.integrity === "missing" || c.integrity === "purged" ? (
                  <div className="frame-missing" style={{ aspectRatio: "auto", height: 68 }}>
                    {c.integrity === "purged" ? t("card.purged") : t("card.missing")}
                  </div>
                ) : (
                  <img src={c.url} alt={`${t("card.plate_crop")} · ${labelFor(c)}`} loading="lazy" />
                )}
                <figcaption>
                  <span className="ellipsis">{labelFor(c)}</span>
                  {c.annotation?.plate && pct(c.annotation.plate.confidence) && (
                    <span className="mono faint">OCR {pct(c.annotation.plate.confidence)}</span>
                  )}
                </figcaption>
              </figure>
            ))}
          </div>
        </div>
      )}
      {zoom && cur && (
        <div className="lightbox" role="dialog" aria-modal aria-label={labelFor(cur)} onClick={() => setZoom(false)}>
          <div className="inner">
            <FrameView item={cur} module={module} label={labelFor(cur)} showAi={ai} />
            <div className="cap">{t("ai.close_hint")}</div>
          </div>
        </div>
      )}
    </div>
  );
}
