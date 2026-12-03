// HTTP-клиент: same-origin cookie-сессия + заголовок X-CSRF-Token на изменяющих запросах.
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public messageKey: string,
    public details?: unknown,
  ) {
    super(code);
  }
}

let csrfToken = "";
export const setCsrf = (t: string) => {
  csrfToken = t;
};

let onUnauthorized: (() => void) | null = null;
export const setOnUnauthorized = (fn: () => void) => {
  onUnauthorized = fn;
};

type Params = Record<string, string | number | boolean | null | undefined>;

export function qs(params?: Params): string {
  if (!params) return "";
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") u.set(k, String(v));
  }
  const s = u.toString();
  return s ? `?${s}` : "";
}

export async function api<T>(
  path: string,
  opts: { method?: string; body?: unknown; params?: Params; headers?: Record<string, string>; form?: FormData; raw?: Blob } = {},
): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.raw) body = opts.raw;   // двоичные данные как есть (Content-Type задаёт вызывающий)
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  if (method !== "GET" && method !== "HEAD") headers["X-CSRF-Token"] = csrfToken;
  const res = await fetch(`/api/v1${path}${qs(opts.params)}`, {
    method,
    headers,
    body,
    credentials: "same-origin",
  });
  if (!res.ok) {
    let code = "http_error";
    let key = "errors.http_error";
    let details: unknown;
    try {
      const j = await res.json();
      code = j?.error?.code ?? code;
      key = j?.error?.message_key ?? key;
      details = j?.error?.details;
    } catch {
      /* not json */
    }
    if (res.status === 401 && !path.startsWith("/auth/login")) onUnauthorized?.();
    throw new ApiError(res.status, code, key, details);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Ссылка на XLSX-выгрузку: скачивание через ту же cookie-сессию. */
export function downloadUrl(path: string, params?: Params): string {
  return `/api/v1${path}${qs(params)}`;
}
