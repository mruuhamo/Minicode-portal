"""Azure Functions entry point (Python v2 programming model).

Search API (Entra JWT validated in code; see minicode/api/routes.py for parameters):
* GET   /api/minicodes, /api/minicodes/{id}, /api/search, /api/taxonomy      Learning.Read scope / any signed-in user
* GET   /api/manage/minicodes/{id}, PATCH /api/manage/minicodes/{id}         Learning.Admin app role
* POST  /api/manage/enrich, /api/manage/reindex                              Learning.Admin app role
  (`manage/` not `admin/`: the Functions host reserves routes whose first segment is `admin`.)

Operations:
* GET  /api/health                                    anonymous liveness probe
* POST /api/manage/ingest?mode=backfill|incremental   manual ingestion run (function key)  &days=N &force=true
* timer `ingest_timer` (BACKFILL_SCHEDULE, default hourly): incremental ingest -> enrich changed -> index

Automatic ingestion (week 5, NOTIFICATIONS_ENABLED=true):
* POST /api/graph/notifications   Graph webhook (function key + clientState): validationToken echo, enqueue -> 202
* queue `notification_worker` (NOTIFICATION_QUEUE): coalesced incremental sync -> enrich -> index
* timer `subscription_timer` (SUBSCRIPTION_SCHEDULE): create / renew the Graph subscription before expiry
* GET  /api/me, GET /api/manage/minicodes (admin list) for the admin view

Functions never block on Speech: submitted jobs are polled by the next run (manifest state).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime, timedelta
from functools import cache

import azure.functions as func

from minicode.api.routes import Api, ApiRequest
from minicode.ingestion.config import Settings, build_pipeline, build_store, build_subscription_manager
from minicode.ingestion.locking import build_sync_lock, run_exclusive
from minicode.ingestion.notifications import SyncWorker, handle_webhook
from minicode.ingestion.pipeline import PipelineConfig, RunSummary
from minicode.settings import AppSettings, Components

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
log = logging.getLogger("minicode.functions")


@cache
def _components() -> Components:
    return Components(AppSettings.from_env())


@cache
def _api() -> Api:
    return Api(_components())


def _run(mode: str, days: int | None = None, force: bool = False) -> RunSummary:
    settings = Settings.from_env()
    if days:
        settings.lookback_days = days
    pipeline = build_pipeline(settings, config=PipelineConfig(force=force))
    if mode == "backfill":
        return pipeline.run_backfill(since=datetime.now(UTC) - timedelta(days=settings.lookback_days))
    return pipeline.run_incremental()


def _to_api_request(req: func.HttpRequest) -> ApiRequest:
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(req.url)
    params = parse_qs(parts.query, keep_blank_values=True) or {k: [v] for k, v in req.params.items()}
    return ApiRequest(req.method, parts.path, params, dict(req.headers.items()), req.get_body() or b"")


def _dispatch(req: func.HttpRequest) -> func.HttpResponse:
    resp = _api().handle(_to_api_request(req))
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-type"}
    return func.HttpResponse(resp.json_bytes(), status_code=resp.status, headers=headers, mimetype="application/json",
                             charset="utf-8")


@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse(json.dumps({"status": "ok"}), mimetype="application/json")


# Search API: anonymous at the host level, the Entra bearer token is validated by the router.
@app.route(route="minicodes", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def list_minicodes(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="minicodes/{id}", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def get_minicode(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="minicodes/{id}/transcript", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def get_transcript(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="search", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def search(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="taxonomy", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def taxonomy(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="me", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def me(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/minicodes", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def manage_list(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/minicodes/{id}", methods=["GET", "PATCH"], auth_level=func.AuthLevel.ANONYMOUS)
def manage_minicode(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/enrich", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def manage_enrich(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/reindex", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def manage_reindex(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


# Upload a minicode (admin): draft -> video chunks -> transcript -> AI summary -> save / cancel.
@app.route(route="manage/uploads", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def upload_create(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/uploads/{id}", methods=["GET", "DELETE"], auth_level=func.AuthLevel.ANONYMOUS)
def upload_draft(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/uploads/{id}/video", methods=["PUT"], auth_level=func.AuthLevel.ANONYMOUS)
def upload_video(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


@app.route(route="manage/uploads/{id}/{action:regex(^(transcript|transcribe|ai-summary|save)$)}", methods=["POST"],
           auth_level=func.AuthLevel.ANONYMOUS)
def upload_action(req: func.HttpRequest) -> func.HttpResponse:
    return _dispatch(req)


def _sync_lock():  # noqa: ANN202
    return build_sync_lock(build_store(Settings.from_env()))


@app.route(route="manage/ingest", methods=["POST"])
def ingest(req: func.HttpRequest) -> func.HttpResponse:
    mode = req.params.get("mode", "incremental")
    if mode not in ("backfill", "incremental"):
        error = {"error": "mode must be backfill or incremental"}
        return func.HttpResponse(json.dumps(error), status_code=400, mimetype="application/json")
    try:
        days = int(req.params["days"]) if req.params.get("days") else None
    except ValueError:
        return func.HttpResponse(json.dumps({"error": "days must be an integer"}), status_code=400, mimetype="application/json")
    force = req.params.get("force", "").lower() == "true"
    ran, summary = run_exclusive(_sync_lock(), lambda: _run(mode, days=days, force=force), f"manual {mode}")
    if not ran:
        return func.HttpResponse(json.dumps({"error": "a delta sync is already running; try again later"}),
                                 status_code=409, mimetype="application/json")
    body = {k: v for k, v in summary.to_dict().items() if k != "items"}
    return func.HttpResponse(json.dumps(body, default=str), status_code=200, mimetype="application/json")


def enrich_and_index() -> dict:
    c = _components()
    summary = c.enrichment_pipeline.run()
    index = c.indexer.sync(summary.changed, summary.deleted)
    return {"enrichment": dict(summary.counts), "index": index, "errors": len(summary.errors)}


@app.timer_trigger(schedule="%BACKFILL_SCHEDULE%", arg_name="timer", run_on_startup=False, use_monitor=True)
def ingest_timer(timer: func.TimerRequest) -> None:
    if os.environ.get("INGESTION_ENABLED", "true").lower() != "true":
        log.info("ingestion disabled (INGESTION_ENABLED != true)")
        return
    ran, summary = run_exclusive(_sync_lock(), lambda: _run("incremental"), "hourly delta sync")
    if not ran:
        return
    log.info("ingestion %s: %s errors=%d", summary.mode, dict(summary.outcomes), len(summary.errors))
    _log_ingestion_errors(summary)
    if os.environ.get("ENRICHMENT_ENABLED", "true").lower() == "true":
        log.info("enrichment: %s", enrich_and_index())


# --- automatic ingestion: Graph change notifications -> Storage queue -> delta sync ---------------

def _notifications_enabled() -> bool:
    return os.environ.get("NOTIFICATIONS_ENABLED", "false").lower() == "true"


# Function key level: GRAPH_NOTIFICATION_URL embeds ?code=<key>; clientState is checked as well.
@app.route(route="graph/notifications", methods=["POST"])
@app.queue_output(arg_name="out", queue_name="%NOTIFICATION_QUEUE%", connection="AzureWebJobsStorage")
def graph_notifications(req: func.HttpRequest, out: func.Out[str]) -> func.HttpResponse:
    result = handle_webhook(req.params, req.get_body() or b"", os.environ.get("GRAPH_CLIENT_STATE", ""))
    if result.messages:
        out.set(json.dumps(result.messages[0]))  # one coalesced message per webhook call
    return func.HttpResponse(result.body, status_code=result.status, mimetype=result.content_type)


def _log_ingestion_errors(summary) -> None:  # noqa: ANN001
    # Stable "ingestion errors:" prefix: the "ingestion failures" alert (infra/modules/alerts.bicep) matches it.
    if summary.errors:
        log.error("ingestion errors: %d item(s) failed: %s", len(summary.errors), summary.errors[:5])


def _ingest_and_enrich() -> dict:
    summary = _run("incremental")
    _log_ingestion_errors(summary)
    result: dict = {"outcomes": dict(summary.outcomes), "errors": len(summary.errors)}
    if os.environ.get("ENRICHMENT_ENABLED", "true").lower() == "true":
        result["enrichment"] = enrich_and_index()
    return result


def _subscription_manager():  # noqa: ANN202
    settings = Settings.from_env()
    return build_subscription_manager(settings, build_pipeline(settings))


@app.queue_trigger(arg_name="msg", queue_name="%NOTIFICATION_QUEUE%", connection="AzureWebJobsStorage")
def notification_worker(msg: func.QueueMessage) -> None:
    settings = Settings.from_env()
    worker = SyncWorker(build_store(settings), _ingest_and_enrich, lock=_sync_lock(),
                        on_subscription_lost=lambda: _subscription_manager().ensure())
    log.info("notification sync: %s", worker.handle(json.loads(msg.get_body())))


@app.timer_trigger(schedule="%SUBSCRIPTION_SCHEDULE%", arg_name="timer", run_on_startup=False, use_monitor=True)
def subscription_timer(timer: func.TimerRequest) -> None:
    """Create/renew the Graph subscription before it expires (the hourly delta timer is the safety net)."""
    if not _notifications_enabled():
        log.info("change notifications disabled (NOTIFICATIONS_ENABLED != true)")
        return
    log.info("graph subscription: %s", _subscription_manager().ensure())
