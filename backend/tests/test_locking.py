from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from azure.core.exceptions import HttpResponseError, ResourceExistsError

from minicode.ingestion.locking import BlobLeaseLock, FileLock, InMemoryLock, build_sync_lock, run_exclusive
from minicode.ingestion.notifications import LAST_SYNC_PATH, SyncWorker
from minicode.storage import INVENTORY, LocalBlobStore

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def test_file_lock_is_exclusive_across_instances_and_released(tmp_path: Path) -> None:
    path = tmp_path / "locks" / "delta-sync.lock"
    a, b = FileLock(path, clock=lambda: NOW), FileLock(path, clock=lambda: NOW)
    assert a.acquire()
    assert not b.acquire()
    b.release()  # not the owner: must not delete a's lock
    assert path.exists()
    a.release()
    assert b.acquire()


def test_file_lock_takes_over_a_stale_lock(tmp_path: Path) -> None:
    path = tmp_path / "delta-sync.lock"
    assert FileLock(path, ttl=timedelta(minutes=5), clock=lambda: NOW).acquire()  # crashed holder, never released
    later = FileLock(path, ttl=timedelta(minutes=5), clock=lambda: NOW + timedelta(minutes=6))
    assert later.acquire()


def test_run_exclusive_skips_and_logs_when_busy(caplog: pytest.LogCaptureFixture) -> None:
    lock = InMemoryLock()
    calls: list[int] = []
    assert lock.acquire()
    with caplog.at_level("INFO"):
        assert run_exclusive(lock, lambda: calls.append(1), "hourly delta sync") == (False, None)
    assert calls == [] and "hourly delta sync skipped" in caplog.text
    lock.release()
    assert run_exclusive(lock, lambda: "done", "x") == (True, "done")
    assert lock.acquire()  # released after the run


def test_run_exclusive_releases_on_error() -> None:
    lock = InMemoryLock()
    with pytest.raises(RuntimeError):
        run_exclusive(lock, lambda: (_ for _ in ()).throw(RuntimeError("boom")), "x")
    assert lock.acquire()


class FakeLease:
    def __init__(self) -> None:
        self.renewed = 0
        self.released = False

    def renew(self) -> None:
        self.renewed += 1

    def release(self) -> None:
        self.released = True


class FakeBlob:
    def __init__(self, leased: bool = False) -> None:
        self.leased = leased
        self.lease = FakeLease()
        self.durations: list[int] = []

    def upload_blob(self, data: bytes, overwrite: bool) -> None:
        raise ResourceExistsError("exists")

    def acquire_lease(self, lease_duration: int) -> FakeLease:
        self.durations.append(lease_duration)
        if self.leased:
            err = HttpResponseError("LeaseAlreadyPresent")
            err.status_code = 409
            raise err
        return self.lease


def test_blob_lease_lock_acquires_renews_and_releases() -> None:
    blob = FakeBlob()
    lock = BlobLeaseLock(blob, renew_every=0.01)
    assert lock.acquire()
    assert blob.durations == [60]
    import time

    deadline = time.monotonic() + 2
    while blob.lease.renewed == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    lock.release()
    assert blob.lease.renewed > 0 and blob.lease.released


def test_blob_lease_lock_returns_false_when_leased() -> None:
    assert not BlobLeaseLock(FakeBlob(leased=True)).acquire()


def test_build_sync_lock_uses_a_lock_file_for_the_local_store(tmp_path: Path) -> None:
    lock = build_sync_lock(LocalBlobStore(tmp_path))
    assert isinstance(lock, FileLock) and lock.path == tmp_path / INVENTORY / "locks" / "delta-sync.lock"


def test_worker_skips_without_recording_a_sync_when_the_timer_holds_the_lock(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    timer_lock, worker_lock = build_sync_lock(store), build_sync_lock(store)
    syncs: list[int] = []
    worker = SyncWorker(store, lambda: syncs.append(1) or {}, clock=lambda: NOW, lock=worker_lock)
    message = {"id": "m1", "receivedAt": NOW.isoformat(), "subscriptionIds": []}
    assert timer_lock.acquire()
    assert worker.handle(message) == {"skipped": "sync already running", "message": "m1"}
    assert syncs == [] and not store.exists(INVENTORY, LAST_SYNC_PATH)
    timer_lock.release()
    assert worker.handle(message)["synced"] and syncs == [1]
