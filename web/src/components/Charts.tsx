// SVG-графики без внешних библиотек. Правила (dataviz): одна ось, тонкие метки, скругление 4px у
// конца данных, 2px зазор между сегментами, легенда при ≥2 сериях, подсказка при наведении,
// табличное представление рядом, статусные цвета только с подписью.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

export interface Series {
  key: string;
  label: string;
  color: string;
}

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return step * p;
}

function ticks(max: number, count = 4, integer = false): number[] {
  if (integer && max <= count) return Array.from({ length: max + 1 }, (_, i) => i);
  const step = max / count;
  return Array.from({ length: count + 1 }, (_, i) => Math.round(step * i * 100) / 100);
}

/** Ширина контейнера: SVG рисуется в реальных пикселях, чтобы подписи были 11px на любом экране. */
function useWidth(ref: React.RefObject<HTMLDivElement | null>, fallback = 720) {
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

export function Legend({ series }: { series: Series[] }) {
  if (series.length < 2) return null;
  return (
    <div className="legend" aria-hidden>
      {series.map((s) => (
        <span key={s.key}>
          <span className="sw" style={{ background: s.color }} />
          {s.label}
        </span>
      ))}
    </div>
  );
}

interface TipState {
  x: number;
  y: number;
  content: ReactNode;
}

function useTip() {
  const ref = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<TipState | null>(null);
  const show = (e: React.MouseEvent, content: ReactNode) => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const x = Math.min(e.clientX - r.left + 12, r.width - 160);
    setTip({ x: Math.max(0, x), y: e.clientY - r.top + 12, content });
  };
  const node = tip ? (
    <div className="tooltip" style={{ left: tip.x, top: tip.y }} role="tooltip">
      {tip.content}
    </div>
  ) : null;
  return { ref, show, hide: () => setTip(null), node };
}

function TipBody({ title, rows }: { title: string; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <>
      <div className="tt-title">{title}</div>
      {rows.map((r) => (
        <div className="tt-row" key={r.label}>
          <span>
            {r.color && <span className="sw" style={{ background: r.color, display: "inline-block", width: 8, height: 8, borderRadius: 2, marginRight: 6 }} />}
            {r.label}
          </span>
          <strong className="mono">{r.value}</strong>
        </div>
      ))}
    </>
  );
}

/** Вертикальные столбцы, при нескольких сериях — с накоплением. */
export function ColumnChart<T extends object>({
  data,
  series,
  xLabel,
  height = 220,
  valueFmt = (n: number) => String(n),
  ariaLabel,
  integer = true,
}: {
  data: T[];
  series: Series[];
  xLabel: (d: T) => string;
  height?: number;
  valueFmt?: (n: number) => string;
  ariaLabel: string;
  integer?: boolean;
}) {
  const tip = useTip();
  const W = useWidth(tip.ref);
  const H = height;
  const m = { l: 36, r: 8, t: 10, b: 26 };
  const iw = W - m.l - m.r;
  const ih = H - m.t - m.b;
  const totals = data.map((d) => series.reduce((s, ser) => s + (Number((d as Record<string, unknown>)[ser.key]) || 0), 0));
  const max = integer ? Math.max(1, Math.ceil(niceMax(Math.max(0, ...totals)))) : niceMax(Math.max(0, ...totals));
  const band = iw / Math.max(1, data.length);
  const bw = Math.max(2, Math.min(36, band * 0.62));
  const y = (v: number) => m.t + ih - (v / max) * ih;
  const labelEvery = Math.ceil(data.length / Math.max(4, Math.floor(iw / 56)));

  return (
    <div className="chart-wrap" ref={tip.ref} onMouseLeave={tip.hide}>
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
        <g className="grid">
          {ticks(max, 4, integer).map((tv) => (
            <g key={tv}>
              <line x1={m.l} x2={W - m.r} y1={y(tv)} y2={y(tv)} strokeWidth={tv === 0 ? 0 : 1} />
              <text x={m.l - 6} y={y(tv) + 3.5} textAnchor="end">
                {valueFmt(tv)}
              </text>
            </g>
          ))}
        </g>
        <g className="axis">
          <line x1={m.l} x2={W - m.r} y1={y(0)} y2={y(0)} />
        </g>
        {data.map((d, i) => {
          const cx = m.l + band * i + band / 2;
          let acc = 0;
          const segs = series
            .map((s) => ({ s, v: Number((d as Record<string, unknown>)[s.key]) || 0 }))
            .filter((x) => x.v > 0);
          return (
            <g
              key={i}
              onMouseMove={(e) =>
                tip.show(
                  e,
                  <TipBody
                    title={xLabel(d)}
                    rows={series.map((s) => ({ label: s.label, value: valueFmt(Number((d as Record<string, unknown>)[s.key]) || 0), color: series.length > 1 ? s.color : undefined }))}
                  />,
                )
              }
            >
              <rect x={m.l + band * i} y={m.t} width={band} height={ih} fill="transparent" />
              {segs.map(({ s, v }, k) => {
                const y1 = y(acc + v);
                const y0 = y(acc);
                acc += v;
                const top = k === segs.length - 1;
                const h = Math.max(0, y0 - y1 - (k > 0 ? 2 : 0));
                const r = top ? Math.min(4, bw / 2, h) : 0;
                const x = cx - bw / 2;
                const yy = y1;
                const path = `M${x},${yy + h} V${yy + r} Q${x},${yy} ${x + r},${yy} H${x + bw - r} Q${x + bw},${yy} ${x + bw},${yy + r} V${yy + h} Z`;
                return <path key={s.key} d={path} fill={s.color} />;
              })}
              {i % labelEvery === 0 && (
                <text x={cx} y={H - 8} textAnchor="middle">
                  {xLabel(d)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {tip.node}
    </div>
  );
}

/** Горизонтальные столбцы — для категорий с длинными названиями (камеры). */
export function BarList<T>({
  data,
  label,
  value,
  color,
  valueFmt = (n: number) => String(n),
}: {
  data: T[];
  label: (d: T) => string;
  value: (d: T) => number;
  color: string;
  valueFmt?: (n: number) => string;
}) {
  const max = Math.max(1, ...data.map(value));
  return (
    <div className="stack" style={{ gap: 8 }}>
      {data.map((d, i) => (
        <div key={i} title={`${label(d)}: ${valueFmt(value(d))}`}>
          <div className="row" style={{ justifyContent: "space-between", fontSize: 13 }}>
            <span>{label(d)}</span>
            <strong className="mono">{valueFmt(value(d))}</strong>
          </div>
          <div style={{ height: 8, background: "var(--surface-sunk)", borderRadius: 4, marginTop: 3 }}>
            <div style={{ width: `${(value(d) / max) * 100}%`, height: 8, background: color, borderRadius: 4, minWidth: value(d) > 0 ? 4 : 0 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Тепловая карта «день недели × час», одна последовательная шкала. */
export function Heatmap({ grid, ariaLabel }: { grid: number[][]; ariaLabel: string }) {
  const { t } = useTranslation();
  const tip = useTip();
  const days = t("time.weekdays", { returnObjects: true }) as string[];
  const max = Math.max(0, ...grid.flat());
  const steps = ["--viz-seq-0", "--viz-seq-1", "--viz-seq-2", "--viz-seq-3", "--viz-seq-4", "--viz-seq-5"];
  const colorFor = (v: number) => (v === 0 || max === 0 ? "var(--viz-seq-0)" : `var(${steps[Math.min(5, 1 + Math.floor((v / max) * 4.999))]})`);
  return (
    <div className="chart-wrap" ref={tip.ref} onMouseLeave={tip.hide} role="img" aria-label={ariaLabel}>
      <div className="heat-scroll">
      <div className="heat">
        <span />
        {Array.from({ length: 24 }, (_, h) => (
          <span key={h} style={{ textAlign: "center" }}>
            {h % 3 === 0 ? h : ""}
          </span>
        ))}
        {grid.map((row, d) => (
          <div key={d} style={{ display: "contents" }}>
            <span>{days[d]}</span>
            {row.map((v, h) => (
              <div
                key={h}
                className="cell"
                style={{ background: colorFor(v), outline: v ? undefined : "1px solid var(--border)", outlineOffset: -1 }}
                onMouseMove={(e) => tip.show(e, <TipBody title={`${days[d]}, ${String(h).padStart(2, "0")}:00`} rows={[{ label: t("analytics.count"), value: String(v) }]} />)}
              />
            ))}
          </div>
        ))}
      </div>
      </div>
      <div className="row small faint" style={{ marginTop: 8, gap: 6 }}>
        {t("analytics.fewer")}
        {steps.map((s) => (
          <span key={s} style={{ width: 16, height: 10, borderRadius: 2, background: `var(${s})`, outline: "1px solid var(--border)", outlineOffset: -1 }} />
        ))}
        {t("analytics.more")}
      </div>
      {tip.node}
    </div>
  );
}

/** Переключатель «график / таблица» — таблица как доступное представление тех же данных. */
export function ChartOrTable({ chart, table }: { chart: ReactNode; table: ReactNode }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<"chart" | "table">("chart");
  return (
    <div>
      <div className="row" style={{ justifyContent: "flex-end", marginBottom: 8 }}>
        <div className="seg" role="group">
          <button type="button" aria-pressed={mode === "chart"} onClick={() => setMode("chart")}>
            {t("analytics.chart")}
          </button>
          <button type="button" aria-pressed={mode === "table"} onClick={() => setMode("table")}>
            {t("analytics.table")}
          </button>
        </div>
      </div>
      {mode === "chart" ? chart : <div className="table-wrap">{table}</div>}
    </div>
  );
}

export function useStatusSeries(): Series[] {
  const { t } = useTranslation();
  return useMemo(
    () => [
      { key: "resolved", label: t("status.resolved"), color: "var(--viz-good)" },
      { key: "fixed", label: t("status.fixed"), color: "var(--viz-crit)" },
      { key: "detected", label: t("status.detected"), color: "var(--viz-warn)" },
    ],
    [t],
  );
}
