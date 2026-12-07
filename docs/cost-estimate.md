# Cost estimate (monthly, per environment)

These are rough list-price figures in USD (Sweden Central, pay-as-you-go, mid-2025 prices) for the resources in
`infra/main.bicep`. They are **planning numbers, not quotes**. Check them with the
[Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/) and the first invoices, because prices
change and EUR billing differs slightly.

## Volume assumptions

- **Backfill:** about 40–60 minicodes from the last 12 months, each around 45 minutes long. About 25 % have no Teams
  transcript and need Azure AI Speech. The real numbers come from the Graph inventory.
- **New minicodes:** about 4–6 per month.
- **Usage:** about 100–300 Learning section users, giving about 2,000–5,000 searches per month.

## Cost drivers

| Driver | Pricing basis | Dev / month | Prod / month | Notes |
|--------|---------------|-------------|--------------|-------|
| **AI Search, Basic tier** (1 replica, 1 partition) | Fixed price per search unit per hour | **~$75** | **~$75** | The dominant cost, paid even when idle. Standard S1 costs ~$250 and is only needed for more than 15 GB or more than 3 replicas. The Free tier (one per subscription, 50 MB, no SLA, no semantic ranker) can serve as dev if cost matters more than parity. |
| Semantic ranker | Free plan: 1,000 queries per month. Standard: ~$1 per 1,000 above that. | $0 | $0–5 | `semanticSearch = 'free'`. Switch to `standard` only if search volume grows. |
| **Azure AI Speech** batch transcription | ~$0.18 per audio hour | $0–1 | **~$2 one-off** for the backfill (about 12 h), then under $1 | Only for recordings without a Teams transcript. Keeping transcription on in Teams avoids this cost (see [process](minicode-process.md)). |
| **LLM enrichment**: Azure OpenAI gpt-4.1-mini | ~$0.40 per 1M input tokens, ~$1.60 per 1M output tokens | < $1 | **~$0.50 one-off** for the backfill, then under $0.10 | About 12k tokens in and 1k out per minicode. Claude Sonnet on Foundry (~$3 / ~$15 per 1M tokens) would cost about $0.05 per minicode, which is still negligible. |
| Model comparison and LLM-as-judge | Same token prices | ~$2 one-off | – | 20 items × 2 models plus the judge (`docs/model-comparison.md`). |
| Embeddings: text-embedding-3-large | ~$0.13 per 1M tokens | < $0.10 | < $0.10 | Chunks are embedded once and re-embedded only when they change. Queries are tiny. |
| Cosmos DB serverless | ~$0.25 per 1M RU, plus ~$0.25 per GB per month | < $1 | < $1 | A few MB of metadata and the audit log. |
| Functions, Flex Consumption (FC1) | Per GB-second and per execution, with a monthly free grant | $0–2 | $0–5 | Hourly timer, queue worker and API calls. No always-ready instances, so cold starts are possible (see [runbook](runbook.md)). Set always-ready to 1 (about $15–20 per month) if pilot feedback complains about first-search latency. |
| Storage, Blob and Queue | LRS in dev, ZRS in prod | < $1 | ~$1–2 | Transcripts and artifacts take a few GB. No video copies are stored; videos stay in SharePoint. |
| Log Analytics and App Insights | ~$2.30 per GB ingested, after the 5 GB/month free allowance per billing account | $0–3 | $0–5 | Retention is 30 days in dev and 90 days in prod. Lower the Functions log level if ingestion exceeds 1 GB per month. |
| Alerts | Log alert rules ~$0.50–1.50 per rule per month; metric alerts ~$0.10 | ~$5 | ~$5 | 5 log rules and 1 metric rule (`infra/modules/alerts.bicep`). Set `alertsEnabled = false` in dev to save this. |
| Key Vault | ~$0.03 per 10k operations | < $1 | < $1 | |
| **Total** | | **≈ $80–90** | **≈ $85–100** | Plus about $5 of one-off backfill and comparison cost. |

## Budgets and alerts

- **Budget amounts:** `monthlyBudget` is 150 for dev and 300 for prod, in the billing currency. Both leave room for a
  Search tier change or a re-run of the backfill.
- **Thresholds:** `infra/modules/budget.bicep` alerts at actual 50 %, 80 % and 100 %, and at forecast 100 %.
- **Recipients:** the resource group Owners, `alertEmails` / `budgetContactEmails` and the alert action group.
- **Unexpected costs:** the usual causes are an unintended Search tier or replica change, or a re-transcription loop
  where the Speech bill grows. Ingestion is idempotent, so a re-run doesn't re-transcribe recordings that already have
  `speech.json`.

## Ways to cut cost

1. Use the **Free** AI Search tier in dev (`searchSku = 'free'`, which also disables the semantic ranker), or delete
   the dev resource group between work periods, since the Bicep recreates it. This saves ~$75 per month.
2. Share one AI Search service between dev and prod with separate index prefixes (`searchIndexPrefix`). This saves
   ~$75 per month, at the cost of isolation. It isn't recommended for production SLAs.
3. Keep Teams transcription on for every minicode, so Speech isn't needed at all.
