export class ApiError extends Error {
  status: number;
  payload: any;

  constructor(message: string, status: number, payload?: any) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

// Lightweight in-memory stale-while-revalidate cache so switching sections is 0ms instant with zero empty-state flicker
const _getCache = new Map<string, { data: any; ts: number }>();

export function getCached<T = any>(path: string): T | undefined {
  return _getCache.get(path)?.data as T | undefined;
}

export function invalidateCache(prefix?: string): void {
  if (!prefix) {
    _getCache.clear();
    return;
  }
  for (const key of Array.from(_getCache.keys())) {
    if (key.includes(prefix)) _getCache.delete(key);
  }
}

export async function apiFetch<T = any>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const headers: Record<string, string> = {};
  if (!(init?.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(`/api/v1${path}`, {
    credentials: "include",
    ...init,
    headers: {
      ...headers,
      ...(init?.headers as Record<string, string> | undefined),
    },
  });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    let payload: any = null;
    try {
      payload = await resp.json();
      if (typeof payload?.detail === "string") {
        msg = payload.detail;
      } else if (payload?.detail?.message) {
        msg = payload.detail.message;
      } else if (payload?.message) {
        msg = payload.message;
      }
    } catch {
      // ignore
    }
    throw new ApiError(msg, resp.status, payload);
  }
  const ct = resp.headers.get("content-type") || "";
  const result = ct.includes("application/json")
    ? ((await resp.json()) as T)
    : ((await resp.text()) as unknown as T);

  if (method === "GET") {
    _getCache.set(path, { data: result, ts: Date.now() });
  } else {
    // Any mutation invalidates cached GET responses so fresh state is fetched cleanly
    _getCache.clear();
  }
  return result;
}

export function formatMinor(minor: number, currency = "INR"): string {
  const major = (minor || 0) / 100;
  try {
    return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
      style: "currency",
      currency,
      maximumFractionDigits: 2,
    }).format(major);
  } catch {
    return `${currency} ${major.toFixed(2)}`;
  }
}

export function stateBadgeClass(state: string): string {
  if (["active", "settled", "validated", "published", "approved", "completed"].includes(state)) {
    return "badge badge-active";
  }
  if (["error", "overdue", "rejected", "disputed", "expired"].includes(state)) {
    return "badge badge-danger";
  }
  return "badge badge-warn";
}
