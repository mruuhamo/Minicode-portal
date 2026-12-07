# Week 6 code review log

Review scope: the backend (`backend/`, Python Functions + local dev server), the frontend (`frontend/`), the workflows
and the Bicep. The review combined an AI security review with a manual pass over auth, input validation, secrets, CORS,
SSRF, the Graph webhook, error handling, logging and dependencies. A human reviewer should still sign off on this log
before the production release ([runbook](runbook.md#2-release-to-production), open item 20 in the [final report](final-report.md#open-items)).

## Findings and fixes

| # | Severity | Area | Finding | Fix | Test |
|---|----------|------|---------|-----|------|
| 1 | Medium | `api/auth.py` | `AUTH_MODE=dev` (auth disabled, everyone admin) was only refused when `MINICODE_ENVIRONMENT=prod`. A misconfigured dev/test Function App in Azure would serve an open admin API. | `build_authenticator` also refuses dev mode when `WEBSITE_INSTANCE_ID` is set, i.e. on any Azure-hosted Function App. | `test_dev_auth_refused_when_running_in_azure` |
| 2 | Low | `ingestion/http.py`, `audio.py` | `HttpError` messages and ffmpeg stderr contained full URLs, including SAS tokens / `tempauth` download links, which then reached App Insights logs. | New `redact_url()` strips query strings in `HttpError` and in ffmpeg error output. | `test_http_errors_redact_query_strings` |
| 3 | Low | `api/routes.py` | `tags`, `presenter` and `language` filters had no count or length limits (large OData filters, AI Search 400s surfacing as 500). | At most 20 values of up to 200 characters, else 400. AI Search 400s now map to `400 invalid query`, other upstream errors to 502. | `test_filter_values_are_bounded`, `test_upstream_errors_are_mapped` |
| 4 | Low | `enrichment/repository.py` | Admin PATCH accepted unlimited `keywords`, including blank values. | At most 20 keywords of up to 100 characters; blanks are dropped. | `test_admin_patch_limits_keywords` |
| 5 | Low | `api/auth.py` | When the JWKS endpoint was down, every request retried the fetch (latency and a request storm). | Failed refreshes back off for `min_refresh` (5 min). Cached keys stay in use, and requests without keys get a 503. | `test_jwks_failure_backs_off` |
| 6 | Low | `backend/requirements*.txt` | Dependencies were `>=` ranges, so builds weren't reproducible and new releases weren't audited. | Exact pins. `pip-audit` and `npm audit --audit-level=high` added to CI. | CI |
| 7 | Low | `ingestion/notifications.py` | Notifications from a stale or foreign subscription that knows the `clientState` triggered syncs. | The worker skips messages whose `subscriptionId` isn't the stored current subscription. The hourly delta timer remains the safety net. | `test_worker_ignores_unknown_subscription` |
| 8 | Low | `api/__main__.py` (local only) | The dev server (admin by default) accepted cross-site `text/plain` / form POSTs from any website open in the developer's browser (CSRF). | POST/PATCH require `Content-Type: application/json`, which forces a CORS preflight. Otherwise the server returns 415. | `test_dev_server_requires_json_for_writes` |
| 9 | Low | `frontend/package-lock.json` | `npm audit` flagged `cross-spawn` (critical) and `minimatch` (low). Both are in the dev toolchain only (ESLint) and aren't shipped in the bundle. | `npm audit fix` (lockfile only). `npm audit` now reports 0 vulnerabilities. | `npm audit` |
| 10 | Info | `api/routes.py` | Error responses couldn't be correlated with logs. | Each API response carries `X-Correlation-Id`: the caller's `X-Correlation-Id` / `x-ms-client-request-id` if safe, else a new id. Error bodies include `correlationId`, and API logs include `[cid]`. App Insights also correlates by `operation_Id`. | `test_correlation_id_is_echoed_or_generated` |

`pip-audit -r backend/requirements.txt` reports no known vulnerabilities.

## Checked and fine

These areas were reviewed and needed no change:

- **JWT validation:**
  - RS256 only, signature checked via JWKS.
  - `exp`, `nbf`, `iat`, `iss`, `aud` and `tid` are required and checked.
  - `Learning.Read` scope (or an app role) is required.
  - `Learning.Admin` is enforced on every `/api/manage/*` route.
- **OData filters:** search filters quote values with `''` doubling. Paging (`top` ≤ 100, `skip` ≥ 0), dates and taxonomy values are validated. Free text is capped at 300 characters.
- **Storage paths:** blob names go through `_safe_name`, and local storage can't escape its root.
- **Secrets:**
  - Key Vault references are used for the Graph client state and notification URL. Azure OpenAI, Speech, AI Search and Cosmos use Entra ID (managed identity); no keys are stored. `AZURE_OPENAI_API_KEY` / `CLAUDE_API_KEY` exist only as optional local settings for the comparison harness and are never set by the Bicep.
  - App Insights and Storage have local (key) auth disabled, and the managed identity is used everywhere.
  - No secrets are in the repo (see the secret scan below).
- **Graph webhook:**
  - The validationToken echo is plain text only.
  - `clientState` is compared in constant time.
  - The webhook only enqueues, needs a function key, and doesn't persist `clientState`.
- **CORS:** a single allowed origin per environment (`corsAllowedOrigins`), with no wildcard.
- **SSRF:** outbound hosts are fixed (Graph, Speech, AI Search, OpenAI/Foundry endpoints from settings). The only URLs taken from upstream are Graph download URLs and Speech result URLs, which aren't user-controllable through the API.
- **Frontend:**
  - Search highlights are rendered as React text nodes; there's no `dangerouslySetInnerHTML`.
  - MSAL uses `sessionStorage`.
  - Video embed URLs come only from API data, and only `https:` URLs are framed (`withStartTime` returns `about:blank` otherwise; added in this review). The iframe isn't sandboxed, because the SharePoint player needs scripts, same-origin storage and popups.

## Secret scan

`git grep` over the full history checked these patterns:

- `AccountKey=`, `SharedAccessSignature`, `sig=`
- `-----BEGIN`, `client_secret`
- `sk-`, `ghp_`, `xox`
- `DefaultEndpointsProtocol`, `InstrumentationKey=`

No real secrets were found. The only matches are the test fixtures' fake values, such as the `sig=secret` strings in the tests, and the test RSA keys generated at runtime. `.gitignore` covers `.env*`, `local.settings.json`, the data directories and build output.
