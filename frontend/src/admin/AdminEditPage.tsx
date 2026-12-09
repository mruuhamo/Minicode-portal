import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import type { AdminDetail, AdminPatch, Taxonomy } from "../api/types";
import { ErrorMessage } from "../components/ErrorMessage";
import { useLearning, useLinks } from "../context";
import { formatDate, labelsFrom, type Labels } from "../format";
import { useAsync } from "../hooks/useAsync";

type Field = "title" | "summary" | "takeaways" | "presenter" | "date" | "topics" | "contentType" | "level" | "hidden";

interface FormState {
  title: string;
  summary: string;
  /** one takeaway per line */
  takeaways: string;
  presenter: string;
  date: string;
  topics: string[];
  contentType: string;
  level: string;
  hidden: boolean;
}

const LABELS: Record<Field, string> = {
  title: "Title",
  summary: "Summary",
  takeaways: "Key takeaways",
  presenter: "Presenter",
  date: "Date",
  topics: "Topics",
  contentType: "Content type",
  level: "Level",
  hidden: "Hidden",
};

// API field -> key in the raw LLM output
const LLM_KEY: Partial<Record<Field, string>> = {
  title: "title",
  summary: "summary",
  takeaways: "takeaways",
  presenter: "presenter",
  date: "date",
  topics: "topics",
  contentType: "content_type",
  level: "level",
};

const MAX_TAKEAWAYS = 8;
const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);

function toForm(d: AdminDetail): FormState {
  return {
    title: d.title ?? "",
    summary: d.summary ?? "",
    takeaways: (d.takeaways ?? []).join("\n"),
    presenter: d.presenter ?? "",
    date: (d.date ?? "").slice(0, 10),
    topics: [...d.topics],
    contentType: d.contentType ?? "",
    level: d.level == null ? "" : String(d.level),
    hidden: d.hidden,
  };
}

/** Only the fields the admin actually changed become overrides. */
function diffForm(before: FormState, after: FormState): { patch: AdminPatch; errors: string[] } {
  const patch: AdminPatch = {};
  const errors: string[] = [];
  for (const key of ["title", "summary", "presenter"] as const) {
    const value = after[key].trim();
    if (value === before[key].trim()) continue;
    if (!value) errors.push(`${LABELS[key]} can't be empty. Use "Revert to AI value" to drop your correction.`);
    else patch[key] = value;
  }
  if (after.date !== before.date) {
    if (!after.date) errors.push("Date can't be empty.");
    else patch.date = after.date;
  }
  const takeaways = lines(after.takeaways);
  if (takeaways.join("\n") !== lines(before.takeaways).join("\n")) {
    if (takeaways.length === 0) errors.push(`${LABELS.takeaways} can't be empty. Use "Revert to AI value" to drop your correction.`);
    else if (takeaways.length > MAX_TAKEAWAYS) errors.push(`At most ${MAX_TAKEAWAYS} key takeaways.`);
    else patch.takeaways = takeaways;
  }
  if ([...after.topics].sort().join() !== [...before.topics].sort().join()) {
    if (after.topics.length === 0) errors.push("Choose at least one topic.");
    else patch.topics = after.topics;
  }
  if (after.contentType !== before.contentType && after.contentType) patch.contentType = after.contentType;
  if (after.level !== before.level && after.level) patch.level = Number(after.level);
  if (after.hidden !== before.hidden) patch.hidden = after.hidden;
  return { patch, errors };
}

function show(value: unknown, field: Field, labels: Labels): string {
  if (value === null || value === undefined || value === "") return "-";
  if (field === "topics" && Array.isArray(value)) return value.map((t) => labels.topic(String(t))).join(", ") || "-";
  if (field === "takeaways" && Array.isArray(value)) return value.map(String).join(" • ") || "-";
  if (field === "contentType") return labels.contentType(String(value));
  if (field === "level") return labels.level(value as number);
  if (field === "date") return formatDate(String(value)) ?? String(value);
  if (field === "hidden") return value ? "yes" : "no";
  return String(value);
}

export function AdminEditPage() {
  const { id = "" } = useParams();
  const { api, taxonomy } = useLearning();
  const [reload, setReload] = useState(0);
  // lives here, not in the form: the form remounts with fresh values after every save
  const [notice, setNotice] = useState("");
  const loaded = useAsync(`admin:${id}:${reload}`, (signal) => api.getAdmin(id, signal));
  const tax = useAsync("taxonomy", () => taxonomy());

  // the latest server copy: from the GET, or from a PATCH response
  const [current, setCurrent] = useState<{ detail: AdminDetail; rev: number } | undefined>();
  const [seen, setSeen] = useState<AdminDetail | undefined>();
  if (loaded.data && loaded.data !== seen) {
    setSeen(loaded.data);
    setCurrent((c) => ({ detail: loaded.data!, rev: (c?.rev ?? 0) + 1 }));
  }
  const links = useLinks();

  return (
    <div className="mcl-admin">
      <nav aria-label="Breadcrumb" className="mcl-breadcrumb">
        <Link to={links.admin()}>← Manage minicodes</Link>
      </nav>
      {loaded.loading && !current && (
        <p className="mcl-status" role="status">
          Loading...
        </p>
      )}
      {loaded.error && <ErrorMessage error={loaded.error} />}
      {current && tax.data && (
        <EditForm
          key={current.rev}
          detail={current.detail}
          taxonomy={tax.data}
          notice={notice}
          setNotice={setNotice}
          onSaved={(detail) => setCurrent((c) => ({ detail, rev: (c?.rev ?? 0) + 1 }))}
          onReload={() => setReload((r) => r + 1)}
        />
      )}
      {tax.error && <ErrorMessage error={tax.error} />}
    </div>
  );
}

function EditForm({
  detail,
  taxonomy,
  notice: status,
  setNotice: setStatus,
  onSaved,
  onReload,
}: {
  detail: AdminDetail;
  taxonomy: Taxonomy;
  notice: string;
  setNotice: (s: string) => void;
  onSaved: (d: AdminDetail) => void;
  onReload: () => void;
}) {
  const { api } = useLearning();
  const links = useLinks();
  const labels = labelsFrom(taxonomy);
  const initial = toForm(detail);
  const [form, setForm] = useState<FormState>(initial);
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [failure, setFailure] = useState<Error | undefined>();

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setForm((f) => ({ ...f, [key]: value }));
  const overridden = new Set(detail.overriddenFields);

  async function run(label: string, action: () => Promise<string>) {
    setBusy(true);
    setFailure(undefined);
    setStatus(`${label}...`);
    try {
      setStatus(await action());
    } catch (e) {
      setStatus("");
      setFailure(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusy(false);
    }
  }

  const save = (patch: AdminPatch, message: string) =>
    run("Saving", async () => {
      const saved = await api.patchAdmin(detail.id, patch);
      onSaved(saved);
      return message;
    });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const { patch, errors: problems } = diffForm(initial, form);
    setErrors(problems);
    if (problems.length) return;
    if (Object.keys(patch).length === 0) {
      setStatus("No changes to save.");
      return;
    }
    void save(patch, `Saved: ${Object.keys(patch).map((k) => LABELS[k as Field].toLowerCase()).join(", ")}.`);
  };

  const fieldNote = (field: Field) => {
    const llmKey = LLM_KEY[field];
    return (
      <div className="mcl-field__note">
        {llmKey && (
          <span>
            AI value: <span className="mcl-field__ai">{detail.llm ? show(detail.llm[llmKey], field, labels) : "not enriched yet"}</span>
          </span>
        )}
        {overridden.has(field) && (
          <>
            <span className="mcl-badge mcl-badge--edited">edited by admin</span>
            <button
              type="button"
              className="mcl-linkbutton"
              disabled={busy}
              onClick={() => void save({ [field]: null }, `${LABELS[field]} reverted to the AI value.`)}
            >
              Revert {LABELS[field].toLowerCase()} to AI value
            </button>
          </>
        )}
      </div>
    );
  };

  const enrichment = detail.enrichment;

  return (
    <article aria-labelledby="mcl-admin-title">
      <h1 id="mcl-admin-title">{detail.title ?? detail.id}</h1>
      <dl className="mcl-admin__facts">
        <dt>Original title</dt>
        <dd>{detail.rawTitle ?? "-"}</dd>
        <dt>Organizer</dt>
        <dd>{detail.organizer ?? "-"}</dd>
        <dt>Enrichment</dt>
        <dd>
          {enrichment
            ? `${enrichment.model ?? "unknown model"}, ${enrichment.enrichedAt ?? ""}${enrichment.needsReview ? " (flagged for review)" : ""}`
            : "not enriched yet"}
        </dd>
        {detail.enrichmentError && (
          <>
            <dt>Last error</dt>
            <dd>{detail.enrichmentError}</dd>
          </>
        )}
      </dl>
      <p>
        {!detail.hidden && <Link to={links.detail(detail.id)}>View in the Learning section</Link>}
      </p>

      <form className="mcl-form" onSubmit={onSubmit} aria-describedby="mcl-form-help" noValidate>
        <p id="mcl-form-help" className="mcl-field__note">
          Changed fields are saved as admin corrections and are kept when the recording is re-enriched.
        </p>
        <div className="mcl-field">
          <label htmlFor="mcl-f-title">Title</label>
          <input id="mcl-f-title" value={form.title} maxLength={200} onChange={(e) => set("title", e.target.value)} />
          {fieldNote("title")}
        </div>
        <div className="mcl-field">
          <label htmlFor="mcl-f-summary">Summary</label>
          <textarea
            id="mcl-f-summary"
            rows={5}
            maxLength={2000}
            value={form.summary}
            onChange={(e) => set("summary", e.target.value)}
          />
          {fieldNote("summary")}
        </div>
        <div className="mcl-field">
          <label htmlFor="mcl-f-takeaways">Key takeaways (one per line)</label>
          <textarea
            id="mcl-f-takeaways"
            rows={5}
            maxLength={2500}
            value={form.takeaways}
            onChange={(e) => set("takeaways", e.target.value)}
          />
          {fieldNote("takeaways")}
        </div>
        <div className="mcl-field-row">
          <div className="mcl-field">
            <label htmlFor="mcl-f-presenter">Presenter</label>
            <input id="mcl-f-presenter" value={form.presenter} maxLength={200} onChange={(e) => set("presenter", e.target.value)} />
            {fieldNote("presenter")}
          </div>
          <div className="mcl-field">
            <label htmlFor="mcl-f-date">Date</label>
            <input id="mcl-f-date" type="date" value={form.date} onChange={(e) => set("date", e.target.value)} />
            {fieldNote("date")}
          </div>
        </div>
        <fieldset className="mcl-field mcl-topics">
          <legend>Topics</legend>
          <div className="mcl-topics__grid">
            {taxonomy.topic.map((t) => (
              <label key={t.id} className="mcl-check">
                <input
                  type="checkbox"
                  checked={form.topics.includes(t.id)}
                  onChange={(e) =>
                    set("topics", e.target.checked ? [...form.topics, t.id] : form.topics.filter((x) => x !== t.id))
                  }
                />
                {t.label}
              </label>
            ))}
          </div>
          {fieldNote("topics")}
        </fieldset>
        <div className="mcl-field-row">
          <div className="mcl-field">
            <label htmlFor="mcl-f-type">Content type</label>
            <select id="mcl-f-type" value={form.contentType} onChange={(e) => set("contentType", e.target.value)}>
              {!form.contentType && <option value="">-</option>}
              {taxonomy.content_type.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </select>
            {fieldNote("contentType")}
          </div>
          <div className="mcl-field">
            <label htmlFor="mcl-f-level">Level</label>
            <select id="mcl-f-level" value={form.level} onChange={(e) => set("level", e.target.value)}>
              {!form.level && <option value="">-</option>}
              {taxonomy.level.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </select>
            {fieldNote("level")}
          </div>
        </div>
        <div className="mcl-field">
          <label className="mcl-check">
            <input type="checkbox" checked={form.hidden} onChange={(e) => set("hidden", e.target.checked)} />
            Hide from the Learning section (e.g. not a minicode, or the presenter asked to remove it)
          </label>
          {fieldNote("hidden")}
        </div>
        {errors.length > 0 && (
          <ul className="mcl-error" role="alert">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        )}
        <div className="mcl-form__actions">
          <button type="submit" className="mcl-button mcl-button--primary" disabled={busy}>
            Save changes
          </button>
          <button type="button" className="mcl-button" disabled={busy} onClick={() => setForm(initial)}>
            Reset form
          </button>
          <button
            type="button"
            className="mcl-button"
            disabled={busy}
            onClick={() =>
              void run("Re-enriching", async () => {
                await api.enrich({ ids: [detail.id], force: true });
                onReload();
                return "Re-enriched with the AI model; your corrections were kept.";
              })
            }
          >
            Re-enrich with AI
          </button>
          <button
            type="button"
            className="mcl-button"
            disabled={busy}
            onClick={() =>
              void run("Reindexing", async () => {
                const res = await api.reindex();
                return `Search index synced (${summarize(res.index)}).`;
              })
            }
          >
            Reindex search
          </button>
        </div>
        <p className="mcl-status" role="status" aria-live="polite">
          {status}
        </p>
        {failure && <ErrorMessage error={failure} />}
      </form>

      <section aria-labelledby="mcl-audit-heading">
        <h2 id="mcl-audit-heading">Change history</h2>
        {detail.audit.length === 0 ? (
          <p className="mcl-empty">No admin changes yet.</p>
        ) : (
          <div className="mcl-tablewrap">
            <table className="mcl-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">Changes</th>
                </tr>
              </thead>
              <tbody>
                {[...detail.audit].reverse().map((a) => (
                  <tr key={a.id}>
                    <td>{a.at.replace("T", " ").replace(/\+00:00$/, " UTC")}</td>
                    <td>{a.user}</td>
                    <td>
                      <ul className="mcl-audit">
                        {Object.entries(a.changes).map(([field, c]) => (
                          <li key={field}>
                            <strong>{LABELS[field as Field] ?? field}</strong>: {show(c.from, field as Field, labels)} →{" "}
                            {show(c.to, field as Field, labels)}
                          </li>
                        ))}
                      </ul>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </article>
  );
}

function summarize(index: Record<string, unknown>): string {
  const parts = Object.entries(index)
    .filter(([, v]) => typeof v === "number")
    .map(([k, v]) => `${k} ${String(v)}`);
  return parts.join(", ") || "done";
}
