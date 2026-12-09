# Week 5 - Process & pilot

Week 5 adds four things:

- the **admin view**;
- **automatic ingestion** of new minicodes through Graph change notifications;
- the **publishing process** for presenters;
- the **pilot kit**.

Everything runs locally against the mock cloud, like weeks 2-4.

| Deliverable | Where |
|---|---|
| Admin view (Learning.Admin only) | `frontend/src/admin/`, served at `<basePath>/admin` |
| Change notifications → queue → delta sync, plus subscription renewal | `backend/minicode/ingestion/notifications.py`, `backend/function_app.py` |
| Bicep: notification queue and app settings | `infra/modules/storage.bicep`, `infra/main.bicep` |
| Process for presenters and organizers | [minicode-process.md](minicode-process.md) |
| Pilot kit | [pilot-plan.md](pilot-plan.md), [pilot-feedback-form.md](pilot-feedback-form.md), [pilot-feedback-log.md](pilot-feedback-log.md) |
| In-app feedback button and usage telemetry hook | `feedbackUrl` / `onTelemetry` props (see below) |

## Screenshots

| Admin list (all view) | Admin edit, after a title correction |
|---|---|
| ![Admin list](screenshots/admin-list.png) | ![Admin edit](screenshots/admin-edit.png) |

`npm run screenshots` in `frontend/` regenerates these along with the week 4 shots. It needs the API and Vite running, as in [week 4](week4-frontend.md#local-full-stack-demo).

## Admin view

- **Access:** the **Admin** link and routes show only when `GET /api/me` returns `isAdmin: true`, which means the token has the `Learning.Admin` app role. The API enforces the role on every `/api/manage/*` endpoint, so the UI check is only for convenience.
- **List** (`/admin`):
  - Three views: *Needs review* (the default), *All* and *Hidden*, each with a count.
  - A filter on title or presenter. Filters live in the URL (`?view=&q=&page=`).
  - Backed by `GET /api/manage/minicodes?needsReview=&hidden=&q=&top=&skip=`. The response includes overall `counts` for the view buttons, and per-row `reviewReasons`.
- **Edit** (`/admin/minicodes/:id`):
  - Fields: title, summary, presenter, date, topics (checkboxes limited to the taxonomy), content type, level, and *hidden*.
  - Each field shows the **AI value** next to it, and an *edited by admin* badge when an override exists. *Revert to AI value* sends `null` for that field.
  - Only changed fields are sent in `PATCH /api/manage/minicodes/{id}`. Admin values always win over re-enrichment (week 3 rule).
  - *Re-enrich with AI* calls `POST /api/manage/enrich {ids:[id], force:true}`, and *Reindex search* calls `POST /api/manage/reindex`.
  - The **change history** shows the last 20 audit entries, with who changed what and when.
- **Needs review:** an item needs review when it is not enriched yet, when enrichment failed, or when the LLM output had low confidence or was invalid (week 3 `needsReview`). Running *Re-enrich with AI* again after fixing the cause clears the flag.
- **Library export:** the admin view lives inside the same `<LearningSection>` component, so the portal gets it automatically at `basePath + "/admin"`.

### Dev-mode role toggle

When the backend runs with `AUTH_MODE=dev`, the standalone app shows a **Dev role** select (*Admin* / *Reader*).

- *Reader* sends `X-Dev-Roles: none`, which the dev authenticator honours, so you can check how a normal employee sees the app.
- The choice is kept in `sessionStorage` (`mcl-dev-role`).
- Library hosts enable the toggle with `devRoleToggle`. Never enable it in production: with real Entra tokens the header is ignored anyway.

## Automatic ingestion of new minicodes

```mermaid
sequenceDiagram
    participant T as subscription_timer (every 12 h)
    participant G as Microsoft Graph
    participant W as graph_notifications (HTTP, function key)
    participant Q as Storage queue minicode-changes
    participant S as notification_worker (queue trigger)
    participant H as hourly ingest timer (safety net)
    T->>G: create / renew subscription on /drives/{id}/root (changeType=updated, 29 days)
    G->>W: POST ?validationToken=... (create / renew)
    W-->>G: 200 text/plain echo (within 10 s)
    Note over G: presenter's recording lands in the Recordings folder
    G->>W: POST notification {clientState, subscriptionId}
    W->>W: check clientState (constant-time), known subscription
    W->>Q: 1 message per call {receivedAt, reason}
    W-->>G: 202 immediately
    Q->>S: message
    S->>S: skip if a sync started after receivedAt (coalescing)
    S->>G: delta sync (week 2 incremental)
    S->>S: enrich + index new recordings (week 3)
    H->>G: delta sync every hour (catches missed notifications)
```

Design notes:

- **Webhook stays tiny.** It doesn't process anything inline. It validates, enqueues one message and returns 202, which keeps it far below Graph's response-time limit. The queue's retry and poison handling cover worker failures.
- **Coalescing.** Uploading one recording fires several notifications (the video, the transcript, metadata updates). The worker records `state/last-sync.json`, and drops any message whose `receivedAt` is earlier than the start of the last sync. A burst therefore costs one delta sync.
- **Lifecycle notifications.** `subscriptionRemoved` and `reauthorizationRequired` recreate or renew the subscription. `missed` triggers a sync.
- **Renewal.** `SubscriptionManager.ensure()` runs every 12 hours. It creates the subscription if it's missing, renews it when less than 3 days remain, and recreates it after a 404. Drive subscriptions live at most 42,300 minutes (about 29 days). The state is kept in `state/subscription.json` in the inventory container.
- **Safety net.** The hourly `BACKFILL_SCHEDULE` incremental timer from weeks 2-3 is unchanged, so a broken subscription delays a new minicode by at most about an hour.

### Run it locally (mock Graph)

From `backend/`, after a backfill:

```powershell
..\.venv\Scripts\python -m minicode.ingestion notify-demo   # subscribe, "upload" a new recording, webhook -> queue -> worker
..\.venv\Scripts\python -m minicode.enrichment run           # enrich + index it
..\.venv\Scripts\python -m minicode.ingestion subscribe      # create/renew the subscription only (prints its state)
..\.venv\Scripts\python -m minicode.ingestion unsubscribe
```

`notify-demo` uploads the sample *Minicode: Durable Functions patterns* to the mock drive, and calls the webhook twice to show coalescing. The output shows `1 message(s) enqueued` per call, one `synced` result, and one `skipped: covered by sync ...` result. The message queue is a local folder next to the blob root (`<local store>\..\queue`).

### App settings and Bicep

| Setting | Bicep | Meaning |
|---|---|---|
| `NOTIFICATIONS_ENABLED` | param `notificationsEnabled` (default `false`) | The subscription timer does nothing until this is `true`. |
| `NOTIFICATION_QUEUE` | `storage` module, queue `minicode-changes` | The queue between the webhook and the worker. The Function App identity already has *Storage Queue Data Contributor*. |
| `SUBSCRIPTION_SCHEDULE` | param `subscriptionSchedule` (default `0 15 */12 * * *`) | When the renewal timer runs. |
| `GRAPH_NOTIFICATION_URL` | Key Vault reference, secret `graph-notification-url` | The public webhook URL, *including* `?code=<function key>`. |
| `GRAPH_CLIENT_STATE` | Key Vault reference, secret `graph-client-state` | A random shared secret (at least 32 characters) that Graph echoes back in every notification. |

### Switch on with real Graph

1. Deploy, then read the function key: `az functionapp function keys list -g <rg> -n <func> --function-name graph_notifications`.
2. Store both secrets in Key Vault:
   ```powershell
   az keyvault secret set --vault-name <kv> -n graph-notification-url --value "https://<func>.azurewebsites.net/api/graph/notifications?code=<key>"
   az keyvault secret set --vault-name <kv> -n graph-client-state --value (New-Guid).Guid
   ```
3. Check that the app registration can create subscriptions on the drive (see the open questions below).
4. Set `notificationsEnabled = true` in the `.bicepparam` file, then redeploy. Alternatively, run `python -m minicode.ingestion subscribe --source graph` once with the same settings.
5. Upload a test recording, and watch the `graph_notifications` and `notification_worker` traces in App Insights.

## Pilot features in the app

### Feedback button

The **Give feedback** link opens `feedbackUrl` in a new tab. It is hidden when no URL is set. Use the Microsoft Forms URL from [pilot-feedback-form.md](pilot-feedback-form.md):

- standalone app: set `VITE_FEEDBACK_URL`;
- library: pass the `feedbackUrl` prop.

### Usage telemetry

The section never sends telemetry itself. It calls an optional `onTelemetry(event)` callback, so the host decides where events go and what consent applies. Errors thrown by the handler are swallowed.

| Event | Fields | When |
|---|---|---|
| `search` | `queryLength`, `resultCount`, `filterCount` | A search result loads (the query text is **not** sent) |
| `search_no_results` | `queryText`, `filterCount` | A search returns nothing (the text is needed to find content gaps) |
| `hit_click` | `minicodeId`, `rank`, `start` | A transcript hit is opened |
| `minicode_open` | `minicodeId`, `start` | A detail page is opened |
| `feedback_click` | `page` | The feedback link is clicked |

No user ID, name or token is included. App Insights adds its own anonymous session and user IDs if the portal SDK is configured that way. Wiring in the portal:

```tsx
import { ApplicationInsights } from "@microsoft/applicationinsights-web";
const ai = new ApplicationInsights({ config: { connectionString, disableCookiesUsage: true } });
ai.loadAppInsights();

<LearningSection
  basePath="/learning"
  apiBaseUrl={apiBaseUrl}
  msalInstance={msal}
  apiScopes={[scope]}
  feedbackUrl="https://forms.office.com/r/..."
  onTelemetry={(e) => ai.trackEvent({ name: `learning.${e.type}` }, { ...e })}
/>
```

Example App Insights query for the pilot metrics:

```kusto
customEvents
| where name startswith "learning."
| summarize count() by name
| union (customEvents | where name == "learning.search_no_results"
         | summarize n = count() by q = tostring(customDimensions.queryText) | top 20 by n)
```

**Privacy:** `search_no_results` contains the free-text query, which may occasionally include a name. Tell pilot users about it, keep App Insights retention short (for example 30-90 days), or drop the event in `onTelemetry` if HR or legal prefer that. In the standalone dev app, events only go to `console.debug`.

## Verification

- Backend: `pytest` passes, including `tests/test_notifications.py` (handshake, clientState, coalescing, lifecycle, renewal and 404 recreate, Functions wiring), and `ruff` is clean.
- Frontend:
  - `npm run lint`, `npm run typecheck`, `npm test` and `npm run build` (app and library) all pass.
  - `src/admin/Admin.test.tsx` covers the guard, list views in the URL, changed-fields-only PATCH, revert, validation, re-enrich, the dev role header, the feedback link and the telemetry events.
- Infra: `az bicep build` plus `build-params` for dev and prod.

## Open questions

1. **Graph permission for subscriptions.** Creating a subscription on a SharePoint drive with application permissions is documented with `Files.ReadWrite.All` / `Sites.ReadWrite.All`. It is unverified whether `Sites.Selected` with a *read* grant is enough. If it isn't, we need a write grant on the site, or we stay on the hourly delta timer only.
2. **Webhook URL with the function key** is stored in Key Vault. Alternatively, the webhook could be anonymous and rely only on `clientState`, or Entra-protected validation tokens could be used with rich notifications. Which does security prefer?
3. **Feedback form URL**: the form needs to be created in Forms. Who owns it?
4. **Telemetry consent and retention** for `search_no_results` query text: needs an OK from legal/HR, together with the week 1 AI-processing check.
5. **Pilot participants and dates.** The plan assumes week 5, starting on day 1.
6. **Publishing window.** The process promises "within 2 hours". Is that right for the organizers?
7. **Concurrency (resolved).** The queue worker, the hourly timer, `POST /api/manage/ingest` and the CLI take one sync lock: a blob lease on `inventory/locks/delta-sync` in Azure (60 s, auto-renewed), or a lock file locally (stale after 2 h). A run that cannot get it skips and logs `sync already running`; the manual ingest returns 409 and the CLI exits with code 3.
8. Still open from earlier weeks:
   - Stream embed URL and timestamp format;
   - sidecar `.vtt` assumption;
   - Speech request shape;
   - ffmpeg on Flex Consumption;
   - Recordings folder path;
   - expiry detection;
   - budget emails;
   - API client ID;
   - Claude Foundry deployment;
   - `OnlineMeetingTranscript.Read.All`.
