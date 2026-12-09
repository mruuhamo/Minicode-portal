"""Local fake of the Azure AI Speech batch transcription REST API (2024-11-15) for development without Azure.

    python -m minicode.speechfake                      # canned transcripts (default; what CI/tests use)
    python -m minicode.speechfake --engine whisper     # real local transcription (pip install -r requirements-whisper.txt)

Point the unchanged `SpeechBatchClient` at it with `AI_SERVICES_ENDPOINT=http://127.0.0.1:7072`.
"""

from minicode.speechfake.server import CannedEngine, FakeSpeechService, SpeechFakeServer, TranscriptionError

__all__ = ["CannedEngine", "FakeSpeechService", "SpeechFakeServer", "TranscriptionError"]
