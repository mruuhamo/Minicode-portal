# Minicode Learning Section - final report

**Status:** the code is complete for all six weeks and **runs end to end against mocks**.
- Not yet deployed to Azure: there is no subscription, Graph grant or app registrations yet.
- The pilot is **pending** (see [pilot status](#pilot-status)).
- The production release goes through the portal team ([runbook](runbook.md)).

## Goal

Build a searchable **Learning** section in the company portal for our internal minicode recordings. These are Teams
channel recordings stored in the channel's SharePoint site and Stream.
- People find talks by topic, presenter, date and *what was said*.
- They jump straight to the relevant moment.
- New recordings appear automatically.
- All minicodes are visible to every signed-in employee.
- Out of scope: a Teams tab or bot, and per-meeting permissions.

## Goals vs delivered

| Week | Planned | Delivered | Docs |
|------|---------|-----------|------|
| 1. Discovery & setup | Inventory, tag taxonomy, naming convention, environments + CI/CD | Inventory of the 227 existing titles, 217 after removing duplicates (title-quality issues, the date-range caveat). Taxonomy of 17 topics + content types + levels 100–400, where every title maps to ≥1 tag. Naming convention + normalizer. Modular Bicep for dev/prod. CI, infra and deploy workflows (OIDC). Human-task checklist | [inventory](inventory-report.md), [taxonomy](taxonomy.md), [naming](naming-convention.md), [environments](environments.md), [checklist](week1-checklist.md) |
| 2. Ingestion & transcripts | Backfill 1 year via Graph, Speech for missing transcripts, parse/chunk with timestamps | Graph client (Sites.Selected, delta, Recordings folder) and Azure AI Speech batch client behind adapters, plus a mock cloud. Idempotent, resumable backfill (12 months). WebVTT parser and a time/token-bounded chunker with speakers. Blob abstraction. Functions + CLI | [week2](week2-ingestion.md) |
| 3. Enrichment & search | LLM enrichment, Claude vs Azure OpenAI comparison, tag review, AI Search with facets + hybrid, Entra-secured API | LLM adapters (Azure OpenAI, Claude on Foundry, a deterministic mock) with schema validation, the taxonomy constraint and retries. Admin values win on re-enrichment. Embeddings. Cosmos repository. Comparison harness (LLM-as-judge + deterministic checks + a CSV for human tag review). AI Search schema as code + a local hybrid backend. Search API with JWT/JWKS validation and an admin role | [week3](week3-enrichment-search.md), [model comparison](model-comparison.md) |
| 4. Learning section | React listing/search/filters, a detail page with video, jump-to-timestamp | Vite + React + TS app **and** an embeddable `<LearningSection>` library. MSAL sign-in. Typed API client. Facet counts and URL filter state. Highlighted transcript hits that open the video at the right second. Stream embed player + HTML5 fallback. Accessible and responsive. Vitest + MSW | [week4](week4-frontend.md) (portal integration contract) |
| 5. Process & pilot | Admin view, automatic ingestion, new-minicode process, pilot | Admin view (needs-review queue, AI vs admin values, audit history, re-enrich/reindex). Graph change notifications → Storage queue → delta sync, with subscription renewal; the hourly delta timer is the safety net. Publishing process. Pilot plan, feedback form, feedback log, feedback button and telemetry hook | [week5](week5-process-pilot.md), [process](minicode-process.md), [pilot plan](pilot-plan.md) |
| 6. Hardening & handover | Pilot fixes, monitoring + cost alerts, production release, final docs | Security/code review with 10 findings fixed, plus pip-audit/npm audit in CI. Correlation IDs. App Insights alerts + action group + workbook. Budget (actual + forecast). Cost estimate. Prod release workflow with a what-if and a **manual approval gate**. Smoke test. Runbook, user guide, demo script. **Pilot fixes wait for feedback** | [review log](review-log.md), [cost](cost-estimate.md), [runbook](runbook.md), [user guide](user-guide.md), [demo](demo-script.md), [pilot fixes](pilot-fixes.md) |

**Test status at handover:**
- Backend: about 490 pytest tests, ruff clean, pip-audit clean.
- Frontend: Vitest, ESLint, `tsc` and the build all pass; npm audit reports 0 issues.
- Bicep compiles for dev and prod.

## Architecture

![Architecture](architecture.png)

- **Ingestion:** Functions (timer every hour; Graph webhook → queue → worker) read the channel's *Recordings* folder
  through Microsoft Graph (`Sites.Selected`, read). They store transcripts and artifacts in Blob Storage. Recordings
  without a Teams transcript go to Azure AI Speech batch transcription. Transcripts are parsed into timestamped chunks.
- **Enrichment:** an LLM (Azure OpenAI or Claude on Foundry, chosen by the comparison harness) produces the title,
  summary, presenter, taxonomy tags and level. Embeddings come from Azure OpenAI. Curated metadata lives in Cosmos DB
  (serverless).
- **Search:** Azure AI Search hybrid search (keyword + vector + semantic) over chunks with parent fields, with facets
  on tags, presenter, date and level.
- **API:** Python Azure Functions. They validate Entra ID tokens (`Learning.Read`) and require the `Learning.Admin` app role
  for `/api/manage/*`.
- **Frontend:** a React library the portal mounts (or a standalone app). Videos play from Stream, so no copies are made.
- **Operations:** App Insights + Log Analytics, alerts, a workbook, a budget, Key Vault, managed identities
  everywhere, and GitHub Actions with OIDC.

The component details are in [architecture.md](architecture.md).

## Key decisions

| Decision | Why |
|----------|-----|
| Build against mocks, with every external service behind an adapter | There was no Azure or SharePoint access. Switching to the real services is configuration only |
| Python Functions (Flex Consumption) + React/TS | Team skills. Pay per use |
| Backfill only the last 12 months | Scope. Older recordings are mostly expired |
| Cosmos DB serverless, `swedencentral` | Tiny data set, EU region |
| Admin corrections always win over the LLM | Curators' trust. Re-enrichment is safe |
| Summaries always in English | User decision. Transcripts stay in their original language for search |
| Standalone Vite app + embeddable library | No access to the portal codebase. The portal team chooses how to integrate |
| Change notifications → queue → delta sync, with the hourly delta as the safety net | Notifications are hints only. Delta is the source of truth, so a missed notification is harmless |
| Real LLM clients + a deterministic mock, with the comparison harness ready | The model pick needs real keys. The harness and the pick rule are in place |
| Q&A ("ask the minicodes") stretch goal skipped | User decision |
| Dev auth bypass only locally | Refused when running in Azure ([review log](review-log.md) #1) |

## Risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| Graph `Sites.Selected` grant delayed, or subscriptions need a write permission | No ingestion, or no real-time updates | Request early ([checklist](week1-checklist.md)). The hourly delta timer works with read only |
| Teams transcripts not reachable as files | Higher Speech cost, slower ingestion | Speech fallback is built in. Verify on one real recording and add a transcript adapter if needed |
| Stream embed / timestamp format differs in our tenant | Jump-to-timestamp opens at 0:00 | The player sits behind an interface. Verify with one recording and adjust `streamUrl.ts` |
| Legal/HR does not approve AI processing of presenter recordings | No enrichment, or opt-in only | Raise in the legal/HR check. The `hidden` flag and the admin view allow opt-out per recording |
| Hallucinated summaries or wrong tags | Lower trust | Taxonomy constraint, schema validation, needs-review queue, admin corrections, pilot tag check |
| Recording expiry in Teams | Items disappear | The process doc covers retention. Delta handles deletions. An "expiring soon" badge and admin filter warn in advance (Graph field unverified) |
| Cost creep (AI Search is fixed cost, Speech backlog) | Budget | Budget alerts at 50/80/100 % actual and 100 % forecast. See [cost estimate](cost-estimate.md) |

## Open items

This consolidates the open questions from all weeks.

| # | Item | Source | Owner | Next step |
|---|------|--------|-------|-----------|
| 1 | Graph `Sites.Selected` application permission + `write` grant on the minicode site (write only for admin uploads; read is enough otherwise); `minicodeSiteId` | W1 | User → Entra/SharePoint admins | Send the request text from [week1-checklist](week1-checklist.md) |
| 2 | Legal/HR approval of AI processing of presenter recordings (incl. Claude/Foundry data terms, telemetry of search text) | W1, W3, W5 | User → Legal/HR | Hold the check with the questions in the checklist |
| 3 | Portal team meeting: integration option (library vs hosted), React/Router/MSAL versions, package distribution, production release slot (branding done: Zure design tokens, see [design-system.md](design-system.md)) | W1, W4 | User → Portal team | Use the agenda in the checklist and the [integration contract](week4-frontend.md#portal-integration-contract) |
| 4 | Azure subscription, OIDC deploy identity, GitHub environments `dev` / `prod-plan` / `prod` with **prod approvers** | W1, W6 | Cloud team + repo admin | [Runbook §1](runbook.md#1-one-time-setup-per-environment) |
| 5 | API + SPA app registrations (`Learning.Read` scope, `Learning.Admin` role, curators assigned); set `apiClientId`. Read access via scope consent, or assignment-required? | W1, W3 | Entra admin | Create them, then fill in `infra/env/*.bicepparam` |
| 6 | Portal origins for CORS (`corsAllowedOrigins`) and the SPA redirect URIs | W4 | Portal team | Provide the origins |
| 7 | Alert and budget e-mails (`alertEmails`, `budgetContactEmails`) | W1, W6 | User | Fill in the bicepparam files |
| 8 | Model pick: Claude on Foundry deployment in swedencentral/EU, API keys, a real comparison run; review the eval gold labels and do the tag review spot check | W3 | User + developer | Deploy the models, then run `python -m minicode.evaluation` with real models ([week3](week3-enrichment-search.md)) |
| 9 | Where Teams transcripts live (sidecar `.vtt` assumption vs the meeting transcripts API, `OnlineMeetingTranscript.Read.All`) | W2 | Developer | Inspect one real recording via Graph |
| 10 | Speech request shape (diarization + language ID on `2024-11-15`) | W2 | Developer | **Partial.** A [local fake of the batch API](local-speech.md) runs the unchanged client end to end (submit → poll → files → result → delete, including failed and slow jobs), with canned results or real Whisper transcription on CPU, tested with a 33-min real recording. **Still open:** the fake follows the docs, so the real request shape, error codes and the diarization + language-ID combination need **one real Azure batch request**; fall back to `fi-FI` if it is rejected |
| 11 | ffmpeg / long recordings on Flex Consumption | W2 | Developer | Measure with a 1–2 h file; Container Apps job as a fallback |
| 12 | Recordings folder path (`General/Recordings` assumed) | W2 | User | Confirm the channel name |
| 13 | Expiry detection ("expiring soon" warning) | W2 | Developer | **Partial.** Built against mocks: the expiry is read from the hidden SharePoint list field `_ExpirationDate` (fallback `media.expirationDateTime`), stored, shown as an "Expires in N days" badge, and the admin view has an **Expiring soon** filter (threshold `EXPIRY_WARNING_DAYS`, default 30). **Unverified:** the field name and `$expand=listItem(...)` behaviour need one real recording via Graph ([week2](week2-ingestion.md#recording-expiry)) |
| 14 | Stream embed URL and `nav` timestamp format; embedding works inside the portal | W3, W4 | Developer + portal team | Test with one real recording in the portal |
| 15 | Graph subscription permission (is a read grant enough?) and the webhook auth choice (function key in Key Vault vs clientState only) | W5 | Developer + security | Test the subscription creation, then a security decision; otherwise keep notifications off and rely on the hourly delta |
| 16 | Feedback form owner and URL (`feedbackUrl`) | W5 | User | Create it in Microsoft Forms from [pilot-feedback-form](pilot-feedback-form.md) |
| 17 | Pilot participants, dates and the "within 2 hours" publishing promise | W5 | User | Invite 5–10 people per the [pilot plan](pilot-plan.md) |
| 18 | Duplicate delta runs (queue worker + timer) | W5 | Developer | **Done.** The queue worker, hourly timer, `POST /api/manage/ingest` and the CLI share one lock (blob lease on `inventory/locks/delta-sync` in Azure, a lock file locally). A run that cannot get it skips and logs it (manual ingest returns 409). The blob lease is not yet tested against real Azure Storage |
| 19 | Finnish search quality and approximate facet counts for text search | W3 | Developer | **Done (relevance unverified).** Finnish recordings also fill `titleFi`/`summaryFi`/`contentFi` fields with the `fi.microsoft` analyzer; the local backend imitates it with a simple Finnish stemmer. Needs a check on real Finnish content. **Still open:** facet counts for text search stay approximate (top 200 hits) |
| 20 | Human sign-off of the [review log](review-log.md) | W6 | Tech lead | Review before the first prod release |
| 21 | AI Search tier (Basic vs Free in dev) and always-ready instances if cold starts hurt | W6 | User | Decide after the first invoice and the pilot ([cost estimate](cost-estimate.md)) |
| 22 | CORS: Flex Consumption platform CORS covers origins only. Confirm that browsers can read `X-Correlation-Id` (needed only for support diagnostics) | W6 | Developer | Check in dev; else rely on the `correlationId` in error bodies |
| 23 | Source list cleanup (duplicate header row, 6 duplicate titles) and dates for the inventory | W1 | Developer | **Done** for the cleanup: 217 unique titles, [report](inventory-report.md) regenerated. Dates still come from the Graph inventory once access exists |
| 24 | Pilot fixes | W6 | Developer | Triage feedback into [pilot-fixes](pilot-fixes.md), fix P1/P2, then release |
| 25 | Admin upload ("Upload minicode"): the Graph upload session into the "Minicode uploads" folder, the folder creation and the delta sync recognising uploads by drive item ID are built and tested against mocks only. The Stream embed URL for uploaded items is also unverified | Upload | Developer | **Partial**: verify with one real upload once the write grant exists (create folder, chunked upload, delta sync shows no duplicate, player embed) |

## Pilot status

**Pending.** The pilot kit is ready ([plan](pilot-plan.md), [feedback form](pilot-feedback-form.md),
[feedback log](pilot-feedback-log.md), [triage](pilot-fixes.md)). The pilot needs a deployed dev environment, which
requires open items 1, 4 and 5, or it can run as a local demo session on mock data. Go-live criteria are in the pilot
plan.

## Handover

- **Operations and release:** [runbook.md](runbook.md).
- **End users and admins:** [user-guide.md](user-guide.md).
- **Presenters:** [minicode-process.md](minicode-process.md).
- **Demo:** [demo-script.md](demo-script.md).
- **Code:** see the README for the repository layout and quick start. Every external service sits behind an adapter
  with a mock; the switch is described per service in the week docs.
