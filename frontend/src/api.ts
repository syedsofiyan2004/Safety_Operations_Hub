export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)soh_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

function detail(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      return d
        .map((e) => {
          const loc = Array.isArray(e?.loc) ? e.loc.filter((p: unknown) => p !== "body").join(".") : "";
          return loc ? `${loc}: ${e?.msg}` : String(e?.msg ?? e);
        })
        .join("; ");
    }
  }
  return fallback;
}

async function send(method: string, path: string, body?: unknown, form?: FormData): Promise<[unknown, Headers]> {
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["x-csrf-token"] = csrfToken();
  if (body !== undefined) headers["content-type"] = "application/json";
  const res = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: form ?? (body !== undefined ? JSON.stringify(body) : undefined),
  });
  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = text;
  }
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/auth/login") onUnauthorized();
    throw new ApiError(res.status, detail(parsed, `${res.status} ${res.statusText}`));
  }
  return [parsed, res.headers];
}

async function request<T>(method: string, path: string, body?: unknown, form?: FormData): Promise<T> {
  const [parsed] = await send(method, path, body, form);
  return parsed as T;
}

export interface Page<T> {
  rows: T[];
  total: number;
}

export function withParams(path: string, params: Record<string, string | number | boolean | null | undefined>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "" && v !== false) q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `${path}${path.includes("?") ? "&" : "?"}${s}` : path;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  getPage: async <T>(path: string): Promise<Page<T>> => {
    const [rows, headers] = await send("GET", path);
    const list = (rows as T[]) ?? [];
    return { rows: list, total: Number(headers.get("x-total-count") ?? list.length) };
  },
  post: <T>(path: string, body: unknown = {}) => request<T>("POST", path, body),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, undefined, form),
  /** POST and save the binary response as a file; returns the server-reported SHA-256. */
  download: async (path: string, fallbackName: string): Promise<string> => {
    const res = await fetch(path, { method: "POST", headers: { "x-csrf-token": csrfToken() }, credentials: "same-origin" });
    if (!res.ok) {
      if (res.status === 401) onUnauthorized();
      let parsed: unknown = null;
      try {
        parsed = await res.json();
      } catch {
        parsed = null;
      }
      throw new ApiError(res.status, detail(parsed, `${res.status} ${res.statusText}`));
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? fallbackName;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return res.headers.get("x-content-sha256") ?? "";
  },
};

export type Dict = Record<string, any>;

export interface Me {
  id: number;
  username: string;
  display_name: string;
  role: string;
  permissions: string[];
}
