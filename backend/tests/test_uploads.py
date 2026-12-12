from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import httpx
import pytest

from minicode.api.routes import Api, ApiRequest
from minicode.ingestion.transcripts import TranscriptParseError
from minicode.uploads.parsers import UNTIMED_SOURCE, parse_transcript_file
from minicode.uploads.sinks import CHUNK_MULTIPLE, GraphVideoSink, LocalVideoSink

ADMIN = {"X-Dev-Roles": "Learning.Admin"}
NON_ADMIN = {"X-Dev-Roles": "none"}
VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:05.000\n<v Aino Virtanen>Today we look at Bicep modules.</v>\n\n" \
      b"00:01:10.000 --> 00:01:20.000\n<v Aino Virtanen>Private registries keep modules versioned.</v>\n"
GOOD = {"title": "Minicode: Bicep modules in practice", "presenter": "Aino Virtanen", "date": "2026-03-04",
        "topics": ["azure-platform"], "contentType": "demo", "level": 200,
        "summary": "Aino shows how Bicep modules are structured and published to a private registry. " * 2,
        "takeaways": ["Publish modules to a private registry", "Version modules"]}


def docx(paragraphs: list[str]) -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t xml:space='preserve'>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f"<w:document xmlns:w='{w}'><w:body>{body}</w:body></w:document>")
    return buf.getvalue()


# --- parsers ---------------------------------------------------------------------------------------------


def test_vtt_upload_keeps_timestamps_and_speakers() -> None:
    t = parse_transcript_file("talk.vtt", VTT, "r1")
    assert t.source == "uploaded-vtt" and [c.start for c in t.cues] == [1.0, 70.0] and t.cues[0].speaker == "Aino Virtanen"


def test_docx_current_teams_layout() -> None:
    data = docx(["Minicode: Bicep", "Aino Virtanen started transcription", "Aino Virtanen   0:03", "Hello and welcome.",
                 "Mikko Ruuhamo   1:02:03", "We meet at 10:30 tomorrow."])
    t = parse_transcript_file("Bicep.docx", data)
    assert t.source == "uploaded-docx"
    assert [(c.start, c.speaker, c.text) for c in t.cues] == [
        (3.0, "Aino Virtanen", "Hello and welcome."), (3723.0, "Mikko Ruuhamo", "We meet at 10:30 tomorrow.")]


def test_docx_legacy_layout() -> None:
    data = docx(["0:0:0.0 --> 0:0:5.120", "Aino Virtanen", "First cue.", "0:0:5.120 --> 0:0:9.0", "Aino Virtanen", "Second."])
    t = parse_transcript_file("old.docx", data)
    assert [(c.start, c.end, c.speaker) for c in t.cues] == [(0.0, 5.12, "Aino Virtanen"), (5.12, 9.0, "Aino Virtanen")]


def test_txt_timed_and_untimed() -> None:
    timed = parse_transcript_file("t.txt", b"Aino Virtanen  0:10\nHello there.\nAino Virtanen  0:20\nBye.\n")
    assert timed.source == "uploaded-txt" and [c.start for c in timed.cues] == [10.0, 20.0]
    untimed = parse_transcript_file("notes.txt", b"First paragraph about Bicep.\n\nSecond paragraph.")
    assert untimed.source == UNTIMED_SOURCE and len(untimed.cues) == 2 and untimed.cues[0].end == 0.0


@pytest.mark.parametrize(("name", "data"), [("a.pdf", b"x"), ("a.docx", b"not a zip"), ("a.txt", b"  \n ")])
def test_bad_transcripts_are_rejected(name: str, data: bytes) -> None:
    with pytest.raises(TranscriptParseError):
        parse_transcript_file(name, data)


# --- sinks -----------------------------------------------------------------------------------------------


def test_local_sink_appends_chunks_in_order(tmp_path) -> None:  # noqa: ANN001
    sink = LocalVideoSink(tmp_path)
    s = sink.start("ab" * 16, "demo.mp4", 10, "video/mp4")
    assert sink.write(s, 0, b"12345", 10) is None
    with pytest.raises(ValueError, match="sequence"):
        sink.write(s, 0, b"12345", 10)
    done = sink.write(s, 5, b"67890", 10)
    assert done and done.size == 10 and (tmp_path / f"{done.item_id}.mp4").read_bytes() == b"1234567890"
    sink.delete(done.item_id)
    assert not list(tmp_path.iterdir())


def test_graph_sink_uses_an_upload_session_without_bearer_token() -> None:
    from minicode.ingestion.graph import GraphClient
    from minicode.ingestion.http import StaticTokenProvider

    seen: list[tuple[str, str, str | None, str | None]] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append((r.method, r.url.path, r.headers.get("authorization"), r.headers.get("content-range")))
        if r.url.path.endswith(":/createUploadSession"):
            return httpx.Response(200, json={"uploadUrl": "https://upload.test/s1?tempauth=x"})
        if r.url.host == "upload.test":
            last = r.headers["content-range"].endswith("-19/20")
            return httpx.Response(201, json={"id": "ITEM1"}) if last else httpx.Response(202, json={})
        return httpx.Response(200, json={"id": "ITEM1", "name": "demo 1.mp4", "size": 20, "cTag": "c1",
                                         "webUrl": "https://sp/demo", "sharepointIds": {"listItemUniqueId": "u1"}})

    client = GraphClient(StaticTokenProvider("tkn"), transport=httpx.MockTransport(handler), sleep=lambda _: None)
    sink = GraphVideoSink(client, lambda: "D1")
    s = sink.start("x", "demo.mp4", 20, "video/mp4")
    assert seen[0][1] == "/v1.0/drives/D1/root:/Minicode uploads/demo.mp4:/createUploadSession"
    assert sink.write(s, 0, b"a" * 10, 20) is None
    done = sink.write(s, 10, b"b" * 10, 20)
    assert done and done.item_id == "ITEM1" and done.file_name == "demo 1.mp4" and done.list_item_unique_id == "u1"
    puts = [x for x in seen if x[0] == "PUT"]
    assert [p[3] for p in puts] == ["bytes 0-9/20", "bytes 10-19/20"] and all(p[2] is None for p in puts)


# --- API flow --------------------------------------------------------------------------------------------


class FakeAudio:
    def extract(self, source_url: str) -> bytes:
        return b"audio"


@pytest.fixture
def api(indexed, tmp_path, monkeypatch) -> Api:  # noqa: ANN001
    monkeypatch.delenv("AI_SERVICES_ENDPOINT", raising=False)
    indexed.settings.media_dir = tmp_path / "media"
    indexed.uploads._audio_factory = FakeAudio
    return Api(indexed)


def call(api: Api, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None,
         raw: bytes | None = None, **params: str) -> tuple[int, Any]:
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    resp = api.handle(ApiRequest(method, path, {k: [v] for k, v in params.items()}, headers or ADMIN, data))
    return resp.status, resp.body


def upload_video(api: Api, did: str, data: bytes) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for start in range(0, len(data), CHUNK_MULTIPLE):
        chunk = data[start:start + CHUNK_MULTIPLE]
        rng = f"bytes {start}-{start + len(chunk) - 1}/{len(data)}"
        status, body = call(api, "PUT", f"/api/manage/uploads/{did}/video", raw=chunk,
                            headers={**ADMIN, "Content-Range": rng}, fileName="Bicep demo.mp4")
        assert status == 200, body
    return body


def test_upload_endpoints_require_admin(api) -> None:  # noqa: ANN001
    assert call(api, "POST", "/api/manage/uploads", headers=NON_ADMIN)[0] == 403
    status, draft = call(api, "POST", "/api/manage/uploads")
    assert status == 201
    for method, suffix in (("GET", ""), ("DELETE", ""), ("POST", "/transcribe"), ("POST", "/save")):
        assert call(api, method, f"/api/manage/uploads/{draft['id']}{suffix}", headers=NON_ADMIN)[0] == 403


def test_full_upload_flow_transcribe_ai_summary_save(api, tmp_path) -> None:  # noqa: ANN001
    did = call(api, "POST", "/api/manage/uploads")[1]["id"]
    video = upload_video(api, did, b"\0" * (CHUNK_MULTIPLE * 2 + 100))["video"]
    assert video["complete"] and video["itemId"].startswith("01UPLOAD")
    assert (tmp_path / "media" / f"{video['itemId']}.mp4").stat().st_size == CHUNK_MULTIPLE * 2 + 100

    status, body = call(api, "POST", f"/api/manage/uploads/{did}/ai-summary", {})
    assert status == 400 and "transcript" in body["fields"]

    status, body = call(api, "POST", f"/api/manage/uploads/{did}/transcribe")
    assert status == 202 and body["transcript"]["status"] == "ready" and body["transcript"]["timed"], body
    assert body["transcript"]["preview"]

    status, body = call(api, "POST", f"/api/manage/uploads/{did}/ai-summary", {"title": GOOD["title"]})
    assert status == 200 and body["ai"]["summary"] and 3 <= len(body["ai"]["takeaways"]) <= 5

    status, body = call(api, "POST", f"/api/manage/uploads/{did}/save", {**GOOD, "title": "", "topics": ["nope"]})
    assert status == 400 and set(body["fields"]) == {"title", "topics"}

    status, saved = call(api, "POST", f"/api/manage/uploads/{did}/save", GOOD)
    assert status == 201 and saved["id"] == video["itemId"] and saved["origin"] == "upload"
    assert saved["title"] == GOOD["title"] and saved["takeaways"] == GOOD["takeaways"]
    assert call(api, "GET", f"/api/manage/uploads/{did}")[0] == 404  # draft is gone

    status, page = call(api, "GET", "/api/search", headers=NON_ADMIN | {"X-Dev-Roles": "Learning.Read"}, q="Bicep modules")
    assert any(i["id"] == saved["id"] for i in page["items"])
    _, rows = call(api, "GET", "/api/manage/minicodes", origin="upload")
    assert [r["id"] for r in rows["items"]] == [saved["id"]] and rows["counts"]["uploaded"] == 1
    assert not rows["items"][0]["needsReview"]


def test_txt_transcript_upload_is_untimed(api) -> None:  # noqa: ANN001
    did = call(api, "POST", "/api/manage/uploads")[1]["id"]
    upload_video(api, did, b"\1" * 1000)
    status, body = call(api, "POST", f"/api/manage/uploads/{did}/transcript", raw=b"Bicep notes.\n\nMore notes.",
                        fileName="notes.txt")
    assert status == 200 and body["transcript"]["timed"] is False and body["transcript"]["preview"][0]["startLabel"] is None
    status, saved = call(api, "POST", f"/api/manage/uploads/{did}/save", GOOD)
    assert status == 201 and saved["hasTimestamps"] is False


def test_vtt_upload_and_bad_requests(api) -> None:  # noqa: ANN001
    did = call(api, "POST", "/api/manage/uploads")[1]["id"]
    status, body = call(api, "PUT", f"/api/manage/uploads/{did}/video", raw=b"x" * 10,
                        headers={**ADMIN, "Content-Range": "bytes 0-9/10"}, fileName="evil.exe")
    assert status == 415
    status, _ = call(api, "PUT", f"/api/manage/uploads/{did}/video", raw=b"x" * 10,
                     headers={**ADMIN, "Content-Range": "bytes 0-9/99999999999"}, fileName="big.mp4")
    assert status == 413
    status, body = call(api, "POST", f"/api/manage/uploads/{did}/transcript", raw=VTT, fileName="talk.vtt")
    assert status == 200 and body["transcript"]["source"] == "uploaded-vtt" and body["transcript"]["cueCount"] == 2
    status, body = call(api, "POST", f"/api/manage/uploads/{did}/save", GOOD)
    assert status == 400 and set(body["fields"]) == {"video"}
    assert call(api, "GET", "/api/manage/uploads/not-a-draft")[0] == 404


def test_cancel_removes_video_and_draft(api, tmp_path) -> None:  # noqa: ANN001
    did = call(api, "POST", "/api/manage/uploads")[1]["id"]
    item = upload_video(api, did, b"\2" * 500)["video"]["itemId"]
    call(api, "POST", f"/api/manage/uploads/{did}/transcript", raw=VTT, fileName="talk.vtt")
    assert call(api, "DELETE", f"/api/manage/uploads/{did}")[0] == 200
    assert not (tmp_path / "media" / f"{item}.mp4").exists()
    assert call(api, "GET", f"/api/manage/uploads/{did}")[0] == 404
    assert not list(api.c.store.list("transcripts", f"uploads/{did}"))


def test_delta_sync_and_enrichment_leave_saved_uploads_alone(api) -> None:  # noqa: ANN001
    from minicode.ingestion.config import Settings, build_pipeline
    from minicode.inventory.models import Recording, RecordingStatus

    did = call(api, "POST", "/api/manage/uploads")[1]["id"]
    item = upload_video(api, did, b"\3" * 500)["video"]["itemId"]
    call(api, "POST", f"/api/manage/uploads/{did}/transcript", raw=VTT, fileName="talk.vtt")
    assert call(api, "POST", f"/api/manage/uploads/{did}/save", GOOD)[0] == 201

    pipeline = build_pipeline(Settings.from_env(), store=api.c.store)
    rec = Recording(id=item, title="Bicep demo.mp4", status=RecordingStatus.AVAILABLE, has_transcript=False, etag="new")
    assert pipeline.process(rec) == "upload_managed"

    assert api.c.enrichment_pipeline.enrich_one(item) == "unchanged"
    doc = api.c.repository.get(item)
    assert doc["title"] == GOOD["title"] and doc["origin"] == "upload"
