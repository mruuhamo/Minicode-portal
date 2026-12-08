import type {
  AdminDetail,
  AdminListParams,
  AdminPage,
  AdminPatch,
  EnrichResult,
  ListParams,
  Me,
  MinicodeDetail,
  MinicodeFilters,
  MinicodeSummary,
  Page,
  ReindexResult,
  SearchParams,
  SearchResponse,
  Taxonomy,
} from "./types";

/** Returns a bearer token for the API, or null to call without one (dev mode, AUTH_MODE=dev). */
export type TokenProvider = () => Promise<string | null>;

export interface ApiClientOptions {
  /** Base URL including the `/api` prefix, e.g. `https://func-minicode-prod.azurewebsites.net/api` or `/api`. */
  baseUrl: string;
  getToken?: TokenProvider;
  /**
   * Local dev only (API with AUTH_MODE=dev): value for the `X-Dev-Roles` header, e.g. `"none"` to act as a reader.
   * Never set it against an Entra-protected API; the header is ignored there.
   */
  devRoles?: () => string | undefined;
  fetch?: typeof fetch;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface ApiClient {
  listMinicodes(params?: ListParams, signal?: AbortSignal): Promise<Page<MinicodeSummary>>;
  search(params: SearchParams, signal?: AbortSignal): Promise<SearchResponse>;
  getMinicode(id: string, signal?: AbortSignal): Promise<MinicodeDetail>;
  getTaxonomy(signal?: AbortSignal): Promise<Taxonomy>;
  /** Signed-in user and app roles (roles are only in the API access token, so the SPA asks the API). */
  me(signal?: AbortSignal): Promise<Me>;
  listAdmin(params?: AdminListParams, signal?: AbortSignal): Promise<AdminPage>;
  getAdmin(id: string, signal?: AbortSignal): Promise<AdminDetail>;
  patchAdmin(id: string, patch: AdminPatch, signal?: AbortSignal): Promise<AdminDetail>;
  /** Re-run LLM enrichment (and index sync) for the given ids, or everything that changed when ids is omitted. */
  enrich(options?: { ids?: string[]; force?: boolean }, signal?: AbortSignal): Promise<EnrichResult>;
  reindex(signal?: AbortSignal): Promise<ReindexResult>;
}

type QueryValue = string | number | boolean | undefined | (string | number)[];
type Query = Record<string, QueryValue>;

function filterQuery(f: MinicodeFilters): Query {
  return {
    tags: f.tags,
    presenter: f.presenter,
    contentType: f.contentType,
    level: f.level,
    language: f.language,
    from: f.from,
    to: f.to,
  };
}

/** Multi-valued filters are sent comma-separated (OR within a facet, AND across facets on the server). */
export function toQueryString(query: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === "") continue;
    if (Array.isArray(value)) {
      if (value.length) params.set(key, value.join(","));
    } else {
      params.set(key, String(value));
    }
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

interface RequestOptions {
  method?: "GET" | "PATCH" | "POST";
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
}

export function createApiClient({ baseUrl, getToken, devRoles, fetch: fetchImpl }: ApiClientOptions): ApiClient {
  const base = baseUrl.replace(/\/+$/, "");
  const doFetch = fetchImpl ?? ((input: RequestInfo | URL, init?: RequestInit) => globalThis.fetch(input, init));

  async function request<T>(path: string, { method = "GET", query = {}, body, signal }: RequestOptions = {}): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    const token = getToken ? await getToken() : null;
    if (token) headers.Authorization = `Bearer ${token}`;
    const roles = devRoles?.();
    if (roles) headers["X-Dev-Roles"] = roles;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await doFetch(`${base}${path}${toQueryString(query)}`, {
      method,
      headers,
      signal,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) {
      let message = res.statusText || `HTTP ${res.status}`;
      try {
        const err = (await res.json()) as { error?: string };
        if (err?.error) message = err.error;
      } catch {
        // non-JSON error body
      }
      throw new ApiError(res.status, message);
    }
    return (await res.json()) as T;
  }

  const get = <T>(path: string, query: Query = {}, signal?: AbortSignal) => request<T>(path, { query, signal });
  const enc = encodeURIComponent;

  return {
    listMinicodes: (p = {}, signal) =>
      get("/minicodes", { ...filterQuery(p), sort: p.sort, top: p.top, skip: p.skip }, signal),
    search: (p, signal) => get("/search", { q: p.q, ...filterQuery(p), top: p.top, skip: p.skip }, signal),
    getMinicode: (id, signal) => get(`/minicodes/${enc(id)}`, {}, signal),
    getTaxonomy: (signal) => get("/taxonomy", {}, signal),
    me: (signal) => get("/me", {}, signal),
    listAdmin: (p = {}, signal) =>
      get("/manage/minicodes", { needsReview: p.needsReview, hidden: p.hidden, expiring: p.expiring, q: p.q, top: p.top, skip: p.skip }, signal),
    getAdmin: (id, signal) => get(`/manage/minicodes/${enc(id)}`, {}, signal),
    patchAdmin: (id, patch, signal) => request(`/manage/minicodes/${enc(id)}`, { method: "PATCH", body: patch, signal }),
    enrich: (options = {}, signal) => request("/manage/enrich", { method: "POST", body: options, signal }),
    reindex: (signal) => request("/manage/reindex", { method: "POST", body: {}, signal }),
  };
}
