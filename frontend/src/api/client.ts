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
  Transcript,
  UploadDraft,
  UploadSave,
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
  /** Per-field validation messages (e.g. from upload save). */
  readonly fields?: Record<string, string>;

  constructor(status: number, message: string, fields?: Record<string, string>) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fields = fields;
  }
}

export interface ApiClient {
  listMinicodes(params?: ListParams, signal?: AbortSignal): Promise<Page<MinicodeSummary>>;
  search(params: SearchParams, signal?: AbortSignal): Promise<SearchResponse>;
  getMinicode(id: string, signal?: AbortSignal): Promise<MinicodeDetail>;
  /** Full cue-level transcript (every phrase with its timestamp); `timed` is false for .txt uploads. */
  getTranscript(id: string, signal?: AbortSignal): Promise<Transcript>;
  getTaxonomy(signal?: AbortSignal): Promise<Taxonomy>;
  /** Signed-in user and app roles (roles are only in the API access token, so the SPA asks the API). */
  me(signal?: AbortSignal): Promise<Me>;
  listAdmin(params?: AdminListParams, signal?: AbortSignal): Promise<AdminPage>;
  getAdmin(id: string, signal?: AbortSignal): Promise<AdminDetail>;
  patchAdmin(id: string, patch: AdminPatch, signal?: AbortSignal): Promise<AdminDetail>;
  /** Re-run LLM enrichment (and index sync) for the given ids, or everything that changed when ids is omitted. */
  enrich(options?: { ids?: string[]; force?: boolean }, signal?: AbortSignal): Promise<EnrichResult>;
  reindex(signal?: AbortSignal): Promise<ReindexResult>;
  // Upload a minicode (Learning.Admin)
  createUpload(signal?: AbortSignal): Promise<UploadDraft>;
  getUpload(id: string, signal?: AbortSignal): Promise<UploadDraft>;
  cancelUpload(id: string, signal?: AbortSignal): Promise<void>;
  /** Uploads the video in `chunkBytes` pieces (Content-Range); `onProgress` gets bytes sent so far. */
  uploadVideo(id: string, file: Blob & { name: string }, chunkBytes: number, onProgress?: (sent: number) => void, signal?: AbortSignal): Promise<UploadDraft>;
  uploadTranscript(id: string, file: Blob & { name: string }, signal?: AbortSignal): Promise<UploadDraft>;
  transcribeUpload(id: string, signal?: AbortSignal): Promise<UploadDraft>;
  /** Fails with 400 (`fields.transcript`) when no transcript is attached. Context improves the AI result. */
  aiSummaryUpload(id: string, context?: { title?: string; presenter?: string; date?: string }, signal?: AbortSignal): Promise<UploadDraft>;
  saveUpload(id: string, body: UploadSave, signal?: AbortSignal): Promise<AdminDetail>;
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
  method?: "GET" | "PATCH" | "POST" | "PUT" | "DELETE";
  query?: Query;
  body?: unknown;
  /** Binary body sent as application/octet-stream instead of JSON. */
  raw?: Blob;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export function createApiClient({ baseUrl, getToken, devRoles, fetch: fetchImpl }: ApiClientOptions): ApiClient {
  const base = baseUrl.replace(/\/+$/, "");
  const doFetch = fetchImpl ?? ((input: RequestInfo | URL, init?: RequestInit) => globalThis.fetch(input, init));

  async function request<T>(
    path: string,
    { method = "GET", query = {}, body, raw, headers: extra, signal }: RequestOptions = {},
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json", ...extra };
    const token = getToken ? await getToken() : null;
    if (token) headers.Authorization = `Bearer ${token}`;
    const roles = devRoles?.();
    if (roles) headers["X-Dev-Roles"] = roles;
    if (raw !== undefined) headers["Content-Type"] = "application/octet-stream";
    else if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await doFetch(`${base}${path}${toQueryString(query)}`, {
      method,
      headers,
      signal,
      body: raw ?? (body === undefined ? undefined : JSON.stringify(body)),
    });
    if (!res.ok) {
      let message = res.statusText || `HTTP ${res.status}`;
      let fields: Record<string, string> | undefined;
      try {
        const err = (await res.json()) as { error?: string; fields?: Record<string, string> };
        if (err?.error) message = err.error;
        if (err?.fields) fields = err.fields;
      } catch {
        // non-JSON error body
      }
      throw new ApiError(res.status, message, fields);
    }
    if (res.status === 204) return undefined as T;
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  const get = <T>(path: string, query: Query = {}, signal?: AbortSignal) => request<T>(path, { query, signal });
  const enc = encodeURIComponent;

  return {
    listMinicodes: (p = {}, signal) =>
      get("/minicodes", { ...filterQuery(p), sort: p.sort, top: p.top, skip: p.skip }, signal),
    search: (p, signal) => get("/search", { q: p.q, ...filterQuery(p), top: p.top, skip: p.skip }, signal),
    getMinicode: (id, signal) => get(`/minicodes/${enc(id)}`, {}, signal),
    getTranscript: (id, signal) => get(`/minicodes/${enc(id)}/transcript`, {}, signal),
    getTaxonomy: (signal) => get("/taxonomy", {}, signal),
    me: (signal) => get("/me", {}, signal),
    listAdmin: (p = {}, signal) =>
      get(
        "/manage/minicodes",
        { needsReview: p.needsReview, hidden: p.hidden, expiring: p.expiring, origin: p.origin, q: p.q, top: p.top, skip: p.skip },
        signal,
      ),
    getAdmin: (id, signal) => get(`/manage/minicodes/${enc(id)}`, {}, signal),
    patchAdmin: (id, patch, signal) => request(`/manage/minicodes/${enc(id)}`, { method: "PATCH", body: patch, signal }),
    enrich: (options = {}, signal) => request("/manage/enrich", { method: "POST", body: options, signal }),
    reindex: (signal) => request("/manage/reindex", { method: "POST", body: {}, signal }),
    createUpload: (signal) => request("/manage/uploads", { method: "POST", body: {}, signal }),
    getUpload: (id, signal) => get(`/manage/uploads/${enc(id)}`, {}, signal),
    cancelUpload: (id, signal) => request(`/manage/uploads/${enc(id)}`, { method: "DELETE", signal }),
    uploadVideo: async (id, file, chunkBytes, onProgress, signal) => {
      const total = file.size;
      if (total === 0) throw new ApiError(400, "The video file is empty.");
      let draft: UploadDraft | undefined;
      for (let start = 0; start < total; start += chunkBytes) {
        const end = Math.min(start + chunkBytes, total);
        draft = await request<UploadDraft>(`/manage/uploads/${enc(id)}/video`, {
          method: "PUT",
          query: { fileName: file.name },
          raw: file.slice(start, end),
          headers: { "Content-Range": `bytes ${start}-${end - 1}/${total}` },
          signal,
        });
        onProgress?.(end);
      }
      return draft!;
    },
    uploadTranscript: (id, file, signal) =>
      request(`/manage/uploads/${enc(id)}/transcript`, { method: "POST", query: { fileName: file.name }, raw: file, signal }),
    transcribeUpload: (id, signal) => request(`/manage/uploads/${enc(id)}/transcribe`, { method: "POST", body: {}, signal }),
    aiSummaryUpload: (id, context = {}, signal) =>
      request(`/manage/uploads/${enc(id)}/ai-summary`, { method: "POST", body: context, signal }),
    saveUpload: (id, body, signal) => request(`/manage/uploads/${enc(id)}/save`, { method: "POST", body, signal }),
  };
}
