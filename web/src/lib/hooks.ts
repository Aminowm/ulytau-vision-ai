import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAuth } from "./auth";
import { api } from "../api/client";
import type { Camera, Page, Zone } from "../api/types";

type Params = Record<string, string | number | boolean | null | undefined>;

/** Постраничный журнал с курсором (сервер: offset-курсор, total). */
export function usePaged<T>(key: unknown[], path: string, params: Params, opts: { enabled?: boolean; refetchInterval?: number } = {}) {
  const q = useInfiniteQuery({
    queryKey: [...key, params],
    queryFn: ({ pageParam }) => api<Page<T>>(path, { params: { ...params, cursor: pageParam as string | undefined, limit: 50 } }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: opts.enabled,
    refetchInterval: opts.refetchInterval,
  });
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  const total = q.data?.pages[0]?.total ?? 0;
  return { ...q, items, total };
}

/** Параметры фильтров синхронизированы с URL (ссылкой можно поделиться). */
export function cleanParams(p: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(p).filter(([, v]) => v !== "" && v !== undefined));
}

/** Названия камер и зон вместо технических ID (cam-…, zn_…) в подписях интерфейса. */
export function useCameraNames(): (id: string) => string {
  // Список камер доступен оператору и администратору; получателю (кабинет) — подпись без запроса
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["cameras"], queryFn: () => api<{ items: Camera[] }>("/cameras"), staleTime: 60_000,
    enabled: can("admin", "operator", "presenter") });
  const map = new Map((q.data?.items ?? []).map((c) => [c.id, c.name || c.id]));
  return (id) => map.get(id) ?? id;
}

export function useZoneNames(cameraId: string): (id: string) => string {
  const { t } = useTranslation();
  const q = useQuery({
    queryKey: ["zones", cameraId],
    queryFn: () => api<{ items: Zone[] }>(`/cameras/${encodeURIComponent(cameraId)}/zones`),
    staleTime: 60_000,
  });
  const map = new Map((q.data?.items ?? []).map((z) => [z.id, z.name]));
  // Пока список не загружен — нейтральная подпись; технический ID оператору не показывается
  return (id) => map.get(id) ?? t("preview.zone_generic");
}
