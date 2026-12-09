"""Optional real transcription for the Speech fake: open-source Whisper (faster-whisper, CPU) -> Azure result JSON.

Install with `pip install -r requirements-whisper.txt` (dev only: CI and the Functions package don't include it).

* Language: Azure's `languageIdentification` (mode Single) is emulated by running Whisper's language detection
  and picking the most likely of the `candidateLocales` (Whisper's own top guess is ignored if it isn't a
  candidate). Without candidates the job `locale` is used as is.
* Speakers: Whisper does no diarization, so phrases carry no `speaker` (the transcript shows no speaker names),
  even when the request enables diarization.
* Timestamps: Whisper segment start/end seconds -> `offsetInTicks` / `durationInTicks` (100 ns ticks).
"""

from __future__ import annotations

import logging
import math
import os
import re
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

import httpx

from minicode.speechfake.server import TICKS, JobRequest, TranscriptionError, iso_duration

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
_PUNCT = re.compile(r"[^\w\s'-]", re.UNICODE)


@dataclass(frozen=True)
class WhisperSettings:
    model: str = "small"  # tiny|base|small|medium|large-v3|turbo; small = workable on a laptop CPU
    device: str = "cpu"
    compute_type: str = "int8"
    beam_size: int = 5
    cpu_threads: int = 0  # 0 = ctranslate2 default
    model_dir: str | None = None  # where models are downloaded/cached (default: Hugging Face cache)
    vad: bool = True  # skip silence (fewer hallucinated phrases)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> WhisperSettings:
        env = dict(os.environ) if env is None else env
        d = cls()
        return cls(
            model=env.get("WHISPER_MODEL", d.model),
            device=env.get("WHISPER_DEVICE", d.device),
            compute_type=env.get("WHISPER_COMPUTE_TYPE", d.compute_type),
            beam_size=int(env.get("WHISPER_BEAM_SIZE", d.beam_size)),
            cpu_threads=int(env.get("WHISPER_CPU_THREADS", d.cpu_threads)),
            model_dir=env.get("WHISPER_MODEL_DIR") or None,
            vad=env.get("WHISPER_VAD", "true").lower() not in ("0", "false", "no"),
        )


@contextmanager
def local_content(url: str) -> Iterator[Path]:
    """The audio behind a contentUrl as a local file: file:// URLs (LocalBlobStore) directly, http(s) downloaded."""
    parts = urlsplit(url)
    if parts.scheme == "file":
        path = Path(url2pathname(parts.path))  # url2pathname also percent-decodes
        if parts.netloc and parts.netloc != "localhost":
            path = Path(f"//{parts.netloc}{path}")
        if not path.is_file():
            raise TranscriptionError("InvalidUri", "The content URL does not point to a readable file.")
        yield path
        return
    if parts.scheme not in ("http", "https"):
        raise TranscriptionError("InvalidUri", f"unsupported content URL scheme {parts.scheme!r}")
    with tempfile.TemporaryDirectory(prefix="speechfake-") as tmp:
        target = Path(tmp) / "audio"
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=300) as r:
                r.raise_for_status()
                with target.open("wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
        except httpx.HTTPError as e:
            raise TranscriptionError("FailedToDownloadContent", f"could not download the content: {type(e).__name__}") from e
        yield target


def _lexical(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", text.lower()).split())


def pick_language(probs: list[tuple[str, float]], candidates: list[str], fallback: str) -> tuple[str, str]:
    """(whisper language code, Azure locale) of the most probable candidate locale."""
    if not candidates:
        return fallback.split("-")[0].lower(), fallback
    by_lang = dict(probs)
    best = max(candidates, key=lambda loc: by_lang.get(loc.split("-")[0].lower(), 0.0))
    return best.split("-")[0].lower(), best


def segments_to_result(segments: list[Any], source: str, locale: str) -> dict[str, Any]:
    """Whisper segments (start/end seconds, text, avg_logprob) -> batch transcription result JSON."""
    phrases: list[dict[str, Any]] = []
    end_of_audio = 0.0
    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        start, end = float(seg.start), max(float(seg.end), float(seg.start))
        end_of_audio = max(end_of_audio, end)
        dur = end - start
        lexical = _lexical(text)
        confidence = round(min(1.0, max(0.0, math.exp(getattr(seg, "avg_logprob", 0.0)))), 4)
        phrases.append({
            "recognitionStatus": "Success",
            "channel": 0,
            "offset": iso_duration(start),
            "duration": iso_duration(dur),
            "offsetInTicks": float(round(start * TICKS)),
            "durationInTicks": float(round(dur * TICKS)),
            "durationMilliseconds": round(dur * 1000),
            "offsetMilliseconds": round(start * 1000),
            "locale": locale,
            "nBest": [{"confidence": confidence, "lexical": lexical, "itn": lexical, "maskedITN": lexical, "display": text}],
        })
    combined = " ".join(p["nBest"][0]["display"] for p in phrases)
    lexical_all = " ".join(p["nBest"][0]["lexical"] for p in phrases)
    return {
        "source": source,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "durationInTicks": round(end_of_audio * TICKS),
        "durationMilliseconds": round(end_of_audio * 1000),
        "duration": iso_duration(end_of_audio),
        "combinedRecognizedPhrases": [
            {"channel": 0, "lexical": lexical_all, "itn": lexical_all, "maskedITN": lexical_all, "display": combined}
        ],
        "recognizedPhrases": phrases,
    }


def language_probs(model: Any, audio: Any, windows: tuple[float, ...] = (0.15, 0.5, 0.85)) -> list[tuple[str, float]]:
    """Language probabilities averaged over 30 s windows spread over the recording (the start is often small talk)."""
    n = SAMPLE_RATE * 30
    starts = [0] if len(audio) <= n else [int((len(audio) - n) * f) for f in windows]
    totals: dict[str, float] = {}
    for start in starts:
        _, _, probs = model.detect_language(audio[start : start + n])
        for lang, p in probs:
            totals[lang] = totals.get(lang, 0.0) + p / len(starts)
    return sorted(totals.items(), key=lambda kv: -kv[1])


class WhisperEngine:
    name = "whisper"
    background = True

    def __init__(self, settings: WhisperSettings | None = None) -> None:
        self.settings = settings or WhisperSettings.from_env()
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel  # type: ignore[import-not-found]
                except ImportError as e:  # pragma: no cover - depends on the optional install
                    raise RuntimeError("faster-whisper is not installed: pip install -r requirements-whisper.txt") from e
                s = self.settings
                t = time.perf_counter()
                self._model = WhisperModel(s.model, device=s.device, compute_type=s.compute_type,
                                           cpu_threads=s.cpu_threads, download_root=s.model_dir)
                log.info("loaded whisper model %s (%s/%s) in %.1f s", s.model, s.device, s.compute_type, time.perf_counter() - t)
            return self._model

    def transcribe(self, request: JobRequest) -> dict[str, Any]:
        from faster_whisper import decode_audio  # type: ignore[import-not-found]

        model = self._load()
        with local_content(request.content_urls[0]) as path:
            try:
                audio = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
            except Exception as e:
                raise TranscriptionError("InvalidData", f"Failed to decode audio: {type(e).__name__}") from e
        if len(audio) == 0:
            raise TranscriptionError("InvalidData", "The audio contains no samples.")
        candidates = request.candidate_locales
        probs = language_probs(model, audio) if candidates else []
        language, locale = pick_language(probs, candidates, request.locale)
        log.info("%s: language %s (candidates %s)", request.display_name, locale, candidates or "-")
        segments, _info = model.transcribe(
            audio, language=language, beam_size=self.settings.beam_size, vad_filter=self.settings.vad,
            condition_on_previous_text=False,  # avoids Whisper's repetition loops on long recordings
        )
        return segments_to_result(list(segments), request.content_urls[0], locale)
