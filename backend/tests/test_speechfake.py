"""Speech fake (HTTP, 2024-11-15 shapes) driven by the unchanged SpeechBatchClient; whisper helpers without the model."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from minicode.ingestion.audio import LocalAudioExtractor
from minicode.ingestion.config import Settings, build_pipeline, speech_tokens
from minicode.ingestion.fakes import MockCloud
from minicode.ingestion.http import HttpError, StaticTokenProvider
from minicode.ingestion.pipeline import PipelineConfig
from minicode.ingestion.speech import SpeechBatchClient
from minicode.ingestion.transcripts import parse_speech_result
from minicode.speechfake import CannedEngine, FakeSpeechService, SpeechFakeServer, TranscriptionError
from minicode.speechfake.server import iso_duration
from minicode.speechfake.whisper import local_content, pick_language, segments_to_result


def client(url: str) -> SpeechBatchClient:
    return SpeechBatchClient(url, speech_tokens(url), sleep=lambda _: None)


@pytest.fixture
def server():
    with SpeechFakeServer(FakeSpeechService(CannedEngine(fail_match="broken"), min_polls=2)) as srv:
        yield srv


def test_full_loop_against_fake(server):
    c = client(server.url)
    job = c.submit("file:///C:/blob/artifacts/audio/x.m4a", "minicode-x")
    assert job.status == "NotStarted" and "api-version=2024-11-15" in job.url
    assert c.get(job.url).status == "Running"  # finished, but min_polls=2 makes the client poll again
    assert c.get(job.url).status == "Succeeded"

    result = c.fetch_result(job.url)
    phrase = result["recognizedPhrases"][0]
    assert {"offsetInTicks", "durationInTicks", "speaker", "locale", "nBest"} <= phrase.keys()
    assert result["combinedRecognizedPhrases"][0]["display"]
    assert result["source"] == "file:///C:/blob/artifacts/audio/x.m4a"
    assert parse_speech_result(result, "x").cues

    c.delete(job.url)
    with pytest.raises(HttpError) as e:
        c.get(job.url)
    assert e.value.status_code == 404


def test_failed_job_reports_error(server):
    c = client(server.url)
    job = c.submit("file:///a.m4a", "minicode-broken-audio")
    c.get(job.url)
    failed = c.get(job.url)
    assert failed.done and failed.status == "Failed"
    assert failed.error and failed.error.startswith("InvalidData:")
    assert httpx.get(f"{server.url}/speechtotext/transcriptions/{job.url.split('/')[-1].split('?')[0]}/files",
                     params={"api-version": "2024-11-15"}).json() == {"values": []}


class SlowEngine:
    name, background = "slow", True

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()

    def transcribe(self, request):
        self.started.set()
        assert self.release.wait(5)
        return CannedEngine().transcribe(request)


def test_slow_job_needs_several_polls():
    engine = SlowEngine()
    with SpeechFakeServer(FakeSpeechService(engine, min_polls=0)) as srv:
        c = client(srv.url)
        job = c.submit("file:///a.m4a", "minicode-slow")
        assert engine.started.wait(5)
        statuses = [c.get(job.url).status for _ in range(3)]
        assert statuses == ["Running"] * 3
        engine.release.set()
        assert srv.service.wait(5)
        assert c.get(job.url).status == "Succeeded"
        assert c.fetch_result(job.url)["recognizedPhrases"]


def test_rejects_invalid_requests(server):
    with pytest.raises(HttpError) as e:  # timeToLiveHours is required since v3.2
        client(server.url).rest.request("POST", "/speechtotext/transcriptions:submit", params={"api-version": "2024-11-15"},
                                        json={"contentUrls": ["file:///a"], "locale": "fi-FI", "displayName": "x", "properties": {}})
    assert e.value.status_code == 400
    r = httpx.post(f"{server.url}/speechtotext/transcriptions:submit", json={})
    assert r.status_code == 400 and r.json()["code"] == "InvalidApiVersion"


def test_speech_tokens_static_only_for_localhost():
    assert isinstance(speech_tokens("http://127.0.0.1:7072"), StaticTokenProvider)
    assert isinstance(speech_tokens("http://localhost:7072"), StaticTokenProvider)
    assert speech_tokens("https://ais-minicode.cognitiveservices.azure.com") is None


def test_mock_pipeline_uses_fake_over_http(tmp_path, server):
    s = Settings(local_root=tmp_path / "blob", ai_endpoint=server.url)
    pipeline = build_pipeline(s, config=PipelineConfig(wait_for_speech=True, poll_interval=0))
    summary = pipeline.run_backfill()
    assert summary.outcomes["ingested_speech"] == 3 and not summary.errors
    assert not server.service.jobs  # the pipeline deleted every job after downloading its result


def test_local_recording_manifest(tmp_path):
    video = tmp_path / "Talk & demo-20251119_110202-Meeting Recording.mp4"
    video.write_bytes(b"not really a video")
    manifest = tmp_path / "recordings.json"
    manifest.write_text(json.dumps({"recordings": [{"file": video.name, "organizer": "Tester", "duration_min": 2}]}))
    cloud = MockCloud(now=datetime(2026, 1, 1, tzinfo=UTC), local_manifest=manifest)
    item_id = cloud.find("Talk & demo")
    item = cloud.items[item_id]
    assert item["createdDateTime"] == "2025-11-19T11:02:02Z" and item["video"]["duration"] == 120_000
    r = httpx.Client(transport=cloud.transport).get(
        f"https://graph.microsoft.com/v1.0/drives/{cloud.drive_id}/items/{item_id}", headers={"Authorization": "Bearer t"})
    url = r.json()["@microsoft.graph.downloadUrl"]
    assert url == video.resolve().as_uri()
    extractor = LocalAudioExtractor(cloud.transport)
    extractor.ffmpeg.ffmpeg = None  # no ffmpeg: the file is passed through as-is
    assert extractor.extract(url) == b"not really a video"


def test_missing_local_recording_fails_fast(tmp_path):
    manifest = tmp_path / "recordings.json"
    manifest.write_text(json.dumps({"recordings": [{"file": "nope.mp4"}]}))
    with pytest.raises(FileNotFoundError):
        MockCloud(local_manifest=manifest)


# --- whisper helpers (faster-whisper itself is an optional dev dependency) ---------------------------------


def test_pick_language_honours_candidates():
    probs = [("sv", 0.5), ("fi", 0.3), ("en", 0.2)]
    assert pick_language(probs, ["fi-FI", "en-US"], "fi-FI") == ("fi", "fi-FI")
    assert pick_language([("en", 0.9), ("fi", 0.1)], ["fi-FI", "en-US"], "fi-FI") == ("en", "en-US")
    assert pick_language([], [], "en-US") == ("en", "en-US")


def test_segments_map_to_azure_ticks_without_speaker():
    segs = [SimpleNamespace(start=1.5, end=4.25, text=" Hei kaikki, tervetuloa! ", avg_logprob=-0.2),
            SimpleNamespace(start=65.0, end=66.0, text="  ", avg_logprob=-1.0)]
    result = segments_to_result(segs, "file:///a.m4a", "fi-FI")
    [p] = result["recognizedPhrases"]
    assert p["offsetInTicks"] == 15_000_000 and p["durationInTicks"] == 27_500_000
    assert p["offset"] == "PT1.5S" and p["locale"] == "fi-FI" and "speaker" not in p
    assert p["nBest"][0]["lexical"] == "hei kaikki tervetuloa"
    transcript = parse_speech_result(result, "r1")
    assert transcript.language == "fi-FI" and transcript.cues[0].speaker is None
    assert transcript.cues[0].start == 1.5 and transcript.cues[0].end == 4.25


def test_iso_duration():
    assert iso_duration(0) == "PT0S"
    assert iso_duration(65.27) == "PT1M5.27S"
    assert iso_duration(3720) == "PT1H2M"


def test_local_content_file_url(tmp_path):
    f = tmp_path / "a b.m4a"
    f.write_bytes(b"x")
    with local_content(f.resolve().as_uri()) as path:
        assert Path(path).read_bytes() == b"x"
    with pytest.raises(TranscriptionError), local_content((tmp_path / "missing.m4a").resolve().as_uri()):
        pass
