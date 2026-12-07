from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from minicode.ingestion.config import Settings, build_pipeline, build_subscription_manager
from minicode.ingestion.fakes import MockCloud
from minicode.ingestion.http import HttpError
from minicode.ingestion.notifications import (
    LAST_SYNC_PATH,
    SUBSCRIPTION_PATH,
    InMemoryQueue,
    LocalQueue,
    SyncWorker,
    handle_webhook,
)
from minicode.storage import INVENTORY, LocalBlobStore, get_json, put_json

SECRET = "s3cret-client-state-value"
URL = "https://func.example.net/api/graph/notifications?code=abc"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _webhook(token: str) -> tuple[int, str]:
    r = handle_webhook({"validationToken": token}, b"", SECRET)
    return r.status, r.body


@pytest.fixture
def env(tmp_path: Path):  # noqa: ANN201
    clock = Clock(NOW)
    cloud = MockCloud(now=NOW, webhook=_webhook)
    store = LocalBlobStore(tmp_path / "blob")
    s = Settings(source="mock", local_root=tmp_path / "blob", notification_url=URL, client_state=SECRET)
    pipeline = build_pipeline(s, store=store, cloud=cloud, clock=clock)
    return cloud, store, pipeline, build_subscription_manager(s, pipeline, clock=clock), clock


# --- webhook ---------------------------------------------------------------------------------------


def test_validation_token_is_echoed_as_plain_text() -> None:
    r = handle_webhook({"validationToken": "abc 123"}, b"", SECRET)
    assert (r.status, r.body, r.content_type, r.messages) == (200, "abc 123", "text/plain", [])


def test_notifications_with_valid_client_state_become_one_message() -> None:
    body = {"value": [{"subscriptionId": "s1", "clientState": SECRET}, {"subscriptionId": "s1", "clientState": SECRET},
                      {"subscriptionId": "s2", "clientState": "forged"}]}
    r = handle_webhook({}, json.dumps(body).encode(), SECRET, clock=lambda: NOW)
    assert r.status == 202 and len(r.messages) == 1
    m = r.messages[0]
    assert m["subscriptionIds"] == ["s1"] and m["notifications"] == 2 and m["receivedAt"] == "2026-06-01T12:00:00Z"
    assert m["reason"] == "change"


@pytest.mark.parametrize(("body", "secret", "status"), [
    (b'{"value": [{"clientState": "wrong"}]}', SECRET, 403),
    (b"not json", SECRET, 400),
    (b'{"nope": 1}', SECRET, 400),
    (b'{"value": [{"clientState": "x"}]}', "", 503),
])
def test_webhook_rejects_bad_requests(body: bytes, secret: str, status: int) -> None:
    r = handle_webhook({}, body, secret)
    assert r.status == status and not r.messages


# --- subscription lifecycle -----------------------------------------------------------------------


def test_subscription_create_unchanged_renew(env) -> None:  # noqa: ANN001
    cloud, store, _, manager, clock = env
    created = manager.ensure()
    assert created["action"] == "created" and created["resource"] == f"/drives/{cloud.drive_id}/root"
    sub = cloud.subscriptions[created["id"]]
    assert sub["clientState"] == SECRET and sub["changeType"] == "updated" and sub["notificationUrl"] == URL
    assert "clientState" not in get_json(store, INVENTORY, SUBSCRIPTION_PATH)  # secret never persisted

    clock.now = NOW + timedelta(days=20)
    assert manager.ensure()["action"] == "unchanged"
    clock.now = NOW + timedelta(days=27)  # < 3 days left
    renewed = manager.ensure()
    assert renewed["action"] == "renewed" and renewed["id"] == created["id"]
    assert renewed["expirationDateTime"] == "2026-07-27T12:00:00Z" == cloud.subscriptions[created["id"]]["expirationDateTime"]


def test_subscription_recreated_when_missing_or_expired(env) -> None:  # noqa: ANN001
    cloud, _, _, manager, clock = env
    first = manager.ensure()
    cloud.subscriptions.clear()  # e.g. removed by Graph
    clock.now = cloud.now = NOW + timedelta(days=28)
    again = manager.ensure()
    assert again["action"] == "recreated" and again["id"] != first["id"] and len(cloud.subscriptions) == 1
    clock.now = cloud.now = NOW + timedelta(days=90)
    assert manager.ensure()["action"] == "recreated"


def test_subscription_creation_fails_when_handshake_fails(env) -> None:  # noqa: ANN001
    cloud, *_, manager, _ = env
    cloud.webhook = lambda token: (200, "wrong")
    with pytest.raises(HttpError) as e:
        manager.ensure()
    assert e.value.status_code == 400 and not cloud.subscriptions


def test_subscription_manager_validates_settings(env) -> None:  # noqa: ANN001
    _, _, pipeline, _, _ = env
    with pytest.raises(ValueError, match="https"):
        build_subscription_manager(Settings(notification_url="http://x.example/api", client_state=SECRET), pipeline)
    with pytest.raises(ValueError, match="16"):
        build_subscription_manager(Settings(notification_url=URL, client_state="short"), pipeline)
    with pytest.raises(ValueError, match="required"):
        build_subscription_manager(Settings(), pipeline)


# --- queue + worker -------------------------------------------------------------------------------


def test_new_upload_flows_from_notification_to_delta_sync(env) -> None:  # noqa: ANN001
    cloud, store, pipeline, manager, clock = env
    pipeline.run_backfill()
    manager.ensure()
    clock.now = NOW + timedelta(minutes=5)
    cloud.add_recording(cloud.spec["new_items"][0])

    queue = InMemoryQueue()
    payload = json.dumps(cloud.notification_payload()).encode()
    for _ in range(3):  # Graph sends several notifications for one upload
        r = handle_webhook({}, payload, SECRET, clock=clock)
        assert r.status == 202
        queue.send(r.messages[0])

    runs: list[dict] = []

    def sync() -> dict:
        clock.now += timedelta(seconds=30)
        s = pipeline.run_incremental()
        runs.append(dict(s.outcomes))
        return dict(s.outcomes)

    results = SyncWorker(store, sync, clock=clock).drain(queue)
    assert len(runs) == 1 and runs[0]["ingested_vtt"] == 1
    assert results[0]["synced"] and [r.get("skipped", "")[:10] for r in results[1:]] == ["covered by"] * 2
    assert get_json(store, INVENTORY, LAST_SYNC_PATH)["trigger"] == "change"

    # a notification received after the last sync started triggers a new one
    clock.now += timedelta(minutes=10)
    later = handle_webhook({}, payload, SECRET, clock=clock).messages[0]
    assert SyncWorker(store, sync, clock=clock).handle(later)["synced"] and len(runs) == 2


def test_lifecycle_events(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    lost: list[int] = []
    syncs: list[int] = []
    worker = SyncWorker(store, lambda: syncs.append(1) or {}, clock=lambda: NOW, on_subscription_lost=lambda: lost.append(1))
    body = {"value": [{"subscriptionId": "s1", "clientState": SECRET, "lifecycleEvent": "subscriptionRemoved"}]}
    msg = handle_webhook({}, json.dumps(body).encode(), SECRET, clock=lambda: NOW).messages[0]
    assert msg["reason"] == "lifecycle"
    assert worker.handle(msg)["synced"] and lost == [1] and syncs == [1]  # removed: recreate + catch up via delta
    msg["lifecycleEvents"] = ["reauthorizationRequired"]
    assert "skipped" in worker.handle(msg) and lost == [1, 1] and syncs == [1]


def test_local_queue_is_fifo_and_consumes(tmp_path: Path) -> None:
    q = LocalQueue(tmp_path / "q")
    for i in range(3):
        q.send({"n": i})
    assert [m["n"] for m in q.receive()] == [0, 1, 2]
    assert list(q.receive()) == []


def test_cli_notify_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from minicode.ingestion.__main__ import main

    for var in ("MINICODE_DATA_DIR", "GRAPH_NOTIFICATION_URL", "GRAPH_CLIENT_STATE", "MINICODE_STORAGE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MINICODE_SOURCE", "mock")
    assert main(["notify-demo", "--out", str(tmp_path / "blob"), "--wait", "--poll-interval", "0"]) == 0
    out = capsys.readouterr().out
    assert "running the backfill first" in out and "HTTP 202" in out
    assert '"ingested_vtt": 1' in out and "covered by sync" in out
    assert not list((tmp_path / "queue").glob("*.json"))


def test_worker_ignores_unknown_subscription(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    put_json(store, INVENTORY, SUBSCRIPTION_PATH, {"id": "current"})
    syncs: list[int] = []
    worker = SyncWorker(store, lambda: syncs.append(1) or {}, clock=lambda: NOW)
    body = {"value": [{"subscriptionId": "stale", "clientState": SECRET}]}
    stale = handle_webhook({}, json.dumps(body).encode(), SECRET, clock=lambda: NOW).messages[0]
    assert worker.handle(stale)["skipped"] == "unknown subscription" and syncs == []
    body["value"][0]["subscriptionId"] = "current"
    ok = handle_webhook({}, json.dumps(body).encode(), SECRET, clock=lambda: NOW).messages[0]
    assert worker.handle(ok)["synced"] and syncs == [1]


def test_http_errors_redact_query_strings() -> None:
    import httpx

    from minicode.ingestion.http import redact_url

    assert redact_url("https://x.blob.core.windows.net/a.mp4?sv=1&sig=SECRET") == "https://x.blob.core.windows.net/a.mp4?<redacted>"
    err = HttpError(httpx.Response(403, request=httpx.Request("GET", "https://dl.example/f?tempauth=SECRET")))
    assert "SECRET" not in str(err)
