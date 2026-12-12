import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { ErrorMessage } from "../components/ErrorMessage";
import { ExpiryBadge } from "../components/ExpiryBadge";
import { Pagination } from "../components/Pagination";
import { useLearning, useLinks } from "../context";
import { formatDate, labelsFrom } from "../format";
import { useAsync } from "../hooks/useAsync";
import { useLabels } from "../hooks/useLabels";

const ADMIN_PAGE_SIZE = 25;

type View = "review" | "all" | "expiring" | "uploaded" | "hidden";
const VIEWS: { id: View; label: string }[] = [
  { id: "review", label: "Needs review" },
  { id: "all", label: "All" },
  { id: "expiring", label: "Expiring soon" },
  { id: "uploaded", label: "Uploaded" },
  { id: "hidden", label: "Hidden" },
];

function readView(value: string | null): View {
  return value === "all" || value === "hidden" || value === "expiring" || value === "uploaded" ? value : "review";
}

/** Admin catalogue: needs-review queue (default), all, expiring, uploaded or hidden minicodes; state lives in the URL. */
export function AdminListPage() {
  const { api } = useLearning();
  const links = useLinks();
  const labels = useLabels() ?? labelsFrom(undefined);
  const [params, setParams] = useSearchParams();
  const view = readView(params.get("view"));
  const q = params.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(params.get("page") ?? "1", 10) || 1);
  const [draft, setDraft] = useState(q);

  const key = `${view}|${q}|${page}`;
  const { data, error, loading } = useAsync(key, (signal) =>
    api.listAdmin(
      {
        needsReview: view === "review" ? true : undefined,
        hidden: view === "hidden" ? true : undefined,
        expiring: view === "expiring" ? true : undefined,
        origin: view === "uploaded" ? "upload" : undefined,
        q: q || undefined,
        top: ADMIN_PAGE_SIZE,
        skip: (page - 1) * ADMIN_PAGE_SIZE,
      },
      signal,
    ),
  );

  const update = (next: { view?: View; q?: string; page?: number }) => {
    const p = new URLSearchParams();
    const v = next.view ?? view;
    const query = next.q ?? q;
    const pg = next.page ?? 1;
    if (v !== "review") p.set("view", v);
    if (query) p.set("q", query);
    if (pg > 1) p.set("page", String(pg));
    setParams(p);
  };

  const onSearch = (e: FormEvent) => {
    e.preventDefault();
    update({ q: draft.trim() });
  };

  const countFor = (v: View) =>
    data
      ? {
          review: data.counts.needsReview,
          hidden: data.counts.hidden,
          expiring: data.counts.expiring,
          uploaded: data.counts.uploaded,
          all: data.counts.total,
        }[v]
      : undefined;

  return (
    <div className="mcl-admin">
      <header>
        <h1>Manage minicodes</h1>
        <p className="mcl-lead">
          Correct titles and tags. Your edits always win over the AI enrichment, also when a recording is re-enriched.
        </p>
      </header>
      <div className="mcl-admin__toolbar">
        <div role="group" aria-label="Show" className="mcl-segmented">
          {VIEWS.map((v) => {
            const count = countFor(v.id);
            return (
              <button
                key={v.id}
                type="button"
                className="mcl-button"
                aria-pressed={view === v.id}
                onClick={() => update({ view: v.id })}
              >
                {v.label}
                {count !== undefined && <span className="mcl-facet__count"> ({count})</span>}
              </button>
            );
          })}
        </div>
        <form role="search" className="mcl-searchbox" onSubmit={onSearch}>
          <label htmlFor="mcl-admin-q" className="mcl-visually-hidden">
            Filter by title or presenter
          </label>
          <input
            id="mcl-admin-q"
            type="search"
            value={draft}
            placeholder="Title or presenter"
            onChange={(e) => setDraft(e.target.value)}
          />
          <button type="submit" className="mcl-button mcl-button--primary">
            Filter
          </button>
        </form>
      </div>
      <h2 className="mcl-results__count" aria-live="polite">
        {loading ? "Loading..." : data ? `${data.count} ${data.count === 1 ? "minicode" : "minicodes"}` : ""}
      </h2>
      {error && <ErrorMessage error={error} />}
      {data && data.items.length === 0 && (
        <p className="mcl-empty">{view === "review"
            ? "Nothing needs review right now."
            : view === "expiring"
              ? `No recordings expire within ${data.counts.expiryWarningDays ?? 30} days.`
              : view === "uploaded"
                ? "No uploaded minicodes yet."
                : "No minicodes match."}</p>
      )}
      {data && data.items.length > 0 && (
        <div className="mcl-tablewrap">
          <table className="mcl-table">
            <caption className="mcl-visually-hidden">Minicodes</caption>
            <thead>
              <tr>
                <th scope="col">Title</th>
                <th scope="col">Presenter</th>
                <th scope="col">Date</th>
                <th scope="col">Topics</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((row) => (
                <tr key={row.id}>
                  <th scope="row">
                    <Link to={links.adminEdit(row.id)}>{row.title ?? row.id}</Link>
                    {row.rawTitle && row.rawTitle !== row.title && <div className="mcl-admin__raw">{row.rawTitle}</div>}
                  </th>
                  <td>{row.presenter ?? "-"}</td>
                  <td>
                    {formatDate(row.date) ?? "-"} <ExpiryBadge item={row} />
                  </td>
                  <td>{row.topics.map((t) => labels.topic(t)).join(", ") || "-"}</td>
                  <td>
                    <ul className="mcl-badges">
                      {row.reviewReasons.map((r) => (
                        <li key={r} className="mcl-badge mcl-badge--warn">
                          {r}
                        </li>
                      ))}
                      {row.origin === "upload" && <li className="mcl-badge mcl-badge--upload">uploaded</li>}
                      {row.hidden && <li className="mcl-badge">hidden</li>}
                      {row.overriddenFields.length > 0 && (
                        <li className="mcl-badge mcl-badge--edited">edited: {row.overriddenFields.join(", ")}</li>
                      )}
                      {!row.needsReview && !row.hidden && row.overriddenFields.length === 0 && row.origin !== "upload" && (
                        <li className="mcl-badge mcl-badge--ok">ok</li>
                      )}
                    </ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && <Pagination page={page} pageSize={ADMIN_PAGE_SIZE} count={data.count} onPage={(p) => update({ page: p })} />}
    </div>
  );
}
