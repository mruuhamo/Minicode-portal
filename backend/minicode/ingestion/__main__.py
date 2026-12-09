"""CLI: run ingestion locally.

    python -m minicode.ingestion backfill --wait            # mock Graph + Speech -> out/blob
    python -m minicode.ingestion incremental
    python -m minicode.ingestion status
    python -m minicode.ingestion notify-demo          # mock: new upload -> notification -> queue -> delta sync
    python -m minicode.ingestion subscribe            # create/renew the Graph subscription (GRAPH_NOTIFICATION_URL)
    MINICODE_SOURCE=graph MINICODE_SITE_ID=... python -m minicode.ingestion backfill   # real Graph (az login)
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import secrets
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from minicode.ingestion.config import Settings, build_pipeline, build_store, build_subscription_manager
from minicode.ingestion.fakes import MockCloud
from minicode.ingestion.locking import build_sync_lock, run_exclusive
from minicode.ingestion.notifications import LocalQueue, SyncWorker, handle_webhook
from minicode.ingestion.pipeline import PipelineConfig, RunSummary
from minicode.ingestion.state import StateStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m minicode.ingestion", description="Minicode ingestion (week 2)")
    parser.add_argument("command", choices=["backfill", "incremental", "status", "subscribe", "unsubscribe", "notify-demo"])
    parser.add_argument("--source", choices=["mock", "graph"], help="overrides MINICODE_SOURCE (default mock)")
    parser.add_argument("--out", type=Path, help="local blob root (default out/blob, or MINICODE_LOCAL_STORE)")
    parser.add_argument("--storage", choices=["local", "azure"], help="overrides MINICODE_STORAGE")
    parser.add_argument("--speech", choices=["auto", "azure", "off"], help="overrides MINICODE_SPEECH")
    parser.add_argument("--days", type=int, help="look-back window in days (default 365)")
    parser.add_argument("--since", type=datetime.fromisoformat, help="explicit start date (ISO), overrides --days")
    parser.add_argument("--wait", action="store_true", help="poll Speech jobs until they finish")
    parser.add_argument("--poll-interval", type=float, default=30.0)
    parser.add_argument("--force", action="store_true", help="re-process recordings even if unchanged")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    s = Settings.from_env()
    if args.source:
        s.source = args.source
    if args.out:
        s.local_root = args.out
    if args.storage:
        s.storage = args.storage
    if args.speech:
        s.speech = args.speech
    if args.days:
        s.lookback_days = args.days

    if args.command == "status":
        stages = Counter(m.stage.value for m in StateStore(build_store(s)).all())
        print(json.dumps(dict(stages), indent=2))
        return 0

    # The in-process mock Speech finishes instantly; a real endpoint (Azure or the local fake) needs real polling.
    poll = args.poll_interval if s.source == "graph" or s.ai_endpoint else 0.0
    if s.ai_endpoint and s.source != "graph":
        poll = min(poll, 5.0)
    config = PipelineConfig(force=args.force, wait_for_speech=args.wait, poll_interval=poll)
    if args.command in ("subscribe", "unsubscribe", "notify-demo"):
        return _notifications(args.command, s, config)
    pipeline = build_pipeline(s, config=config)
    since = args.since.replace(tzinfo=args.since.tzinfo or UTC) if args.since else None
    if args.command == "backfill":
        def job() -> RunSummary:
            return pipeline.run_backfill(since=since or datetime.now(UTC) - timedelta(days=s.lookback_days))
    else:
        job = pipeline.run_incremental
    ran, summary = run_exclusive(build_sync_lock(build_store(s)), job, args.command)
    if not ran:
        print("another delta sync is running (sync lock held); try again when it finishes", file=sys.stderr)
        return 3

    for item in summary.items:
        print(f"  {item['outcome']:<24} {item['title']}")
    target = s.local_root if s.storage == "local" else s.blob_endpoint
    print(f"{summary.mode}: {dict(summary.outcomes)} (since {summary.since}) -> {target}")
    for err in summary.errors:
        print(f"  ERROR {err['title']}: {err['error']}", file=sys.stderr)
    return 1 if summary.errors else 0


def _notifications(command: str, s: Settings, config: PipelineConfig) -> int:
    """Graph subscription commands. With the mock source, Graph + webhook + queue all run in this process."""
    store = build_store(s)
    cloud: MockCloud | None = None
    if s.source == "mock":
        s.client_state = s.client_state or secrets.token_urlsafe(24)
        s.notification_url = s.notification_url or "https://localhost:7071/api/graph/notifications"
        cloud = MockCloud()
        state_secret = s.client_state

        def webhook(token: str) -> tuple[int, str]:
            r = handle_webhook({"validationToken": token}, b"", state_secret)
            return r.status, r.body

        cloud.webhook = webhook
    pipeline = build_pipeline(s, store=store, config=config, cloud=cloud)
    manager = build_subscription_manager(s, pipeline)

    if command == "unsubscribe":
        manager.delete()
        print("subscription deleted")
        return 0
    if command == "subscribe":
        print(json.dumps(manager.ensure(), indent=2))
        return 0

    # notify-demo (mock only): a new recording lands -> Graph notifies -> webhook enqueues -> worker runs a delta sync.
    if cloud is None:
        print("notify-demo needs the mock source (MINICODE_SOURCE=mock)", file=sys.stderr)
        return 2
    cursor = StateStore(store).get_cursor()
    if not cursor:
        print("no delta cursor yet -> running the backfill first")
        pipeline.run_backfill(since=datetime.now(UTC) - timedelta(days=s.lookback_days))
    elif m := re.search(r"token=v(\d+)", cursor):
        cloud.version = max(cloud.version, int(m.group(1)))  # fresh mock drive: continue after the stored delta token
    manager.delete()  # the previous run's mock subscription died with its process
    print("subscription:", json.dumps(manager.ensure()))
    for entry in cloud.spec.get("new_items", []):
        cloud.add_recording(entry)
        print(f"new recording uploaded: {entry['stem']}")
    queue = LocalQueue(s.local_root.parent / "queue")
    body = json.dumps(cloud.notification_payload()).encode()
    for attempt in (1, 2):  # Graph often sends several notifications for one upload; the worker coalesces them
        result = handle_webhook({}, body, s.client_state)
        print(f"webhook call {attempt}: HTTP {result.status}, {len(result.messages)} message(s) enqueued")
        for message in result.messages:
            queue.send(message)
    worker = SyncWorker(store, lambda: _summary(pipeline.run_incremental()), lock=build_sync_lock(store))
    for outcome in worker.drain(queue):
        print("worker:", json.dumps(outcome, default=str))
    print("next: python -m minicode.enrichment run  (enrich + index the new recording)")
    return 0


def _summary(summary: RunSummary) -> dict:
    return {"mode": summary.mode, "outcomes": dict(summary.outcomes), "errors": len(summary.errors),
            "titles": [i["title"] for i in summary.items]}


if __name__ == "__main__":
    raise SystemExit(main())
