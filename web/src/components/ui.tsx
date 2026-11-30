import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import type { DeliveryStatus, EvidenceItem, Plate, PlateStatus } from "../api/types";
import { fmtDateTime, monthStartLocal, todayLocal } from "../lib/format";
import { Icon } from "./Icon";

/** Статус = цвет + иконка + текст (MASTER_PLAN §9.1). */
const STATUS_ICON: Record<string, string> = {
  detected: "clock",
  resolved: "check",
  fixed: "flag",
  unread: "question",
  review: "bang",
  in_zone: "car",
  passed: "car",
  open: "parking",
  closed: "check",
};

export function StatusBadge({ status }: { status: string }) {
  const { t } = useTranslation();
  return (
    <span className={`badge b-${status}`}>
      <Icon name={STATUS_ICON[status] ?? "info"} />
      {t(`status.${status}`)}
    </span>
  );
}

export function ReviewBadge() {
  const { t } = useTranslation();
  return (
    <span className="badge b-review">
      <Icon name="bang" />
      {t("status.review")}
    </span>
  );
}

export function DeliveryBadge({ status }: { status: DeliveryStatus | null | undefined }) {
  const { t } = useTranslation();
  const s = status ?? "none";
  const icon = { sent: "check", failed: "x", pending: "clock", none: "info" }[s];
  return (
    <span className={`badge b-${s}`}>
      <Icon name={icon} />
      {t(`delivery.${s}`)}
    </span>
  );
}

export function PlateBadge({ plate }: { plate: Plate | { status: PlateStatus | null; text: string | null } }) {
  const { t } = useTranslation();
  if (plate.status === "read" && plate.text) return <span className="plate">{plate.text}</span>;
  return (
    <span className="badge b-unread">
      <Icon name="question" />
      {plate.status === "pending" ? t("plate.pending") : t("plate.unreadable")}
    </span>
  );
}

export function TestBadge({ show }: { show: boolean }) {
  const { t } = useTranslation();
  if (!show) return null;
  return (
    <span className="badge b-test" title={t("common.test_banner")}>
      {t("common.test_badge")}
    </span>
  );
}

export function TestBanner({ show }: { show: boolean }) {
  const { t } = useTranslation();
  if (!show) return null;
  return (
    <div className="banner banner-test" role="note">
      <Icon name="test" />
      <span>{t("common.test_banner")}</span>
    </div>
  );
}

export function DemoScaleBanner({ scale }: { scale: number | null | undefined }) {
  const { t } = useTranslation();
  if (!scale || scale <= 1) return null;
  return (
    <div className="banner banner-demo" role="status">
      <Icon name="clock" />
      <span>{t("common.demo_scale", { k: scale })}</span>
    </div>
  );
}

export function useErrorText() {
  const { t } = useTranslation();
  return (e: unknown): string => {
    if (e instanceof ApiError) {
      const txt = t(e.messageKey, { defaultValue: "" });
      return txt || t(`errors.${e.code}`, { defaultValue: t("errors.http_error") });
    }
    return t("errors.network");
  };
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t } = useTranslation();
  const text = useErrorText()(error);
  return (
    <div className="banner banner-error" role="alert">
      <Icon name="alert" />
      <span style={{ flex: 1 }}>{text}</span>
      {onRetry && (
        <button className="btn btn-sm" onClick={onRetry}>
          {t("common.retry")}
        </button>
      )}
    </div>
  );
}

export function Loading() {
  const { t } = useTranslation();
  return (
    <div className="empty" aria-busy>
      <span className="spinner" /> <div className="small">{t("common.loading")}</div>
    </div>
  );
}

export function Empty({ hint, title, icon = "inbox", action }: { hint?: string; title?: string; icon?: string; action?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="empty">
      <div className="ic">
        <Icon name={icon} />
      </div>
      <div className="title">{title ?? t("common.empty")}</div>
      <div className="hint">{hint ?? t("common.empty_hint")}</div>
      {action && <div className="action">{action}</div>}
    </div>
  );
}

export function PageHead({ title, sub, actions, eyebrow }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode }) {
  return (
    <div className="page-head">
      <div className="titles">
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function Kpi({ label, value, sub, accent, icon, dim }: { label: ReactNode; value: ReactNode; sub?: ReactNode; accent?: "y" | "p"; icon?: string; dim?: boolean }) {
  return (
    <div className={`kpi ${accent ? `accent-${accent}` : ""}`}>
      <div className="label">
        {icon && (
          <span className="ic">
            <Icon name={icon} />
          </span>
        )}
        <span>{label}</span>
      </div>
      <div className={`value num ${dim ? "dim" : ""}`} style={{ textAlign: "left" }}>
        {value}
      </div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}

export type PeriodValue = { from: string; to: string } & Record<string, string>;

export function PeriodFields({ value, onChange }: { value: PeriodValue; onChange: (v: PeriodValue) => void }) {
  const { t } = useTranslation();
  const presets: [string, PeriodValue][] = [
    ["time.today", { from: todayLocal(), to: todayLocal() }],
    ["time.7d", { from: todayLocal(-6), to: todayLocal() }],
    ["time.30d", { from: todayLocal(-29), to: todayLocal() }],
    ["time.month", { from: monthStartLocal(), to: todayLocal() }],
  ];
  return (
    <>
      <label className="field">
        <span>{t("time.from")}</span>
        <input className="input" type="date" value={value.from} onChange={(e) => onChange({ ...value, from: e.target.value })} />
      </label>
      <label className="field">
        <span>{t("time.to")}</span>
        <input className="input" type="date" value={value.to} onChange={(e) => onChange({ ...value, to: e.target.value })} />
      </label>
      <div className="presets" role="group">
        {presets.map(([k, v]) => (
          <button
            key={k}
            type="button"
            className="btn btn-sm"
            aria-pressed={value.from === v.from && value.to === v.to}
            onClick={() => onChange(v)}
          >
            {t(k)}
          </button>
        ))}
      </div>
    </>
  );
}

export function EvidenceGallery({ items, labelFor }: { items: EvidenceItem[]; labelFor: (e: EvidenceItem) => string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<EvidenceItem | null>(null);
  if (!items.length) return <Empty hint={t("card.missing")} />;
  return (
    <>
      <div className="evidence-grid">
        {items.map((e) => (
          <figure key={e.id} className={`evidence ${e.kind === "plate_crop" ? "crop" : ""}`} style={{ margin: 0 }}>
            {e.integrity === "missing" || e.integrity === "purged" ? (
              <div className="missing">
                <Icon name="alert" /> {e.integrity === "purged" ? t("card.purged") : t("card.missing")}
              </div>
            ) : (
              <button type="button" onClick={() => setOpen(e)} aria-label={labelFor(e)}>
                <img src={e.url} alt={labelFor(e)} loading="lazy" />
              </button>
            )}
            <figcaption>
              <span>
                <strong>{labelFor(e)}</strong>
                <span className="muted"> · {e.kind === "plate_crop" ? t("card.plate_crop") : t("card.frame")}</span>
                {e.integrity === "hash_mismatch" && <span className="badge b-fixed"> {t("card.hash_mismatch")}</span>}
              </span>
              <span className="mono muted">{fmtDateTime(e.captured_at)}</span>
            </figcaption>
          </figure>
        ))}
      </div>
      {open && (
        <div className="lightbox" role="dialog" aria-modal onClick={() => setOpen(null)}>
          <div>
            <img src={open.url} alt={labelFor(open)} />
            <div className="cap">
              {labelFor(open)} · {fmtDateTime(open.captured_at)}
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export function LoadMore({ shown, total, hasMore, onMore, loading }: { shown: number; total: number; hasMore: boolean; onMore: () => void; loading?: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="table-foot">
      <span>{t("common.shown", { shown, total })}</span>
      {hasMore && (
        <button className="btn btn-sm" onClick={onMore} disabled={loading}>
          {t("common.load_more")}
        </button>
      )}
    </div>
  );
}
