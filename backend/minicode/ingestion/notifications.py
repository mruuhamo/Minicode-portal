"""Automatic ingestion of new minicodes: Graph change notifications -> queue -> delta sync.

Flow (see docs/week5-process-pilot.md):

1. `SubscriptionManager.ensure()` keeps one Graph subscription on the recordings drive (`/drives/{id}/root`;
   SharePoint drives only support subscriptions on the root, changeType `updated`). It runs from a timer and renews
   the subscription well before it expires (driveItem subscriptions live at most 42 300 minutes, ~29 days).
2. Graph POSTs notifications to the webhook Function. `handle_webhook` answers the `validationToken` handshake,
   checks `clientState` (shared secret, constant-time compare) and returns 202 quickly with *one* queue message per
   request. Notifications carry no item details for drives, so nothing else is needed from them.
3. The queue-triggered Function calls `SyncWorker.handle(message)`, which runs the normal incremental (delta) sync.
   Messages are coalesced: when a sync has *started* after the notification was received, the change is already
   included and the message is dropped. Bursts of uploads (video + transcript + metadata updates) cost one sync.

The hourly incremental timer stays as the safety net for missed notifications or an expired subscription.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from minicode.ingestion.graph import GraphClient
from minicode.ingestion.http import HttpError
from minicode.ingestion.locking import SyncLock, run_exclusive
from minicode.storage import INVENTORY, BlobStore, atomic_replace, get_json, put_json

log = logging.getLogger(__name__)

SUBSCRIPTION_PATH = "state/subscription.json"
LAST_SYNC_PATH = "state/last-sync.json"
MAX_LIFETIME = timedelta(minutes=42300)  # Graph limit for driveItem subscriptions
DEFAULT_LIFETIME = timedelta(days=29)
RENEW_BEFORE = timedelta(days=3)
QUEUE_NAME = "minicode-changes"


def _parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# --- subscription lifecycle -----------------------------------------------------------------------


@dataclass
class SubscriptionManager:
    client: GraphClient
    store: BlobStore
    drive_id: Callable[[], str]
    notification_url: str
    client_state: str
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    lifetime: timedelta = DEFAULT_LIFETIME
    renew_before: timedelta = RENEW_BEFORE

    def __post_init__(self) -> None:
        if not self.notification_url.startswith("https://") and "localhost" not in self.notification_url:
            raise ValueError("NOTIFICATION_URL must be a public https URL (Graph only calls https endpoints)")
        if len(self.client_state) < 16:
            raise ValueError("GRAPH_CLIENT_STATE must be a random secret of at least 16 characters")
        self.lifetime = min(self.lifetime, MAX_LIFETIME)

    @property
    def resource(self) -> str:
        return f"/drives/{self.drive_id()}/root"

    def current(self) -> dict[str, Any] | None:
        if not self.store.exists(INVENTORY, SUBSCRIPTION_PATH):
            return None
        return get_json(self.store, INVENTORY, SUBSCRIPTION_PATH)

    def _save(self, sub: dict[str, Any], action: str) -> dict[str, Any]:
        state = {k: sub.get(k) for k in ("id", "resource", "changeType", "notificationUrl", "expirationDateTime")}
        state.update(updatedAt=_iso(self.clock()), lastAction=action)
        put_json(self.store, INVENTORY, SUBSCRIPTION_PATH, state)  # never store clientState (it is a secret)
        return {**state, "action": action}

    def create(self) -> dict[str, Any]:
        body = {
            "changeType": "updated",
            "notificationUrl": self.notification_url,
            "resource": self.resource,
            "expirationDateTime": _iso(self.clock() + self.lifetime),
            "clientState": self.client_state,
        }
        # Graph validates notificationUrl synchronously (validationToken handshake) before it answers.
        sub = self.client.request("POST", "/subscriptions", json=body).json()
        log.info("created Graph subscription %s until %s", sub.get("id"), sub.get("expirationDateTime"))
        return self._save(sub, "created")

    def ensure(self) -> dict[str, Any]:
        """Create, renew or recreate so a valid subscription exists for at least `renew_before`."""
        state = self.current()
        now = self.clock()
        if not state or state.get("notificationUrl") != self.notification_url or state.get("resource") != self.resource:
            if state:
                self.delete()
            return self.create()
        expires = _parse(state["expirationDateTime"])
        if expires <= now:
            return {**self.create(), "action": "recreated"}
        if expires - now > self.renew_before:
            return {**state, "action": "unchanged"}
        try:
            sub = self.client.request("PATCH", f"/subscriptions/{state['id']}",
                                      json={"expirationDateTime": _iso(now + self.lifetime)}).json()
            return self._save({**state, **sub}, "renewed")
        except HttpError as e:
            if e.status_code != 404:
                raise
            log.warning("subscription %s no longer exists -> recreating", state["id"])
            return {**self.create(), "action": "recreated"}

    def delete(self) -> None:
        state = self.current()
        if state:
            try:
                self.client.request("DELETE", f"/subscriptions/{state['id']}")
            except HttpError as e:
                if e.status_code != 404:
                    raise
        self.store.delete(INVENTORY, SUBSCRIPTION_PATH)


# --- webhook --------------------------------------------------------------------------------------


@dataclass
class WebhookResult:
    status: int
    body: str = ""
    content_type: str = "text/plain"
    messages: list[dict[str, Any]] = field(default_factory=list)


def handle_webhook(params: Mapping[str, str], body: bytes, client_state: str,
                   clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> WebhookResult:
    """Graph webhook endpoint logic. Must answer within a few seconds, so it only enqueues.

    Returns the HTTP response plus the queue messages to send (the Function writes them via an output binding).
    """
    token = params.get("validationToken")
    if token is not None:
        # Subscription validation: echo the token as plain text within 10 s.
        return WebhookResult(200, token)
    if not client_state:
        log.error("GRAPH_CLIENT_STATE is not configured; rejecting notifications")
        return WebhookResult(503, "not configured")
    try:
        payload = json.loads(body or b"{}")
        values = payload.get("value")
        if not isinstance(values, list):
            raise ValueError("missing value[]")
    except (ValueError, AttributeError):
        return WebhookResult(400, "invalid notification payload")

    accepted = [v for v in values if isinstance(v, dict)
                and hmac.compare_digest(str(v.get("clientState", "")).encode(), client_state.encode())]
    if len(accepted) < len(values):
        log.warning("dropped %d notification(s) with a wrong clientState", len(values) - len(accepted))
    if not accepted:
        return WebhookResult(403, "clientState mismatch")

    lifecycle = sorted({v["lifecycleEvent"] for v in accepted if v.get("lifecycleEvent")})
    message = {
        "id": str(uuid.uuid4()),
        "reason": "lifecycle" if lifecycle and len(lifecycle) == len(accepted) else "change",
        "lifecycleEvents": lifecycle,
        "subscriptionIds": sorted({str(v.get("subscriptionId")) for v in accepted}),
        "notifications": len(accepted),
        "receivedAt": _iso(clock()),
    }
    return WebhookResult(202, "", messages=[message])


# --- queue ----------------------------------------------------------------------------------------


class MessageQueue(Protocol):
    def send(self, message: dict[str, Any]) -> None: ...

    def receive(self) -> Iterator[dict[str, Any]]:
        """Yield and remove pending messages (oldest first)."""
        ...


class InMemoryQueue:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def send(self, message: dict[str, Any]) -> None:
        self.items.append(json.loads(json.dumps(message)))

    def receive(self) -> Iterator[dict[str, Any]]:
        while self.items:
            yield self.items.pop(0)


class LocalQueue:
    """Directory of JSON files (dev / CLI). In Azure the Storage queue + queue trigger take this role."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq = 0

    def send(self, message: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            name = f"{datetime.now(UTC):%Y%m%dT%H%M%S%f}-{self._seq:04d}-{uuid.uuid4().hex[:6]}.json"
            tmp = self.root / (name + ".tmp")
            tmp.write_text(json.dumps(message), encoding="utf-8")
            atomic_replace(tmp, self.root / name)

    def receive(self) -> Iterator[dict[str, Any]]:
        for f in sorted(self.root.glob("*.json")):
            try:
                message = json.loads(f.read_text(encoding="utf-8"))
            finally:
                f.unlink(missing_ok=True)
            yield message


# --- worker ---------------------------------------------------------------------------------------


@dataclass
class SyncWorker:
    """Turns queue messages into incremental syncs, coalescing messages already covered by a later sync."""

    store: BlobStore
    run_sync: Callable[[], dict[str, Any]]
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    on_subscription_lost: Callable[[], Any] | None = None
    lock: SyncLock | None = None  # shared with the hourly timer so the two never sync at the same time

    def _known_subscription(self) -> str | None:
        if not self.store.exists(INVENTORY, SUBSCRIPTION_PATH):
            return None
        return get_json(self.store, INVENTORY, SUBSCRIPTION_PATH).get("id")

    def last_sync(self) -> dict[str, Any] | None:
        if not self.store.exists(INVENTORY, LAST_SYNC_PATH):
            return None
        return get_json(self.store, INVENTORY, LAST_SYNC_PATH)

    def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        known = self._known_subscription()
        ids = set(message.get("subscriptionIds") or [])
        if known and ids and known not in ids:
            # A stale or foreign subscription that still knows the clientState: ignore, the delta timer is the safety net.
            log.warning("ignoring notification for unknown subscription(s) %s", sorted(ids))
            return {"skipped": "unknown subscription", "message": message.get("id")}
        events = set(message.get("lifecycleEvents") or [])
        if events & {"subscriptionRemoved", "reauthorizationRequired"} and self.on_subscription_lost:
            self.on_subscription_lost()
        if message.get("reason") == "lifecycle" and not events & {"missed", "subscriptionRemoved"}:
            return {"skipped": "lifecycle event handled", "message": message.get("id")}
        received = _parse(message["receivedAt"])
        last = self.last_sync()
        if last and _parse(last["startedAt"]) >= received:
            return {"skipped": "covered by sync started " + last["startedAt"], "message": message.get("id")}
        started = self.clock()
        if self.lock is None:
            result = self.run_sync()
        else:
            ran, result = run_exclusive(self.lock, self.run_sync, f"notification sync {message.get('id')}")
            if not ran:
                # The running sync (or the next hourly timer) picks the change up; nothing to retry.
                return {"skipped": "sync already running", "message": message.get("id")}
        put_json(self.store, INVENTORY, LAST_SYNC_PATH,
                 {"startedAt": _iso(started), "finishedAt": _iso(self.clock()), "trigger": message.get("reason", "change"),
                  "message": message.get("id")})
        return {"synced": True, "message": message.get("id"), "result": result}

    def drain(self, queue: MessageQueue) -> list[dict[str, Any]]:
        return [self.handle(m) for m in queue.receive()]
