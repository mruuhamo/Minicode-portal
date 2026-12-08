"""Distributed lock so only one delta sync runs at a time (open item #18).

The hourly `ingest_timer`, the queue-triggered `notification_worker` and the manual `manage/ingest` endpoint all
run the same incremental sync. Without a lock they can overlap (the timer fires while a notification burst is being
processed, or the Function App scales out). Both share the Graph delta link and the manifest, so overlapping runs
waste Graph/Speech calls and can write the manifest twice.

* `BlobLeaseLock` (Azure): a 60 s lease on `inventory/locks/<name>`, renewed every 20 s by a daemon thread while the
  sync runs. If the host dies, the lease expires on its own after 60 s.
* `FileLock` (local/mock mode): an exclusive-create lock file holding the owner and an expiry. A lock older than
  its TTL is treated as stale and taken over, which matches the lease behaviour when a process crashes.

A caller that cannot get the lock skips its run and logs it. The sync that holds the lock covers the same delta, and
the hourly timer is the safety net for changes that arrive after that sync has read the delta.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from minicode.storage import INVENTORY, AzureBlobStore, BlobStore, LocalBlobStore

log = logging.getLogger(__name__)

SYNC_LOCK_NAME = "delta-sync"
LEASE_SECONDS = 60
RENEW_EVERY_SECONDS = 20
LOCAL_TTL = timedelta(hours=2)


class SyncLock(Protocol):
    def acquire(self) -> bool: ...

    def release(self) -> None: ...


@contextmanager
def try_lock(lock: SyncLock) -> Iterator[bool]:
    """`with try_lock(lock) as acquired:`; releases only when acquired."""
    acquired = lock.acquire()
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


def run_exclusive(lock: SyncLock, fn: Callable[[], Any], what: str) -> tuple[bool, Any]:
    """Run `fn` under the lock. Returns (ran, result); logs and returns (False, None) when another run holds it."""
    with try_lock(lock) as acquired:
        if not acquired:
            log.info("%s skipped: another delta sync holds the lock", what)
            return False, None
        return True, fn()


class InMemoryLock:
    """Process-local lock for tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        return self._lock.acquire(blocking=False)

    def release(self) -> None:
        self._lock.release()


class FileLock:
    """Exclusive-create lock file with a TTL (local dev and mock mode; works across processes on one machine)."""

    def __init__(self, path: Path, ttl: timedelta = LOCAL_TTL,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.path = Path(path)
        self.ttl = ttl
        self.clock = clock
        self.owner = uuid.uuid4().hex

    def _create(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"owner": self.owner, "expiresAt": (self.clock() + self.ttl).isoformat()}, f)
        return True

    def _stale(self) -> bool:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return datetime.fromisoformat(data["expiresAt"]) <= self.clock()
        except FileNotFoundError:
            return True
        except (ValueError, KeyError, OSError):
            # Half-written by a crashed process: stale once the file itself is older than the TTL.
            try:
                age = self.clock().timestamp() - self.path.stat().st_mtime
            except FileNotFoundError:
                return True
            return age > self.ttl.total_seconds()

    def acquire(self) -> bool:
        if self._create():
            return True
        if self._stale():
            log.warning("taking over stale sync lock %s", self.path)
            self.path.unlink(missing_ok=True)
            return self._create()
        return False

    def release(self) -> None:
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("owner") == self.owner:
                self.path.unlink(missing_ok=True)
        except (FileNotFoundError, ValueError):
            pass


class BlobLeaseLock:
    """Azure Blob lease on `<container>/locks/<name>`, auto-renewed while held."""

    def __init__(self, blob_client: Any, lease_seconds: int = LEASE_SECONDS,
                 renew_every: float = RENEW_EVERY_SECONDS) -> None:
        self.blob = blob_client
        self.lease_seconds = lease_seconds
        self.renew_every = renew_every
        self._lease: Any = None
        self._stop = threading.Event()
        self._renewer: threading.Thread | None = None

    def acquire(self) -> bool:
        from azure.core.exceptions import HttpResponseError, ResourceExistsError

        try:
            self.blob.upload_blob(b"", overwrite=False)
        except ResourceExistsError:
            pass
        try:
            self._lease = self.blob.acquire_lease(lease_duration=self.lease_seconds)
        except HttpResponseError as e:
            if getattr(e, "status_code", None) == 409:  # LeaseAlreadyPresent
                return False
            raise
        self._stop.clear()
        self._renewer = threading.Thread(target=self._renew_loop, name="sync-lock-renewer", daemon=True)
        self._renewer.start()
        return True

    def _renew_loop(self) -> None:
        while not self._stop.wait(self.renew_every):
            try:
                self._lease.renew()
            except Exception:  # noqa: BLE001 - keep the sync running; the lease may lapse and another run may start
                log.exception("sync lock lease renewal failed")

    def release(self) -> None:
        self._stop.set()
        if self._renewer:
            self._renewer.join(timeout=5)
        if self._lease is not None:
            try:
                self._lease.release()
            except Exception:  # noqa: BLE001 - an expired lease frees itself
                log.warning("sync lock release failed; the lease expires in %ss", self.lease_seconds)
            self._lease = None


def build_sync_lock(store: BlobStore, name: str = SYNC_LOCK_NAME) -> SyncLock:
    """Lock matching the blob store: a blob lease in Azure, a lock file under the local store otherwise."""
    if isinstance(store, AzureBlobStore):
        return BlobLeaseLock(store.service.get_blob_client(INVENTORY, f"locks/{name}"))
    if isinstance(store, LocalBlobStore):
        return FileLock(store.root / INVENTORY / "locks" / f"{name}.lock")
    return _MEMORY_LOCKS.setdefault(name, InMemoryLock())


_MEMORY_LOCKS: dict[str, InMemoryLock] = {}
