# Final demo script (about 15 minutes)

This is the demo for the steering group and the portal team. It runs fully locally on mock data, so it needs no Azure
access. When the Azure environment exists, run the same story against dev.

## Prepare (10 minutes before)

Run this in terminal 1, from the repo root:

```powershell
cd backend
$env:PYTHONIOENCODING='utf-8'
$env:MINICODE_SOURCE='mock'; $env:AUTH_MODE='dev'
Remove-Item -Recurse -Force ..\out -ErrorAction SilentlyContinue   # fresh state
..\.venv\Scripts\python -m minicode.ingestion backfill --wait
..\.venv\Scripts\python -m minicode.enrichment run
..\.venv\Scripts\python -m minicode.api serve                       # http://127.0.0.1:7071
```

Then run this in terminal 2:

```powershell
cd frontend
$env:VITE_PLAYER='html5'; $env:VITE_DEMO_VIDEO_URL='/demo/minicode-demo.mp4'; npm run dev   # http://localhost:5173
```

Before you start, run `python scripts\smoke_test.py http://127.0.0.1:7071 --dev --query bicep` from the repo root.
It should print *SMOKE TEST PASSED*.

## Story

| # | Time | Show | Say |
|---|------|------|-----|
| 1 | 1 min | The problem: [inventory report](inventory-report.md) | There are 227 recordings with titles like `Minicode_ Bicep ...-20221221_11331`. There is no search and no tags, and knowledge gets lost. |
| 2 | 1 min | [Architecture](architecture.png) | Recordings stay in SharePoint/Stream. We ingest them through Graph, transcribe them, and enrich and index them. The portal embeds the Learning section. |
| 3 | 2 min | http://localhost:5173: the listing | Normalized titles, presenters, levels and topic tags come from the [taxonomy](taxonomy.md). Show the facet counts in the filters. |
| 4 | 3 min | Search `bicep registry`, then a Finnish query | Hits come from **transcripts**, with highlighted passages and timestamps. Click a passage and the video jumps to that moment. |
| 5 | 1 min | Filter by topic and presenter, then copy the URL into a new tab | The filters live in the URL, so views can be shared. |
| 6 | 3 min | **Admin**: *Needs review*, then edit a title and tags. Show the AI value vs the admin value and the history | Curators correct what the AI got wrong. Their corrections survive re-enrichment. Switch the *Dev role* to *Reader* to show that the Admin link disappears. |
| 7 | 2 min | Terminal 3 (same env vars, in `backend`): `python -m minicode.ingestion notify-demo`, then `python -m minicode.enrichment run`, then refresh the listing (restart the API if the new item does not appear) | A new recording in the channel triggers a Graph notification. That goes to a queue, a delta sync runs, and the recording is ingested automatically. In Azure, the worker also enriches and indexes it, while locally that is the second command. The hourly sync is the safety net. |
| 8 | 1 min | [Model comparison](model-comparison.md) | The harness for Claude vs Azure OpenAI is ready. The real pick happens once API keys exist. |
| 9 | 1 min | [Runbook](runbook.md) and the release workflow | There is a release with an approval gate, a smoke test, alerts and a budget. Monthly cost is about $85–100, mostly AI Search ([cost estimate](cost-estimate.md)). |
| 10 | 1 min | [Open items](final-report.md#open-items) | These need decisions or access before go-live: the Graph grant, app registrations, legal/HR, and Stream embed verification. |

## If something breaks

- **Empty listing:** the backfill or enrichment didn't run. Run step "Prepare" again.
- **401 in the browser:** the API isn't running with `AUTH_MODE=dev`.
- **The video doesn't jump:** check `VITE_PLAYER=html5`. Stream embeds don't work locally.
- **Fallback:** use the screenshots in [docs/screenshots](screenshots/).
