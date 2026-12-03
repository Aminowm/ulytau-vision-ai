import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import type { Camera } from "../api/types";

type Row = { camera_id: string; name: string; total: number; fixed: number; resolved: number };

/** Схема нарушений по адресам камер: точки по координатам из карточек камер, размер — число нарушений за период.
 * Без картографической подложки (внешние запросы и чужие тайлы не используются); камеры без координат перечислены ниже. */
export function ViolationMap({ rows }: { rows: Row[] }) {
  const { t } = useTranslation();
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras") });
  const all = (cams.data?.items ?? []).filter((c) => c.module === "yellow");
  const count = new Map(rows.map((r) => [r.camera_id, r]));
  const placed = all.filter((c) => c.lat != null && c.lon != null);
  const missing = all.filter((c) => c.lat == null || c.lon == null);
  if (!cams.data) return null;
  const W = 640, H = 320, pad = 40;
  const lats = placed.map((c) => c.lat!), lons = placed.map((c) => c.lon!);
  const [minLa, maxLa, minLo, maxLo] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const kx = Math.cos(((minLa + maxLa) / 2) * Math.PI / 180);            // равнопромежуточная проекция с поправкой широты
  const spanX = Math.max((maxLo - minLo) * kx, 1e-4), spanY = Math.max(maxLa - minLa, 1e-4);
  const s = Math.min((W - 2 * pad) / spanX, (H - 2 * pad) / spanY);
  const x = (lo: number) => W / 2 + ((lo - (minLo + maxLo) / 2) * kx) * s;
  const y = (la: number) => H / 2 - (la - (minLa + maxLa) / 2) * s;
  const max = Math.max(1, ...rows.map((r) => r.total));
  return (
    <div data-testid="violation-map">
      {placed.length ? (
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t("analytics.map")} style={{ width: "100%", height: "auto", background: "var(--surface-sunk)", borderRadius: 8 }}>
          {placed.map((c) => {
            const r = count.get(c.id);
            const n = r?.total ?? 0;
            const rad = 6 + 22 * Math.sqrt(n / max);
            return (
              <g key={c.id}>
                <circle cx={x(c.lon!)} cy={y(c.lat!)} r={rad} fill={n ? "var(--st-fixed)" : "var(--text-3)"} fillOpacity={n ? 0.55 : 0.35} stroke="var(--text-2)" strokeWidth={1} />
                <text x={x(c.lon!)} y={y(c.lat!) + 4} textAnchor="middle" fontSize={12} fontWeight={700} fill="var(--text-1)">{n}</text>
                <text x={x(c.lon!)} y={y(c.lat!) + rad + 14} textAnchor="middle" fontSize={11} fill="var(--text-2)">{c.name.slice(0, 32)}</text>
                <title>{`${c.name}${c.city ? " · " + c.city : ""}${c.address ? " · " + c.address : ""}: ${t("analytics.total")} ${n}, ${t("status.fixed")} ${r?.fixed ?? 0}, ${t("status.resolved")} ${r?.resolved ?? 0}`}</title>
              </g>
            );
          })}
        </svg>
      ) : null}
      <div className="small muted" style={{ marginTop: 8 }}>{t("analytics.map_note")}</div>
      {missing.length > 0 && <div className="small muted">{t("analytics.map_missing", { list: missing.map((c) => c.name).join(", ") })}</div>}
    </div>
  );
}
