# Architecture

Rendered: [architecture.svg](architecture.svg) / [architecture.png](architecture.png) (source: [architecture.mmd](architecture.mmd), regenerate with `npx @mermaid-js/mermaid-cli -i docs/architecture.mmd -o docs/architecture.svg`).

```mermaid
flowchart LR
    subgraph M365["Microsoft 365"]
        SP["Teams channel<br/>SharePoint / Stream<br/>recordings + transcripts"]
    end

    subgraph Ingest["Ingestion (Azure Functions, Python)"]
        BF["Backfill<br/>(1 year)"]
        CN["Graph change<br/>notifications + delta"]
        TP["Transcript parse<br/>+ chunk w/ timestamps"]
        EN["LLM enrichment<br/>title, summary, presenter,<br/>tags, level"]
    end

    subgraph Data["Storage"]
        BLOB[("Blob Storage<br/>transcripts, artifacts")]
        DB[("Cosmos DB<br/>curated metadata")]
        IDX[("Azure AI Search<br/>hybrid + facets")]
    end

    subgraph AI["Azure AI Services / Foundry"]
        SPEECH["AI Speech<br/>(no transcript)"]
        LLM["Claude (Foundry)<br/>Azure OpenAI"]
        EMB["OpenAI<br/>embeddings"]
    end

    API["Search API<br/>(Functions, Entra token check,<br/>admin endpoints)"]
    UI["Portal Learning section<br/>React + MSAL"]
    KV["Key Vault"]
    MON["App Insights<br/>+ budget alerts"]

    SP -- "Graph Sites.Selected (read)" --> BF & CN
    BF & CN --> BLOB
    BLOB --> TP
    TP -- "audio only" --> SPEECH --> TP
    TP --> EN --> LLM
    EN --> DB
    TP --> EMB --> IDX
    DB --> IDX
    UI -- "Entra ID token" --> API --> IDX & DB
    Ingest -.-> KV & MON
    API -.-> MON
```

## Components and week mapping

| Component | Bicep module | Built in week |
|---|---|---|
| Entra ID app regs (backend API, SPA), Graph `Sites.Selected` | manual - see [environments.md](environments.md) | 1-2 |
| Key Vault, App Insights, Log Analytics, budget | `keyvault`, `monitoring`, `budget` | 1 |
| Function App (Flex Consumption, managed identity) | `functionapp`, `rbac` | 1 (health only) |
| Graph ingestion: backfill + delta | - | 2 |
| Change notifications → Storage queue → delta sync, subscription renewal | `storage` (queue `minicode-changes`), `functionapp` | 5 |
| Blob Storage for transcripts/artifacts | `storage` | 1 (infra), 2 (code) |
| Azure AI Speech for recordings without transcript | `ai` | 2-3 |
| Transcript parse/chunk, LLM enrichment, embeddings | `ai` | 3 |
| Cosmos DB curated metadata, AI Search index | `cosmos`, `search` | 3 |
| Search API + admin endpoints (Entra JWT validation in code) | `functionapp` | 3 |
| React Learning section (MSAL): standalone app + embeddable library, `frontend/` - see [week4-frontend.md](week4-frontend.md) | - (hosted by the portal; API CORS via `corsAllowedOrigins`) | 4 |
| Admin view (Learning.Admin), feedback button, usage telemetry hook - see [week5-process-pilot.md](week5-process-pilot.md) | - | 5 |

## Key decisions (week 1)

- **Adapters first.** `RecordingSource` protocol (`backend/minicode/inventory/sources.py`) with `MockRecordingSource` now and `GraphRecordingSource` later; the rest of the pipeline is source-agnostic. App setting `MINICODE_SOURCE=mock|graph`.
- **One Function App** for ingestion and API to start with; split if scaling or deployment cadence differ.
- **Cosmos DB serverless** over Azure SQL: document-shaped metadata, tiny volume, pay-per-request. Revisit if the portal team prefers SQL.
- **Identity-only access**: shared keys disabled on Storage, Cosmos, AI Services; the Function App uses its managed identity with data-plane RBAC.
- **Visibility**: all minicodes are visible to all employees, so the API only checks for a valid signed-in token (no per-meeting ACL).

## Enrichment and search flow (week 3)

After ingestion, the hourly timer (or `POST /api/manage/enrich`) runs the following steps:

1. Build an input from the recording metadata and the transcript chunks.
2. Call the LLM adapter (Azure OpenAI or Claude on Foundry) with a strict JSON schema, then validate the output against the schema and the taxonomy, retrying up to 3 times.
3. Store the result in Cosmos DB. Admin overrides win.
4. Embed the chunks and push them to two AI Search indexes (recordings, and chunks with parent fields).
5. Serve hybrid search with facets and chunk timestamps through the Search API.

Details are in [week3-enrichment-search.md](week3-enrichment-search.md).
