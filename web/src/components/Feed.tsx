import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { FeedItem, Module } from "../api/types";
import { fmtDateTime, fmtDuration, fmtKzt } from "../lib/format";
import { Icon } from "./Icon";
import { useCameraNames } from "../lib/hooks";
import { Empty, ErrorBox, Loading, PlateBadge, TestBadge } from "./ui";

const SEV_STYLE: Record<string, { icon: string; cls: string }> = {
  "yellow.detected": { icon: "clock", cls: "b-detected" },
  "yellow.resolved": { icon: "check", cls: "b-resolved" },
  "yellow.fixed": { icon: "flag", cls: "b-fixed" },
  "visit.uncertain": { icon: "bang", cls: "b-review" },
  "parking.entered": { icon: "parking", cls: "b-info" },
  "parking.session_closed": { icon: "wallet", cls: "b-info" },
};

/** Начальная страница ленты + живое обновление через SSE (Last-Event-ID → after). */
export function useLiveFeed(module?: Module) {
  const qc = useQueryClient();
  const key = ["feed", module ?? "all"];
  // Опрос каждые 5 с — всегда, а не только при ошибке SSE: прокси (например, временный HTTPS-туннель) может принять
  // соединение SSE, но задерживать события; опрос гарантирует обновление без перезагрузки страницы.
  const q = useQuery({ queryKey: key, queryFn: () => api<{ items: FeedItem[] }>("/feed", { params: { module, limit: 50 } }),
    refetchInterval: 5000, refetchIntervalInBackground: false });
  const [live, setLive] = useState(false);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const lastId = useRef<number>(0);

  useEffect(() => {
    const top = q.data?.items[0]?.id ?? 0;
    if (top > lastId.current) {
      if (lastId.current) {   // новое событие пришло опросом: связанные журналы и показатели обновляются сразу
        void qc.invalidateQueries({ queryKey: [module ?? "yellow"] });
        if (!module) void qc.invalidateQueries({ queryKey: ["parking"] });
        void qc.invalidateQueries({ queryKey: ["kpi"] });
      }
      lastId.current = top;
    }
  }, [q.data]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!q.isSuccess) return;
    const params = new URLSearchParams();
    if (module) params.set("module", module);
    params.set("after", String(lastId.current));
    const es = new EventSource(`/api/v1/feed/stream?${params}`);
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    es.addEventListener("feed", (ev) => {
      const item = JSON.parse((ev as MessageEvent).data) as FeedItem;
      lastId.current = Math.max(lastId.current, item.id);
      qc.setQueryData<{ items: FeedItem[] }>(key, (old) => {
        const items = old?.items ?? [];
        if (items.some((i) => i.id === item.id)) return old;
        return { items: [item, ...items].slice(0, 200) };
      });
      setFresh((s) => new Set(s).add(item.id));
      // Связанные журналы и KPI обновляются сразу
      void qc.invalidateQueries({ queryKey: [item.module] });
      void qc.invalidateQueries({ queryKey: ["kpi"] });
    });
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.isSuccess, module]);

  return { ...q, live, fresh };
}

export function feedLink(f: FeedItem): string | null {
  if (f.object_type === "yellow_violation") return `/yellow/violations/${f.object_id}`;
  if (f.object_type === "parking_session") return `/parking/sessions/${f.object_id}`;
  if (f.object_type === "yellow_visit") return `/yellow/visits?visit=${f.object_id}`;
  return null;
}

export function FeedList({ module, max = 50 }: { module?: Module; max?: number }) {
  const { t } = useTranslation();
  const feed = useLiveFeed(module);
  const cameraName = useCameraNames();
  return (
    <div className="card">
      <div className="card-head">
        <h2>{t("monitor.feed")}</h2>
        <div className="spacer" />
        <span className="small muted row" style={{ gap: 6 }}>
          <span className={`live-dot ${feed.live ? "" : "off"}`} />
          {feed.live ? t("common.live") : t("common.reconnecting")}
        </span>
      </div>
      {feed.isLoading && <Loading />}
      {feed.error && (
        <div className="card-body">
          <ErrorBox error={feed.error} onRetry={() => void feed.refetch()} />
        </div>
      )}
      {feed.data && !feed.data.items.length && <Empty hint={t("monitor.no_feed")} />}
      {feed.data && feed.data.items.length > 0 && (
        <ul className="feed" aria-live="polite">
          {feed.data.items.slice(0, max).map((f) => {
            const st = SEV_STYLE[f.kind] ?? { icon: "info", cls: "b-info" };
            const link = feedLink(f);
            const zone = (f.data.zone_name as string) ?? "";
            return (
              <li key={f.id} className={feed.fresh.has(f.id) ? "new" : ""}>
                <span className={`feed-icon ${st.cls}`}>
                  <Icon name={st.icon} />
                </span>
                <div style={{ minWidth: 0 }}>
                  <div className="title">
                    {link ? <Link to={link}>{t(`monitor.kinds.${f.kind}`, { defaultValue: f.kind })}</Link> : t(`monitor.kinds.${f.kind}`, { defaultValue: f.kind })}{" "}
                    <TestBadge show={f.synthetic} />
                  </div>
                  <div className="row" style={{ gap: 8, marginTop: 4 }}>
                    <PlateBadge plate={f.plate} />
                    {f.kind === "parking.session_closed" && (
                      <span className="small mono">
                        {fmtDuration(f.data.duration_ms as number, t)} · <strong>{fmtKzt(f.data.amount_kzt as number)}</strong>
                      </span>
                    )}
                  </div>
                  <div className="meta">
                    {cameraName(f.camera_id)}
                    {zone && ` · ${zone}`}
                    {typeof f.data.reason === "string" && ` · ${t(`review_reason.${f.data.reason}`, { defaultValue: f.data.reason })}`}
                  </div>
                </div>
                <span className="small muted mono nowrap">{fmtDateTime(f.observed_at).slice(11)}</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
