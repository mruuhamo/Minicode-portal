# Release runbook (portal team / operations)

This runbook covers how to set up, release, verify, roll back and operate the Minicode Learning Section in Azure.
- [environments.md](environments.md) has the per-environment differences and the OIDC details.
- [cost-estimate.md](cost-estimate.md) has the cost picture.

## 1. One-time setup (per environment)

| # | Step | Who | Details |
|---|------|-----|---------|
| 1 | Subscription and region | Cloud team | `swedencentral`. Quota for Azure OpenAI (`gpt-4.1-mini`, `text-embedding-3-large`) and an AI Search Basic tier |
| 2 | Deployment identity (OIDC) | Cloud team | App registration `minicode-deploy-<env>` with a federated credential for `repo:<org>/<repo>:environment:<env>`. It also needs **Contributor** and **Role Based Access Control Administrator** (conditioned on the roles in `infra/modules/rbac.bicep`) on the subscription |
| 3 | GitHub environments | Repo admin | Create `dev`, `prod-plan` and `prod`. Each holds the secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`. On **`prod`**, add **required reviewers** (this is the manual approval gate) and limit deployment branches/tags to `main` and `v*`. `prod-plan` has no reviewers, and only runs the what-if |
| 4 | Optional repo variables | Repo admin | `AZURE_LOCATION`, `SMOKE_TEST_SCOPE` (`api://<apiClientId>/.default`, which enables the authenticated smoke checks) and `PORTAL_ORIGIN` (enables the CORS check) |
| 5 | API app registration `minicode-api-<env>` | Entra admin | Expose the API `api://<clientId>` with the delegated scope **`Learning.Read`**. Add the app role **`Learning.Admin`** (users) and assign it to the curators. Put the client ID into `apiClientId` in `infra/env/<env>.bicepparam`. **Until this is set, the API answers 500 in Azure.** For authenticated smoke tests, add an app role that application tokens can carry, or a pre-authorised client, and grant it to the deploy identity |
| 6 | SPA app registration `minicode-spa-<env>` | Entra admin | SPA redirect URIs = the portal pages that host the Learning section. Delegated permission `Learning.Read` on the API app, with admin consent. The portal passes this client ID to its MSAL instance ([week4-frontend.md](week4-frontend.md#portal-integration-contract)) |
| 7 | Graph access `minicode-ingest-<env>` | Entra and SharePoint admins | Application permission `Sites.Selected` with admin consent, plus a `write` grant on the minicode channel site (write is needed only for admin uploads into the `uploadFolder`, default "Minicode uploads"; with `read` everything else works) ([week1-checklist.md](week1-checklist.md)). Put the site ID into `minicodeSiteId` |
| 8 | Parameters | Developer | In `infra/env/<env>.bicepparam`: `corsAllowedOrigins` (portal origins), `alertEmails` (ops mailbox) and `monthlyBudget`. Commit the changes |

## 2. Release to production

1. Merge to `main` with CI green. Before the **first** release, a human reviewer signs off the [review log](review-log.md).
2. Tag the release: `git tag v1.0.0 && git push origin v1.0.0`. Alternatively, run **Release (prod)** manually from the Actions tab.
3. The workflow [release.yml](../.github/workflows/release.yml) runs these jobs:
   - **ci**: the same jobs as the PR CI, i.e. ruff, pytest, pip-audit, frontend lint/typecheck/tests/build and npm audit.
   - **what-if**: posts the infra changes in the job summary.
   - **frontend-bundle**: uploads `learning-section-<tag>` (`dist/app` = standalone app, `dist/lib` = library for the portal).
   - **deploy**: waits for **approval**. Read the what-if summary before you approve. Then it deploys Bicep and the Functions package, and runs [scripts/smoke_test.py](../scripts/smoke_test.py).
4. Portal team: take the `dist/lib` bundle from the artifact (or build it from the tag) and release it with the portal.
5. **First release only.** After the Graph grant exists, run the backfill and enrichment once. Use either of these:
   - `POST https://<func>/api/manage/ingest?code=<function key>`, which runs ingest + enrich + index.
   - From a workstation with the same app settings and an `az login` that has the Function's roles: `python -m minicode.ingestion backfill --wait`, then `python -m minicode.enrichment run`.
6. Enable change notifications (optional; the hourly delta timer works without them):
   ```powershell
   $key = az functionapp function keys list -g rg-minicode-prod -n <func> --function-name graph_notifications --query default -o tsv
   az keyvault secret set --vault-name <kv> -n graph-notification-url --value "https://<func>.azurewebsites.net/api/graph/notifications?code=$key"
   az keyvault secret set --vault-name <kv> -n graph-client-state --value ([guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N'))
   ```
   Then set `notificationsEnabled = true` in `prod.bicepparam` and release again. Note that the subscription permission is an open question ([final-report.md](final-report.md#open-items)).

Dev deploys use **Deploy (dev)** ([deploy.yml](../.github/workflows/deploy.yml)), and only infra changes use **Infra** ([infra.yml](../.github/workflows/infra.yml)).

## 3. Smoke test

```bash
python scripts/smoke_test.py https://<func>.azurewebsites.net                       # health + "anonymous gets 401"
TOKEN=$(az account get-access-token --scope api://<apiClientId>/.default --query accessToken -o tsv)
python scripts/smoke_test.py https://<func>.azurewebsites.net --token "$TOKEN" --origin https://portal.contoso.com
python scripts/smoke_test.py http://127.0.0.1:7071 --dev                             # local AUTH_MODE=dev server
```

The script checks the following, and exit code 0 means all checks passed:
- `/api/health`, with retries while the app warms up.
- That an anonymous request gets 401.
- `/api/me`, `/api/taxonomy`, `/api/minicodes` (must not be empty), `/api/search` (with facets) and `/api/minicodes/{id}`.
- That responses carry the `X-Correlation-Id` header.
- The CORS preflight, when `--origin` is given.

## 4. Rollback

| What broke | Action |
|------------|--------|
| Backend code | Re-run **Release (prod)** from the previous tag (`workflow_dispatch` → *Use workflow from* → tag `v<previous>`), with *Deploy Bicep* unticked. The Functions package is replaced as a whole |
| Infra change | Revert the Bicep commit, tag, and release. Deployments are incremental, so resources that were *added* stay; delete them manually if needed. Data services (Cosmos, Storage, Search) are not recreated |
| Bad enrichment / tags | Correct them in the admin view (admin values always win over LLM values), or use *Re-enrich*. To rebuild the search index from Cosmos, use `POST /api/manage/reindex` or `python -m minicode.enrichment index` |
| Frontend | The portal team redeploys the previous `learning-section-<tag>` artifact |
| Notifications noisy / failing | Set `notificationsEnabled = false` and release. The hourly delta timer keeps ingesting |

## 5. Operations

**Where to look:**
- The App Insights workbook **"Minicode Learning - operations (minicode-prod)"** (or `-dev`) (in `rg-minicode-<env>`) shows API volume, failures, latency, ingestion log and search throttling.
- Every API response carries `X-Correlation-Id`, and error bodies include `correlationId`. To find a request: `requests | where customDimensions has "<id>"` / `traces | where message has "<id>"`.

**Alerts** (action group `ag-minicode-<env>` sends e-mail to `alertEmails`; prod alerts are severity 1):

| Alert | Likely cause | Action |
|-------|--------------|--------|
| API 5xx rate | `apiClientId` missing, JWKS unreachable, Cosmos/Search outage | Check the failures in the workbook and look up the correlation ID. A `503 signing keys unavailable` means Entra connectivity |
| API latency p95 | Cold starts (Flex Consumption) or slow Search | Consider always-ready instances (add `scaleAndConcurrency.alwaysReady` in `infra/modules/functionapp.bicep`) |
| Function failures | Exceptions in the timers or the queue worker | Open the exception in App Insights. Usually it is Graph throttling or permissions |
| Ingestion failures / poison | A recording failed (download, Speech, parse) or a notification failed 5× | Fix the cause, then `POST /api/manage/ingest` (it is idempotent). Messages in `minicode-changes-poison` can be deleted: the next delta sync picks up everything anyway |
| Subscription renewal failed | Graph permission, or the webhook URL/secret is wrong | Check the `graph-*` secrets. Ingestion continues via the hourly delta timer |
| Search throttling | Too many queries for the tier | Check the query volume. Add a replica or move to S1 |
| Budget (50/80/100 % actual, 100 % forecast) | Speech backlog, LLM re-runs or a tier change | See [cost-estimate.md](cost-estimate.md) |

**Routine work:**
- Weekly: review the `needsReview` items and the **Expiring soon** list in the admin view (threshold: the `expiryWarningDays` Bicep parameter / `EXPIRY_WARNING_DAYS`).
- A `sync already running` log line means the queue worker and the timer overlapped; the second run skipped (expected). A stuck lease expires after 60 s.
- Monthly: check cost and alert noise.
- Yearly: rotate `graph-client-state` (set a new value; the subscription timer recreates the subscription on its next run).

## 6. Security notes

- `AUTH_MODE=dev` is refused when running in Azure (`WEBSITE_INSTANCE_ID` is set). The Bicep always sets `AUTH_MODE=entra`.
- No secrets live in app settings: services use managed identity, and the Graph webhook values are Key Vault references.
- Findings and fixes are in [review-log.md](review-log.md).
