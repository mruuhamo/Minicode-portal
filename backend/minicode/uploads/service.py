"""Admin "Upload minicode": draft -> video -> transcript (Speech or file) -> summary -> save (catalogue + index).

A draft is a JSON blob (`artifacts/uploads/{draftId}.json`) so the flow survives across Function instances:

    create -> PUT video chunks -> transcribe (Speech job, polled by GET) | upload transcript file
           -> optional AI summary (enrichment LLM on the attached transcript) -> save | cancel

Save writes the same artifacts the ingestion pipeline writes (recording metadata, parsed transcript, chunks and a
`chunked` manifest with `origin="upload"`), then a catalogue document whose admin-entered values are overrides
(so a later re-enrichment can never replace them), and indexes it. The saved minicode is visible immediately.
The minicode id is the uploaded file's drive item id, so the delta sync recognises the file instead of adding a
duplicate (see IngestionPipeline.process).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from minicode.enrichment.inputs import EnrichmentInput, load_input, mmss
from minicode.enrichment.pipeline import source_fields
from minicode.enrichment.repository import PatchError, compute_effective, new_document, utcnow, validate_patch
from minicode.enrichment.schema import PROMPT_VERSION
from minicode.ingestion.audio import AUDIO_CONTENT_TYPE, AUDIO_EXTENSION, AudioExtractor
from minicode.ingestion.chunking import chunk_transcript
from minicode.ingestion.speech import SUCCEEDED, SpeechBatchClient
from minicode.ingestion.state import Manifest, Stage, StateStore
from minicode.ingestion.transcripts import Cue, Transcript, TranscriptParseError, parse_speech_result
from minicode.inventory.models import Recording, RecordingStatus
from minicode.naming import normalize_title
from minicode.storage import ARTIFACTS, TRANSCRIPTS, BlobStore, get_json, put_json
from minicode.uploads.parsers import MAX_TRANSCRIPT_BYTES, is_timed, parse_transcript_file, transcript_kind
from minicode.uploads.sinks import CHUNK_MULTIPLE, VIDEO_TYPES, VideoSink, safe_file_name

log = logging.getLogger(__name__)
ORIGIN = "upload"
DRAFT_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_CHUNK_BYTES = 16 * 1024 * 1024  # per request; the SPA sends 3.2 MB chunks (Functions caps bodies at ~100 MB)
_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")
REQUIRED = ("title", "presenter", "date", "topics", "contentType", "level", "summary")
SAVE_FIELDS = (*REQUIRED, "takeaways")


class UploadError(ValueError):
    """Client error (400 unless `status` says otherwise); `fields` holds per-field messages for inline errors."""

    def __init__(self, message: str, status: int = 400, fields: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.fields = fields or {}


class UploadService:
    def __init__(
        self,
        store: BlobStore,
        repository: Any,
        enricher: Any,
        indexer: Any,
        sink: VideoSink,
        speech: Callable[[], SpeechBatchClient | None],
        audio: Callable[[], AudioExtractor],
        *,
        max_video_bytes: int = 2 * 1024**3,
        folder: str = "Minicode uploads",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.repo = repository
        self.enricher = enricher
        self.indexer = indexer
        self.sink = sink
        self._speech_factory = speech
        self._speech: SpeechBatchClient | None = None
        self._audio_factory = audio
        self.max_video_bytes = max_video_bytes
        self.folder = folder
        self.clock = clock

    @property
    def speech(self) -> SpeechBatchClient | None:
        if self._speech is None:
            self._speech = self._speech_factory()
        return self._speech

    # --- drafts ---------------------------------------------------------------------------------------

    @staticmethod
    def _path(draft_id: str) -> str:
        if not DRAFT_ID.match(draft_id or ""):
            raise UploadError("upload not found", 404)
        return f"uploads/{draft_id}.json"

    def _load(self, draft_id: str) -> dict[str, Any]:
        path = self._path(draft_id)
        if not self.store.exists(ARTIFACTS, path):
            raise UploadError("upload not found", 404)
        return get_json(self.store, ARTIFACTS, path)

    def _save(self, draft: dict[str, Any]) -> dict[str, Any]:
        draft["updatedAt"] = self.clock().isoformat(timespec="seconds")
        put_json(self.store, ARTIFACTS, self._path(draft["id"]), draft)
        return draft

    def create(self, user: str) -> dict[str, Any]:
        now = self.clock().isoformat(timespec="seconds")
        draft = {"id": uuid.uuid4().hex, "createdBy": user, "createdAt": now, "video": None,
                 "transcript": {"status": "none"}, "ai": None}
        return self.view(self._save(draft))

    def get(self, draft_id: str) -> dict[str, Any]:
        draft = self._load(draft_id)
        if draft["transcript"].get("status") == "transcribing":
            draft = self._poll(draft)
        return self.view(draft)

    def view(self, draft: dict[str, Any]) -> dict[str, Any]:
        from minicode.search.service import stream_embed_url

        video = draft.get("video")
        v = None
        if video:
            v = {k: video.get(k) for k in ("fileName", "size", "received", "complete", "itemId", "webUrl", "contentType")}
            v["embedUrl"] = stream_embed_url(video.get("webUrl"), video.get("listItemUniqueId"))
        t = dict(draft["transcript"])
        t.pop("jobUrl", None)
        if t.get("status") == "ready":
            cues = self._transcript(draft["id"]).cues
            t["preview"] = [{"start": c.start, "startLabel": mmss(c.start) if t.get("timed") else None,
                             "speaker": c.speaker, "text": c.text[:200]} for c in cues[:6]]
        return {"id": draft["id"], "createdBy": draft.get("createdBy"), "createdAt": draft.get("createdAt"),
                "video": v, "transcript": t, "ai": draft.get("ai"), "maxVideoBytes": self.max_video_bytes,
                "chunkBytes": CHUNK_MULTIPLE * 10, "folder": self.folder}

    # --- video ----------------------------------------------------------------------------------------

    def put_video_chunk(self, draft_id: str, file_name: str | None, content_range: str | None, data: bytes,
                        content_type: str | None = None) -> dict[str, Any]:
        draft = self._load(draft_id)
        m = _RANGE.match((content_range or "").strip())
        if not m:
            raise UploadError("Content-Range header 'bytes start-end/total' is required")
        start, end, total = (int(x) for x in m.groups())
        if end < start or end >= total or len(data) != end - start + 1:
            raise UploadError("Content-Range does not match the request body")
        if total > self.max_video_bytes:
            raise UploadError(f"the video is larger than the {self.max_video_bytes // (1024 * 1024)} MB limit", 413)
        if len(data) > MAX_CHUNK_BYTES:
            raise UploadError(f"chunks can be at most {MAX_CHUNK_BYTES // (1024 * 1024)} MB", 413)
        if end + 1 < total and len(data) % CHUNK_MULTIPLE:
            raise UploadError(f"chunks other than the last must be a multiple of {CHUNK_MULTIPLE} bytes")
        video = draft.get("video")
        if start == 0:
            name = safe_file_name(file_name or "")
            ext = PurePosixPath(name).suffix.lower()
            if ext not in VIDEO_TYPES:
                raise UploadError(f"unsupported video type; allowed: {', '.join(VIDEO_TYPES)}", 415)
            if draft["transcript"].get("status") == "transcribing":
                raise UploadError("wait for the transcription to finish before replacing the video", 409)
            self._drop_video(video)  # replacing a previous upload of this draft
            session = self.sink.start(draft_id, name, total, VIDEO_TYPES[ext])
            video = {"fileName": name, "size": total, "received": 0, "complete": False, "session": session,
                     "contentType": VIDEO_TYPES[ext]}
            draft["video"] = video
        elif not video or video.get("complete") or video.get("size") != total:
            raise UploadError("no upload in progress for this video; start again from the first chunk", 409)
        if start != video["received"]:
            raise UploadError(f"expected the chunk starting at byte {video['received']}", 409)
        try:
            done = self.sink.write(video["session"], start, data, total)
        except ValueError as e:
            raise UploadError(str(e), 409) from e
        video["received"] = end + 1
        if done:
            video.update(complete=True, itemId=done.item_id, fileName=done.file_name, size=done.size, etag=done.etag,
                         webUrl=done.web_url, listItemUniqueId=done.list_item_unique_id, folder=done.folder)
            video.pop("session", None)
            log.info("upload %s: video %s stored as %s (%d bytes)", draft_id, done.file_name, done.item_id, done.size)
        return self.view(self._save(draft))

    def _drop_video(self, video: dict[str, Any] | None) -> None:
        if not video:
            return
        if video.get("complete") and video.get("itemId"):
            if self.repo.get(video["itemId"]) is None:  # never delete the video of a saved minicode
                self.sink.delete(video["itemId"])
        elif video.get("session"):
            self.sink.abort(video["session"])

    # --- transcript -----------------------------------------------------------------------------------

    def _transcript_path(self, draft_id: str) -> str:
        return f"uploads/{draft_id}.json"

    def _transcript(self, draft_id: str) -> Transcript:
        data = get_json(self.store, TRANSCRIPTS, self._transcript_path(draft_id))
        cues = [Cue(c["start"], c["end"], c["text"], c.get("speaker")) for c in data["cues"]]
        return Transcript(data["recordingId"], data["source"], cues, data.get("language"))

    def _attach(self, draft: dict[str, Any], transcript: Transcript, file_name: str | None) -> None:
        put_json(self.store, TRANSCRIPTS, self._transcript_path(draft["id"]), transcript.to_dict())
        draft["transcript"] = {"status": "ready", "fileName": file_name, "source": transcript.source,
                               "cueCount": len(transcript.cues), "timed": is_timed(transcript.source),
                               "language": transcript.language, "duration": round(transcript.duration)}
        draft["ai"] = None  # a summary made from another transcript is stale

    def put_transcript(self, draft_id: str, file_name: str | None, data: bytes) -> dict[str, Any]:
        draft = self._load(draft_id)
        if draft["transcript"].get("status") == "transcribing":
            raise UploadError("a transcription is running; wait for it to finish first", 409)
        if not data:
            raise UploadError("the transcript file is empty")
        if len(data) > MAX_TRANSCRIPT_BYTES:
            raise UploadError(f"transcript files can be at most {MAX_TRANSCRIPT_BYTES // (1024 * 1024)} MB", 413)
        name = safe_file_name(file_name or "")
        try:
            kind = transcript_kind(name)
            transcript = parse_transcript_file(name, data, draft_id)
        except TranscriptParseError as e:
            raise UploadError(f"could not read the transcript: {e}") from e
        self.store.put_bytes(TRANSCRIPTS, f"uploads/{draft_id}.raw.{kind}", data)
        self._attach(draft, transcript, name)
        return self.view(self._save(draft))

    def transcribe(self, draft_id: str) -> dict[str, Any]:
        draft = self._load(draft_id)
        video = draft.get("video") or {}
        if not video.get("complete"):
            raise UploadError("upload the video before transcribing it", 409)
        if draft["transcript"].get("status") == "transcribing":
            return self.view(draft)
        speech = self.speech
        if speech is None:
            raise UploadError("Speech transcription is not configured (AI_SERVICES_ENDPOINT)", 409)
        audio_path = f"audio/upload-{draft_id}.{AUDIO_EXTENSION}"
        audio = self._audio_factory().extract(self.sink.download_url(video["itemId"]))
        self.store.put_bytes(ARTIFACTS, audio_path, audio, AUDIO_CONTENT_TYPE)
        job = speech.submit(self.store.get_read_url(ARTIFACTS, audio_path), display_name=f"minicode-upload-{draft_id}")
        draft["transcript"] = {"status": "transcribing", "jobUrl": job.url, "fileName": video.get("fileName"),
                               "startedAt": self.clock().isoformat(timespec="seconds")}
        draft["ai"] = None
        log.info("upload %s: speech job submitted", draft_id)
        return self.view(self._save(self._poll(draft)))

    def _poll(self, draft: dict[str, Any]) -> dict[str, Any]:
        t = draft["transcript"]
        speech = self.speech
        if speech is None or not t.get("jobUrl"):
            return draft
        try:
            job = speech.get(t["jobUrl"])
            if not job.done:
                return draft
            if job.status != SUCCEEDED:
                raise RuntimeError(job.error or "transcription failed")
            transcript = parse_speech_result(speech.fetch_result(t["jobUrl"]), draft["id"])
            if not transcript.cues:
                raise RuntimeError("no speech was recognised in the video")
            self._attach(draft, transcript, t.get("fileName"))
        except Exception as e:  # noqa: BLE001 - shown to the admin, who can retry or upload a transcript file
            log.warning("upload %s: transcription failed: %s", draft["id"], e)
            draft["transcript"] = {"status": "failed", "error": f"Transcription failed: {e}"[:500]}
        self._cleanup_job(t.get("jobUrl"), draft["id"])
        return self._save(draft)

    def _cleanup_job(self, job_url: str | None, draft_id: str) -> None:
        if job_url and self.speech is not None:
            try:
                self.speech.delete(job_url)
            except Exception as e:  # noqa: BLE001 - jobs also expire via timeToLiveHours
                log.warning("could not delete speech job: %s", e)
        self.store.delete(ARTIFACTS, f"audio/upload-{draft_id}.{AUDIO_EXTENSION}")

    # --- AI summary -----------------------------------------------------------------------------------

    def _input(self, draft: dict[str, Any], title: str | None, presenter: str | None, date: str | None) -> EnrichmentInput:
        transcript = self._transcript(draft["id"])
        timed = is_timed(transcript.source)
        chunks = chunk_transcript(transcript, max_seconds=180.0 if timed else 1e9, overlap_seconds=15.0 if timed else 0.0)
        video = draft.get("video") or {}
        return EnrichmentInput(
            recording_id=video.get("itemId") or draft["id"],
            raw_title=title or PurePosixPath(video.get("fileName") or "Uploaded minicode").stem,
            organizer=presenter, recorded_at=f"{date}T00:00:00+00:00" if date else None,
            duration_seconds=round(transcript.duration) or None, language=transcript.language,
            transcript_source=transcript.source, chunks=[c.to_dict() for c in chunks],
        )

    def ai_summary(self, draft_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        draft = self._load(draft_id)
        if draft["transcript"].get("status") != "ready":
            raise UploadError("Add a transcript first: transcribe the video or upload a transcript file.",
                              fields={"transcript": "Add a transcript first."})
        body = body or {}
        item = self._input(draft, _text(body.get("title")), _text(body.get("presenter")), _text(body.get("date")))
        outcome = self.enricher.enrich(item)
        llm = outcome.enrichment.to_dict()
        draft["ai"] = {
            "summary": llm.get("summary"), "takeaways": llm.get("takeaways") or [], "title": llm.get("title"),
            "presenter": llm.get("presenter"), "topics": llm.get("topics") or [], "contentType": llm.get("content_type"),
            "level": llm.get("level"), "model": outcome.model, "needsReview": outcome.needs_review,
            "inputHash": item.input_hash(PROMPT_VERSION, self.enricher.llm.name), "llm": llm,
            "generatedAt": self.clock().isoformat(timespec="seconds"),
        }
        self._save(draft)
        return self.view(draft)

    # --- save / cancel --------------------------------------------------------------------------------

    def validate(self, draft: dict[str, Any], body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise UploadError("body must be a JSON object")
        fields: dict[str, str] = {}
        if not (draft.get("video") or {}).get("complete"):
            fields["video"] = "Upload the video."
        if draft["transcript"].get("status") != "ready":
            fields["transcript"] = "Add a transcript: transcribe the video or upload a transcript file."
        for key in REQUIRED:
            value = body.get(key)
            if value in (None, "", []) or (isinstance(value, str) and not value.strip()):
                fields[key] = "This field is required."
        values = {k: body[k] for k in SAVE_FIELDS if k in body and k not in fields and body[k] not in (None, "", [])}
        clean: dict[str, Any] = {}
        for key, value in values.items():  # same rules as the admin edit form (one field at a time for inline errors)
            try:
                clean.update(validate_patch({key: value}))
            except PatchError as e:
                fields[key] = str(e)
        if fields:
            raise UploadError("Check the highlighted fields.", fields=fields)
        return clean

    def save(self, draft_id: str, body: Any, user: str) -> dict[str, Any]:
        draft = self._load(draft_id)
        values = self.validate(draft, body)
        video = draft["video"]
        rec_id = video["itemId"]
        existing = self.repo.get(rec_id)
        if existing is not None and existing.get("status") != "deleted":
            raise UploadError("this video is already saved as a minicode", 409)
        transcript = self._transcript(draft_id)
        transcript.recording_id = rec_id
        recorded = datetime.fromisoformat(values["date"]).replace(tzinfo=UTC)
        rec = Recording(
            id=rec_id, title=values["title"], status=RecordingStatus.AVAILABLE, has_transcript=True, recorded_at=recorded,
            duration_seconds=round(transcript.duration) or None, web_url=video.get("webUrl"), drive_item_id=rec_id,
            source=ORIGIN, organizer=values["presenter"], etag=video.get("etag"), size_bytes=video.get("size"),
            mime_type=video.get("contentType"), folder_path=video.get("folder") or self.folder,
            file_name=video.get("fileName"), list_item_unique_id=video.get("listItemUniqueId"),
        )
        normalized = normalize_title(rec.title)
        meta = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(rec).items()}
        meta["normalizedTitle"] = {"display": normalized.display, **asdict(normalized)}
        put_json(self.store, ARTIFACTS, f"recordings/{rec_id}.json", meta)
        put_json(self.store, TRANSCRIPTS, f"parsed/{rec_id}.json", transcript.to_dict())
        timed = is_timed(transcript.source)
        chunks = chunk_transcript(transcript, max_seconds=180.0 if timed else 1e9, overlap_seconds=15.0 if timed else 0.0)
        put_json(self.store, ARTIFACTS, f"chunks/{rec_id}.json", {"recordingId": rec_id, "chunks": [c.to_dict() for c in chunks]})
        for name in self.store.list(TRANSCRIPTS, f"uploads/{draft_id}.raw."):
            ext = name.rsplit(".", 1)[-1]
            self.store.put_bytes(TRANSCRIPTS, f"raw/{rec_id}.upload.{ext}", self.store.get_bytes(TRANSCRIPTS, name))
        now = self.clock()
        StateStore(self.store).save(Manifest(
            id=rec_id, title=rec.title, stage=Stage.CHUNKED, etag=rec.etag, recorded_at=recorded.isoformat(),
            file_name=rec.file_name, web_url=rec.web_url, transcript_source=transcript.source,
            language=transcript.language, chunk_count=len(chunks), origin=ORIGIN,
        ), now, f"uploaded by {user}")

        item = load_input(self.store, rec_id)
        fields = source_fields(item)
        doc = new_document(rec_id, fields)
        doc["sourceHash"] = hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()[:16]
        doc.update(origin=ORIGIN, uploadedBy=user, uploadedAt=now.isoformat(timespec="seconds"), overrides=values)
        ai = draft.get("ai")
        doc["llm"] = ai["llm"] if ai else None
        doc["enrichment"] = {"model": ai["model"] if ai else "manual", "client": ORIGIN, "promptVersion": PROMPT_VERSION,
                             "inputHash": item.input_hash(PROMPT_VERSION, self.enricher.llm.name) if ai else None,
                             "enrichedAt": now.isoformat(timespec="seconds"), "needsReview": False}
        doc["updatedAt"] = utcnow()
        compute_effective(doc)
        self.repo.upsert(doc)
        self.repo.add_audit({"id": str(uuid.uuid4()), "recordingId": rec_id, "at": doc["updatedAt"], "user": user,
                             "changes": {k: {"from": None, "to": doc.get(k)} for k in values}})
        try:
            self.indexer.sync([rec_id], [])
        except Exception:  # noqa: BLE001 - catalogue is saved; "Reindex search" (or the next enrich run) recovers
            log.exception("upload %s saved but indexing failed", rec_id)
        self._delete_draft(draft_id)
        log.info("upload %s saved as minicode %s by %s", draft_id, rec_id, user)
        return {"id": rec_id}

    def cancel(self, draft_id: str) -> None:
        draft = self._load(draft_id)
        t = draft["transcript"]
        if t.get("status") == "transcribing":
            self._cleanup_job(t.get("jobUrl"), draft_id)
        self._drop_video(draft.get("video"))
        self._delete_draft(draft_id)
        log.info("upload %s cancelled", draft_id)

    def _delete_draft(self, draft_id: str) -> None:
        for name in list(self.store.list(TRANSCRIPTS, f"uploads/{draft_id}.")):
            self.store.delete(TRANSCRIPTS, name)
        self.store.delete(ARTIFACTS, f"audio/upload-{draft_id}.{AUDIO_EXTENSION}")
        self.store.delete(ARTIFACTS, self._path(draft_id))


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None
