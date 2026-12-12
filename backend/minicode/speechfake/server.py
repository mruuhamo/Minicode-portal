"""HTTP fake of the Speech batch transcription API: the endpoints `SpeechBatchClient` uses, with the real shapes.

    POST   /speechtotext/transcriptions:submit?api-version=2024-11-15   -> 201 job (status NotStarted)
    GET    /speechtotext/transcriptions/{id}?api-version=...            -> job: NotStarted -> Running -> Succeeded|Failed
    GET    /speechtotext/transcriptions/{id}/files?api-version=...      -> Transcription + TranscriptionReport files
    GET    /results/{id}/{file}?sv=...&sig=...                          -> result JSON (pre-authenticated, no token)
    DELETE /speechtotext/transcriptions/{id}?api-version=...            -> 204

The `Authorization` / `Ocp-Apim-Subscription-Key` header is accepted but never checked. Jobs live in memory only.
The real service's error codes and some optional fields are best-effort guesses (open item #10 in final-report.md).
Bind it to localhost: in whisper mode it reads whatever local file a contentUrl points at.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import httpx

from minicode.ingestion.fakes import SAMPLES_DIR, speech_result_from_script

log = logging.getLogger(__name__)

API_VERSION = "2024-11-15"
TICKS = 10_000_000
_JOB_PATH = re.compile(r"/speechtotext/transcriptions/([0-9a-f-]{36})(/files)?")
_RESULT_PATH = re.compile(r"/results/([0-9a-f-]{36})/(contenturl_0\.json|report\.json)")


class TranscriptionError(RuntimeError):
    """Makes the job end as `Failed` with `properties.error = {code, message}`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class JobRequest:
    display_name: str
    locale: str
    content_urls: list[str]
    properties: dict[str, Any]

    @property
    def candidate_locales(self) -> list[str]:
        return list((self.properties.get("languageIdentification") or {}).get("candidateLocales") or [])


class Engine(Protocol):
    name: str
    background: bool  # True: run in a worker thread (slow); False: run during submit (instant, deterministic)

    def transcribe(self, request: JobRequest) -> dict[str, Any]: ...


class CannedEngine:
    """Returns a realistic result built from one of the sample speech scripts, chosen by display name."""

    name = "canned"
    background = False

    def __init__(self, scripts_dir: Path = SAMPLES_DIR / "speech", fail_match: str | None = None) -> None:
        self.scripts = sorted(scripts_dir.glob("*.txt"))
        self.fail_match = re.compile(fail_match) if fail_match else None

    def transcribe(self, request: JobRequest) -> dict[str, Any]:
        if self.fail_match and self.fail_match.search(request.display_name):
            raise TranscriptionError("InvalidData", "Failed to decode audio (canned failure).")
        if not self.scripts:
            text = "1|This is a canned transcript from the local Speech fake."
        else:
            digest = int(hashlib.sha1(request.display_name.encode()).hexdigest(), 16)
            text = self.scripts[digest % len(self.scripts)].read_text(encoding="utf-8")
        return speech_result_from_script(text, request.content_urls[0], request.locale)


@dataclass
class _Job:
    id: str
    request: JobRequest
    created: datetime
    status: str = "NotStarted"
    last_action: datetime | None = None
    polls: int = 0
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    done: threading.Event = field(default_factory=threading.Event)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_duration(seconds: float) -> str:
    """ISO 8601 duration like the service writes them: PT1M5.27S, PT0.8S, PT1H2M."""
    seconds = max(0.0, round(seconds, 2))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    out = "PT" + (f"{int(h)}H" if h else "") + (f"{int(m)}M" if m else "")
    if s or out == "PT":
        out += f"{s:.2f}".rstrip("0").rstrip(".") + "S"
    return out


def _err(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"code": code, "message": message}


class FakeSpeechService:
    """Transport-independent request handling (the HTTP layer below just adapts it)."""

    def __init__(self, engine: Engine | None = None, min_polls: int = 1,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.engine = engine or CannedEngine()
        self.min_polls = max(0, min_polls)  # status GETs a finished job still reports "Running" (exercises polling)
        self.clock = clock
        self.jobs: dict[str, _Job] = {}
        self._lock = threading.Lock()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speechfake")

    # --- dispatch -----------------------------------------------------------------------------------

    def handle(self, method: str, url: str, body: bytes, base: str) -> tuple[int, dict[str, Any] | None]:
        parts = urlsplit(url)
        path = parts.path.rstrip("/")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if m := _RESULT_PATH.fullmatch(path):
            return self._result(m.group(1), m.group(2)) if method == "GET" else _err(405, "MethodNotAllowed", method)
        if not path.startswith("/speechtotext/"):
            return _err(404, "NotFound", f"no route {path}")
        if query.get("api-version") != API_VERSION:
            return _err(400, "InvalidApiVersion", f"api-version must be {API_VERSION}")
        if path == "/speechtotext/transcriptions:submit":
            return self._submit(body, base) if method == "POST" else _err(405, "MethodNotAllowed", method)
        m = _JOB_PATH.fullmatch(path)
        job = self.jobs.get(m.group(1)) if m else None
        if job is None:
            return _err(404, "NotFound", "The transcription does not exist.")
        if m and m.group(2):
            return (200, self._files(job, base)) if method == "GET" else _err(405, "MethodNotAllowed", method)
        if method == "GET":
            job.polls += 1
            return 200, self._job_json(job, base)
        if method == "DELETE":
            with self._lock:
                self.jobs.pop(job.id, None)
            return 204, None
        return _err(405, "MethodNotAllowed", method)

    # --- endpoints ----------------------------------------------------------------------------------

    def _submit(self, body: bytes, base: str) -> tuple[int, dict[str, Any]]:
        try:
            data = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return _err(400, "InvalidPayload", "body is not JSON")
        if problem := _validate(data):
            return _err(400, "InvalidPayload", problem)
        request = JobRequest(display_name=data["displayName"], locale=data["locale"],
                             content_urls=list(data["contentUrls"]), properties=dict(data["properties"]))
        job = _Job(id=str(uuid.uuid4()), request=request, created=self.clock())
        with self._lock:
            self.jobs[job.id] = job
        if self.engine.background:
            self._worker.submit(self._run, job)
        else:
            self._run(job, report_running=False)
        return 201, self._job_json(job, base, submitted=True)

    def _run(self, job: _Job, report_running: bool = True) -> None:
        if report_running:
            job.status, job.last_action = "Running", self.clock()
        started = self.clock()
        try:
            job.result = self.engine.transcribe(job.request)
            job.status = "Succeeded"
            took = (self.clock() - started).total_seconds()
            audio = job.result.get("durationInTicks", 0) / TICKS
            log.info("job %s (%s) succeeded: %.0f s audio in %.1f s", job.id, job.request.display_name, audio, took)
        except TranscriptionError as e:
            job.status, job.error = "Failed", {"code": e.code, "message": e.message}
        except Exception as e:  # engine bug or unreadable input: fail the job like the service would
            log.exception("job %s failed", job.id)
            job.status, job.error = "Failed", {"code": "InternalServerError", "message": f"{type(e).__name__}: {e}"}
        job.last_action = self.clock()
        job.done.set()

    def _reported_status(self, job: _Job) -> str:
        if job.status in ("Succeeded", "Failed") and job.polls < self.min_polls:
            return "Running"
        return job.status

    def _job_json(self, job: _Job, base: str, submitted: bool = False) -> dict[str, Any]:
        url = f"{base}/speechtotext/transcriptions/{job.id}"
        status = "NotStarted" if submitted else self._reported_status(job)
        props = dict(job.request.properties)
        if status == "Succeeded" and job.result:
            props["durationMilliseconds"] = round(job.result.get("durationInTicks", 0) / TICKS * 1000)
        if status == "Failed" and job.error:
            props["error"] = job.error
        data: dict[str, Any] = {
            "self": f"{url}?api-version={API_VERSION}",
            "displayName": job.request.display_name,
            "locale": job.request.locale,
            "createdDateTime": _iso(job.created),
            "lastActionDateTime": _iso(job.last_action or job.created),
            "status": status,
            "model": {"self": f"{base}/speechtotext/models/base/00000000-0000-0000-0000-000000000000?api-version={API_VERSION}"},
            "links": {"files": f"{url}/files?api-version={API_VERSION}"},
            "properties": props,
        }
        return data

    def _files(self, job: _Job, base: str) -> dict[str, Any]:
        if self._reported_status(job) != "Succeeded":
            return {"values": []}
        sas = "sv=2024-11-04&sr=b&sig=local-fake"
        result = json.dumps(job.result).encode()
        files = []
        listing = (("report.json", "TranscriptionReport", 200), ("contenturl_0.json", "Transcription", len(result)))
        for name, kind, size in listing:
            files.append({
                "self": f"{base}/speechtotext/transcriptions/{job.id}/files/{name}?api-version={API_VERSION}",
                "name": name,
                "kind": kind,
                "properties": {"size": size},
                "createdDateTime": _iso(job.last_action or job.created),
                "links": {"contentUrl": f"{base}/results/{job.id}/{name}?{sas}"},
            })
        return {"values": files}

    def _result(self, job_id: str, name: str) -> tuple[int, dict[str, Any]]:
        job = self.jobs.get(job_id)
        if job is None or job.status != "Succeeded" or job.result is None:
            return _err(404, "NotFound", "The result does not exist.")
        if name == "report.json":
            return 200, {
                "successfulTranscriptionsCount": 1,
                "failedTranscriptionsCount": 0,
                "details": [{"source": job.request.content_urls[0], "status": "Succeeded"}],
            }
        return 200, job.result

    def wait(self, timeout: float | None = None) -> bool:
        """Test helper: block until every submitted job has finished."""
        return all(job.done.wait(timeout) for job in list(self.jobs.values()))

    def transport(self, base: str) -> httpx.MockTransport:
        """In-process httpx transport (no HTTP server): point SpeechBatchClient at `base` with this transport."""

        def handler(request: httpx.Request) -> httpx.Response:
            status, body = self.handle(request.method, str(request.url), request.content, base)
            return httpx.Response(status) if body is None else httpx.Response(status, json=body)

        return httpx.MockTransport(handler)

    def close(self) -> None:
        self._worker.shutdown(wait=False, cancel_futures=True)


def _validate(data: Any) -> str | None:
    if not isinstance(data, dict):
        return "body must be an object"
    urls = data.get("contentUrls")
    if not urls or not isinstance(urls, list) or not all(isinstance(u, str) and u for u in urls):
        return "contentUrls must be a non-empty list (contentContainerUrl is not supported by the fake)"
    for key in ("locale", "displayName"):
        if not isinstance(data.get(key), str) or not data[key]:
            return f"{key} is required"
    props = data.get("properties")
    if not isinstance(props, dict):
        return "properties is required"
    ttl = props.get("timeToLiveHours")
    if not isinstance(ttl, int) or not 6 <= ttl <= 744:
        return "properties.timeToLiveHours must be an integer between 6 and 744"
    lid = props.get("languageIdentification")
    if lid is not None:
        cands = lid.get("candidateLocales") if isinstance(lid, dict) else None
        if not isinstance(cands, list) or not 2 <= len(cands) <= 10:
            return "languageIdentification.candidateLocales needs 2 to 10 locales"
    dia = props.get("diarization")
    if isinstance(dia, dict) and dia.get("enabled"):
        n = dia.get("maxSpeakers", 2)
        if not isinstance(n, int) or not 2 <= n <= 36:
            return "diarization.maxSpeakers must be between 2 and 36"
    return None


# --- HTTP ---------------------------------------------------------------------------------------------


def _handler(service: FakeSpeechService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "minicode-speechfake/1"

        def _dispatch(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            host, port = self.server.server_address[:2]
            base = f"http://{self.headers.get('Host') or f'{host}:{port}'}"
            status, payload = service.handle(self.command, self.path, body, base)
            data = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            if status == 201 and payload:
                self.send_header("Location", payload["self"])
            if data:
                self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = _dispatch

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - BaseHTTPRequestHandler signature
            log.debug("%s %s", self.address_string(), format % args)

    return Handler


class SpeechFakeServer:
    """The fake on a real socket (port 0 = any free port). Usable as a context manager in tests."""

    def __init__(self, service: FakeSpeechService | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        self.service = service or FakeSpeechService()
        self.httpd = ThreadingHTTPServer((host, port), _handler(self.service))
        self.httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> SpeechFakeServer:
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="speechfake-http", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.service.close()

    def __enter__(self) -> SpeechFakeServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
