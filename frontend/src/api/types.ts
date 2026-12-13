// Types mirroring the week 3 Search API (backend/minicode/api/routes.py, backend/minicode/search/service.py).

/** Teams recording auto-expiry (SharePoint `_ExpirationDate`); status is set within EXPIRY_WARNING_DAYS. */
export interface Expiry {
  expiresAt?: string | null;
  expiryStatus?: "expiring" | "expired" | null;
  expiresInDays?: number | null;
}

export interface MinicodeSummary extends Expiry {
  id: string;
  title: string;
  summary: string | null;
  presenter: string | null;
  date: string | null; // YYYY-MM-DD
  topics: string[];
  contentType: string | null;
  level: number | null;
  language: string | null;
  keywords: string[];
  webUrl: string | null;
  durationSeconds: number | null;
}

export interface Chapter {
  start: number;
  end: number;
  startLabel: string;
  speakers: string[];
  preview: string;
  url: string | null;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  /** null for untimed (.txt) transcripts. */
  startLabel: string | null;
  speaker: string | null;
  text: string;
}

export interface Transcript {
  id: string;
  source: string | null;
  language: string | null;
  /** false for .txt uploads: no timestamps, so no seeking. */
  timed: boolean;
  segments: TranscriptSegment[];
}

export interface MinicodeDetail extends MinicodeSummary {
  /** 3-5 key takeaways (AI-generated or admin-corrected); empty before enrichment. */
  takeaways: string[];
  recordedAt: string | null;
  /** Stream (SharePoint) iframe player URL; null when the item has no listItemUniqueId. */
  embedUrl: string | null;
  transcriptSource: string | null;
  /** False for a plain-text transcript upload: no timestamps, so no jump-to-time links. Missing = true. */
  hasTimestamps?: boolean;
  /** "teams" (Recordings folder, ingested automatically) or "upload" (added on the admin Upload page). */
  origin?: "teams" | "upload";
  chunkCount: number | null;
  chapters: Chapter[];
}

export interface ChunkHit {
  chunkId: string;
  start: number;
  end: number;
  startLabel: string;
  speakers: string[];
  /** Fragments with `<em>` markers from the search engine; render with <Highlight>, never as raw HTML. */
  highlights: string[];
  text: string | null;
  /** False for chunks of an untimed (plain-text) transcript: show no time link. Missing = true. */
  timed?: boolean;
  url: string | null;
}

export interface SearchItem extends MinicodeSummary {
  score: number;
  matchedSummary: boolean;
  hits: ChunkHit[];
}

export interface FacetValue<T = string> {
  value: T;
  count: number;
}

export interface Facets {
  topics?: FacetValue[];
  contentType?: FacetValue[];
  level?: FacetValue<number>[];
  presenter?: FacetValue[];
  language?: FacetValue[];
  year?: FacetValue<number | string>[];
}

export interface Page<T> {
  items: T[];
  count: number;
  top: number;
  skip: number;
  facets: Facets;
}

export interface SearchResponse extends Page<SearchItem> {
  query: string;
}

export interface TaxonomyTag {
  id: string;
  label: string;
}

export interface Taxonomy {
  topic: TaxonomyTag[];
  content_type: TaxonomyTag[];
  level: TaxonomyTag[];
  version: string | number;
}

export type SortOrder = "date" | "+date" | "title" | "level";

export interface MinicodeFilters {
  tags?: string[];
  presenter?: string[];
  contentType?: string[];
  level?: number[];
  language?: string[];
  from?: string;
  to?: string;
}

export interface ListParams extends MinicodeFilters {
  sort?: SortOrder;
  top?: number;
  skip?: number;
}

export interface SearchParams extends MinicodeFilters {
  q: string;
  top?: number;
  skip?: number;
}

// --- week 5: current user and admin endpoints (/api/me, /api/manage/*) ---------------------------

export interface Me {
  name: string;
  roles: string[];
  isAdmin: boolean;
  adminRole: string;
  /** True when the API runs with AUTH_MODE=dev (no Entra). */
  isDev: boolean;
}

export interface AdminRow extends Expiry {
  id: string;
  title: string | null;
  rawTitle: string | null;
  presenter: string | null;
  date: string | null;
  topics: string[];
  contentType: string | null;
  level: number | null;
  hidden: boolean;
  origin?: "teams" | "upload";
  overriddenFields: string[];
  needsReview: boolean;
  reviewReasons: string[];
  enrichedAt: string | null;
  model: string | null;
}

export interface AdminListParams {
  needsReview?: boolean;
  hidden?: boolean;
  /** Only recordings that expire within the warning window (soonest first). */
  expiring?: boolean;
  /** Only minicodes added on the Upload page ("upload") or ingested from Teams ("teams"). */
  origin?: "upload" | "teams";
  q?: string;
  top?: number;
  skip?: number;
}

export interface AdminPage {
  count: number;
  counts: { total: number; needsReview: number; hidden: number; expiring?: number; uploaded?: number; expiryWarningDays?: number };
  items: AdminRow[];
}

export interface AuditEntry {
  id: string;
  recordingId: string;
  at: string;
  user: string;
  changes: Record<string, { from: unknown; to: unknown }>;
}

export interface EnrichmentMeta {
  model?: string;
  provider?: string;
  enrichedAt?: string;
  needsReview?: boolean;
  [key: string]: unknown;
}

/** Fields an admin may override; `null` in a patch removes the override (the field reverts to the LLM value). */
export interface AdminPatch {
  title?: string | null;
  summary?: string | null;
  takeaways?: string[] | null;
  presenter?: string | null;
  date?: string | null;
  topics?: string[] | null;
  contentType?: string | null;
  level?: number | null;
  keywords?: string[] | null;
  hidden?: boolean | null;
}

export interface AdminDetail extends MinicodeDetail {
  rawTitle: string | null;
  organizer: string | null;
  hidden: boolean;
  overrides: AdminPatch;
  overriddenFields: string[];
  /** Raw LLM output (snake_case keys, e.g. `content_type`); null before enrichment. */
  llm: Record<string, unknown> | null;
  enrichment: EnrichmentMeta | null;
  enrichmentError: string | null;
  audit: AuditEntry[];
}

export interface EnrichResult {
  enrichment: Record<string, unknown>;
  index: Record<string, unknown>;
}

export interface ReindexResult {
  index: Record<string, unknown>;
}

// --- upload a minicode (/api/manage/uploads) ------------------------------------------------------

export interface UploadVideo {
  fileName: string;
  size: number;
  received: number;
  complete: boolean;
  /** Drive item id once the upload is complete; it becomes the minicode id. */
  itemId?: string | null;
  webUrl?: string | null;
  embedUrl?: string | null;
  contentType?: string | null;
}

export interface UploadTranscript {
  status: "none" | "transcribing" | "ready" | "failed";
  fileName?: string | null;
  source?: string;
  cueCount?: number;
  /** False for plain text without timestamps. */
  timed?: boolean;
  language?: string | null;
  duration?: number;
  error?: string;
  startedAt?: string;
  preview?: { start: number; startLabel: string | null; speaker: string | null; text: string }[];
}

export interface UploadAi {
  summary: string | null;
  takeaways: string[];
  title: string | null;
  presenter: string | null;
  topics: string[];
  contentType: string | null;
  level: number | null;
  model: string;
  needsReview: boolean;
  generatedAt: string;
}

export interface UploadDraft {
  id: string;
  createdBy: string | null;
  createdAt: string;
  video: UploadVideo | null;
  transcript: UploadTranscript;
  ai: UploadAi | null;
  maxVideoBytes: number;
  /** Chunk size for PUT .../video (a multiple of 320 KiB, as Graph upload sessions require). */
  chunkBytes: number;
  /** SharePoint folder the video is stored in. */
  folder: string;
}

export interface UploadSave {
  title: string;
  presenter: string;
  date: string;
  topics: string[];
  contentType: string;
  level: number | null;
  summary: string;
  takeaways?: string[];
}
