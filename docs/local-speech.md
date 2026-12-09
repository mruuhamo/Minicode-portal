# Local Speech: the Azure Speech fake and Whisper mode

Azure AI Speech batch transcription can be exercised locally before there is Azure access. `python -m minicode.speechfake` is a small HTTP server that imitates the **Speech to text REST API `2024-11-15`** batch transcription endpoints. The unchanged `SpeechBatchClient` (`backend/minicode/ingestion/speech.py`) runs its full loop against it when `AI_SERVICES_ENDPOINT` points at the fake.

| Mode | What it returns | Use it for |
|---|---|---|
| `canned` (default) | A scripted transcript from `samples/speech/*.txt`, chosen by the job's display name | Tests and CI, plus demos of the HTTP loop without ML dependencies |
| `whisper` (optional) | A real transcript of the audio at `contentUrl`, made with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on the CPU | Trying a real recording end to end on a laptop |

## What the fake implements

| Call | Fake behaviour |
|---|---|
| `POST /speechtotext/transcriptions:submit?api-version=2024-11-15` | Validates the body (`contentUrls`, `locale`, `displayName`, `properties.timeToLiveHours` 6–744, `candidateLocales` 2–10, `diarization.maxSpeakers` 2–36), then returns **201** with the job and a `Location` header |
| `GET /speechtotext/transcriptions/{id}` | Status `NotStarted` → `Running` → `Succeeded` / `Failed`. A failed job has `properties.error = {code, message}` |
| `GET …/{id}/files` | Lists `TranscriptionReport` and `Transcription` files. Each has a `links.contentUrl` (SAS-like, no auth needed), as in Azure |
| `GET /results/{id}/{file}` | The result JSON in Azure's shape: `source`, `duration`, `recognizedPhrases[]` with `offset`/`duration` (ISO 8601 plus `…InTicks`, 100 ns), `speaker`, `locale` and `nBest[]`, plus `combinedRecognizedPhrases[]` |
| `DELETE /speechtotext/transcriptions/{id}` | **204**; the job is gone afterwards |

The `Authorization` / `Ocp-Apim-Subscription-Key` headers are accepted and not checked. For `localhost` / `127.0.0.1` endpoints the ingestion settings use a static dummy token instead of `azure-identity` (`speech_tokens()` in `ingestion/config.py`).

Options for tests and demos:
- `--min-polls N` keeps a finished job `Running` until it has been polled N times.
- `--fail-match REGEX` fails jobs whose display name matches, with `InvalidData`.

`backend/tests/test_speechfake.py` covers the full loop, a failed job, a slow job that needs several polls, request validation and a mock pipeline run over HTTP.

**Not proof of the real API.** The request and response shapes follow the public `2024-11-15` documentation, but the error codes and some optional fields are best guesses. Open item #10 in the [final report](final-report.md#open-items) stays open until one real Azure request has been made.

## Canned mode (no extra dependencies)

```powershell
cd backend
..\.venv\Scripts\python -m minicode.speechfake            # http://127.0.0.1:7072
# in another terminal
$env:AI_SERVICES_ENDPOINT = 'http://127.0.0.1:7072'
..\.venv\Scripts\python -m minicode.ingestion backfill --wait --force
```

In mock mode, `AI_SERVICES_ENDPOINT` switches the pipeline from the in-process mock Speech transport to real HTTP. Audio is written by the local blob store and handed to Speech as a `file://` URL, which the fake reads directly.

## Whisper mode (real local transcription)

Install the optional dependency once. It is **not** in `requirements*.txt` used by CI or the Functions package:

```powershell
.\.venv\Scripts\python -m pip install -r backend\requirements-whisper.txt
```

The file pins `av==15.1.0`. PyAV 16+ breaks `faster_whisper.decode_audio` 1.2.1 and every job then fails with "Failed to decode audio".

### 1. Put the recording in the gitignored `local/` folder

Real recordings are internal data. Keep them, and everything derived from them, out of git. `local/`, `out/` and `frontend/public/local-media/` are all gitignored.

```powershell
New-Item -ItemType Directory -Force local
Copy-Item "$HOME\Downloads\<Title>-20251119_110202-Meeting Recording.mp4" local\
@'
{"recordings": [
  {"file": "<Title>-20251119_110202-Meeting Recording.mp4", "organizer": "Presenter Name"}
]}
'@ | Set-Content -Encoding utf8 local\recordings.json
```

Manifest fields:
- `file` (relative to the manifest, or absolute).
- Optional: `organizer`, `email`, `created` (ISO), `duration_min`, `expires_in_days`.

The date comes from the Teams file name (`-YYYYMMDD_HHMMSS-Meeting Recording`), else from the file time. The duration is probed with ffmpeg. The mock Graph source then lists the file as one more recording in the Recordings folder, with a `file://` download URL.

### 2. Start the fake and run the backfill

```powershell
cd backend
..\.venv\Scripts\python -m minicode.speechfake --engine whisper    # first run downloads the model (~500 MB for small)

# another terminal, in backend/
$env:MINICODE_LOCAL_RECORDINGS = '..\local\recordings.json'
$env:AI_SERVICES_ENDPOINT      = 'http://127.0.0.1:7072'
..\.venv\Scripts\python -m minicode.ingestion backfill --days 400 --wait
..\.venv\Scripts\python -m minicode.enrichment run                 # mock LLM -> local search index
```

- **`--days`**: the backfill only looks back 365 days by default, so use `--days` for older recordings.
- **Polling**: against a real endpoint the CLI polls every 5 s. Earlier fake runs are idempotent; a failed recording is retried on the next run, up to 3 attempts.
- **Restart the API** (`python -m minicode.api serve`) so it serves the new index.

### 3. Watch it in the frontend with the real video

```powershell
New-Item -ItemType Directory -Force frontend\public\local-media
Copy-Item local\<file>.mp4 frontend\public\local-media\<minicode id>.mp4   # id from the enrichment output, e.g. 01MOCK941D8D…
cd frontend
$env:VITE_AUTH_MODE='dev'; $env:VITE_PLAYER='html5'; $env:VITE_DEMO_VIDEO_URL='/local-media/{id}.mp4'
npm run dev
```

`{id}` in `VITE_DEMO_VIDEO_URL` is replaced with each minicode id. The dev server serves the files in `public/local-media/` with range requests, so seeking works, and falls back to the shared mock demo video for every other minicode. Search hits on the transcript open the detail page at that timestamp.

### Settings

| Variable / flag | Default | Notes |
|---|---|---|
| `LOCAL_SPEECH_ENGINE` / `--engine` | `canned` | `canned` or `whisper` |
| `LOCAL_SPEECH_PORT` / `--port` | `7072` | Binds to `127.0.0.1` only (`--host` to change; don't expose it, it reads local files) |
| `WHISPER_MODEL` / `--model` | `small` | `base` (fastest), `small`, `medium`, `large-v3-turbo` (best, ~3–4× slower than small on CPU) |
| `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE` | `cpu` / `int8` | `cuda` / `float16` on a GPU |
| `WHISPER_BEAM_SIZE` | `5` | `1` is faster, slightly less accurate |
| `WHISPER_CPU_THREADS` | `0` (auto) | |
| `WHISPER_MODEL_DIR` | Hugging Face cache | Pre-downloaded models for offline use |
| `WHISPER_VAD` | `true` | Silero VAD skips silence (faster, fewer hallucinations) |

### How the Azure features are mapped

- **Language.** With `candidateLocales`, as the pipeline sends `fi-FI` and `en-US`, Whisper's language detection is averaged over three 30 s windows (15 %, 50 %, 85 % of the audio) and the most likely *candidate* wins. That matches Azure's single-language identification. Without candidates, `locale` is used. The whole recording is transcribed in that one language, so a talk that switches between Finnish and English mid-way will have the minority language transcribed poorly. Azure's continuous language ID has the same trade-off.
- **Speakers.** Whisper does **no diarization**. Phrases have no `speaker`, so transcripts and search hits have no speaker names (the parser handles this).
- **Timestamps.** Whisper segment start/end seconds map to `offsetInTicks` / `durationInTicks` (× 10⁷), and the ISO 8601 durations are filled in. Confidence is `exp(avg_logprob)`.
- **Errors.** Undecodable audio fails the job with `InvalidData`, and a missing file fails it with `InvalidUri` / `FailedToDownloadContent`.

### Measured (i7-13700H laptop, CPU, `small` / `int8`, beam 5)

- **Recording:** a 33-minute English talk (84 MB mp4).
- **Timing:** the transcription took **265 s** (~7.5× realtime); the whole backfill took 4 min 28 s. VAD removed 5:50 of silence. The model loads in ~3 s once cached; the first download took ~75 s.
- **Language:** detected correctly as `en-US` from the `fi-FI`/`en-US` candidates.
- **Quality:** 370 phrases, average confidence 0.81 and none below 0.4. The text is readable and good enough for search and summaries. There are occasional misheard words and one repeated line. There are no speaker names.
- **Finnish:** not measured on real audio (the sample is in English). Expect `small` to be clearly weaker on Finnish than on English; use `medium` or `large-v3-turbo` for Finnish talks.
