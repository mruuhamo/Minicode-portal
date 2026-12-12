"""Transcript files an admin can attach to an uploaded minicode: WebVTT, Teams .docx download, plain text.

Teams "Download transcript" .docx files come in two layouts:
  * current:  a "<Speaker>   0:03" (or "1:02:03") paragraph followed by the spoken text
  * legacy:   "0:0:0.0 --> 0:0:5.120" / speaker / text lines (a WebVTT-like block per cue)
Plain .txt has no timestamps; the same line parser is tried first (a .txt export of the .docx works),
otherwise every paragraph becomes an untimed cue. Untimed transcripts are searchable but have no
jump-to-timestamp links (`UNTIMED_SOURCE`).
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath
from xml.etree import ElementTree

from minicode.ingestion.transcripts import Cue, Transcript, TranscriptParseError, parse_vtt

TRANSCRIPT_TYPES = {".vtt": "vtt", ".docx": "docx", ".txt": "txt"}
UNTIMED_SOURCE = "uploaded-text"
MAX_TRANSCRIPT_BYTES = 20 * 1024 * 1024
MAX_DOCX_XML_BYTES = 50 * 1024 * 1024  # zip-bomb guard for word/document.xml

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_CLOCK = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?"
_LEGACY_CLOCK = r"(?:\d{1,2}:)?\d{1,2}:\d{1,2}(?:[.,]\d{1,3})?"  # legacy timings drop zero padding: 0:0:5.120
_SPEAKER_TS = re.compile(rf"^(?P<speaker>\S.*?)(?P<sep>\t|\s{{2,}}|\s)(?P<ts>{_CLOCK})$")
_TS_ONLY = re.compile(rf"^(?P<ts>{_CLOCK})$")
_LEGACY = re.compile(rf"^(?P<start>{_LEGACY_CLOCK})\s*-->\s*(?P<end>{_LEGACY_CLOCK})$")
_NOISE = re.compile(r"^.+\s+(started|stopped) transcription$", re.I)


def transcript_kind(file_name: str) -> str:
    kind = TRANSCRIPT_TYPES.get(PurePosixPath(file_name or "").suffix.lower())
    if not kind:
        raise TranscriptParseError(f"unsupported transcript type; allowed: {', '.join(TRANSCRIPT_TYPES)}")
    return kind


def _clock_seconds(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    seconds = float(parts[-1])
    for i, p in enumerate(reversed(parts[:-1]), start=1):
        seconds += int(p) * 60**i
    return seconds


def _speaker_header(line: str) -> tuple[str, float] | None:
    """'Mikko Ruuhamo   0:03' -> (speaker, seconds). A sentence ending in a time ('We meet at 10:30') is not a header:
    the speaker part must be short and either separated by a tab/several spaces or look like a name."""
    m = _SPEAKER_TS.match(line)
    if not m:
        return None
    speaker = m["speaker"].strip()
    words = speaker.split()
    if not 1 <= len(words) <= 6 or speaker.endswith((".", "?", "!", ",", ":")):
        return None
    if m["sep"] == " " and not all(w[:1].isupper() for w in words):
        return None
    return speaker, _clock_seconds(m["ts"])


def docx_lines(data: bytes) -> list[str]:
    """Paragraph texts of a .docx (line breaks inside a paragraph become separate lines)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise TranscriptParseError("document is too large")
            xml = z.read(info)
    except (zipfile.BadZipFile, KeyError) as e:
        raise TranscriptParseError("not a Word .docx file") from e
    try:
        root = ElementTree.fromstring(xml)  # noqa: S314 - stdlib expat does not resolve external entities
    except ElementTree.ParseError as e:
        raise TranscriptParseError("the .docx document is not valid XML") from e
    lines: list[str] = []
    for p in root.iter(f"{_W}p"):
        buf = ""
        for el in p.iter():
            if el.tag == f"{_W}t":
                buf += el.text or ""
            elif el.tag in (f"{_W}br", f"{_W}cr"):
                buf += "\n"
            elif el.tag == f"{_W}tab":
                buf += "\t"
        lines.extend(buf.split("\n"))
    return lines


Entry = tuple[float, float | None, str | None, list[str]]


def parse_lines(lines: list[str], recording_id: str, source: str) -> Transcript:
    """Teams transcript text (current or legacy layout); falls back to untimed paragraphs."""
    entries: list[Entry] = []
    for raw in lines:
        line = raw.strip()
        if not line or _NOISE.match(line):
            continue
        if m := _LEGACY.match(line):
            entries.append((_clock_seconds(m["start"]), _clock_seconds(m["end"]), None, []))
            continue
        if header := _speaker_header(line):
            entries.append((header[1], None, header[0], []))
            continue
        if m := _TS_ONLY.match(line):
            entries.append((_clock_seconds(m["ts"]), None, None, []))
            continue
        if not entries:
            continue  # title/date header before the first timestamp
        start, end, speaker, texts = entries[-1]
        if end is not None and speaker is None and not texts and len(line.split()) <= 6:
            entries[-1] = (start, end, line, texts)  # legacy: the line after the timing is the speaker
            continue
        texts.append(re.sub(r"\s+", " ", line))
    timed = [e for e in entries if e[3]]
    if not timed:
        paragraphs = [re.sub(r"\s+", " ", raw).strip() for raw in lines if raw.strip()]
        if not paragraphs:
            raise TranscriptParseError("transcript is empty")
        return Transcript(recording_id, UNTIMED_SOURCE, [Cue(0.0, 0.0, text) for text in paragraphs])
    cues: list[Cue] = []
    for i, (start, end, speaker, texts) in enumerate(timed):
        text = " ".join(texts)
        nxt = timed[i + 1][0] if i + 1 < len(timed) else None
        if end is None:
            end = nxt if nxt is not None and nxt > start else start + max(2.0, len(text.split()) * 0.4)
        cues.append(Cue(start, max(end, start), text, speaker))
    cues.sort(key=lambda c: (c.start, c.end))
    return Transcript(recording_id, source, cues)


def parse_transcript_file(file_name: str, data: bytes, recording_id: str = "") -> Transcript:
    if len(data) > MAX_TRANSCRIPT_BYTES:
        raise TranscriptParseError(f"transcript is larger than {MAX_TRANSCRIPT_BYTES // (1024 * 1024)} MB")
    kind = transcript_kind(file_name)
    if kind == "docx":
        transcript = parse_lines(docx_lines(data), recording_id, "uploaded-docx")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
        if kind == "vtt":
            transcript = parse_vtt(text, recording_id)
            transcript.source = "uploaded-vtt"
        else:
            transcript = parse_lines(text.splitlines(), recording_id, "uploaded-txt")
    if not transcript.cues:
        raise TranscriptParseError("no transcript text found in the file")
    return transcript


def is_timed(source: str | None) -> bool:
    return source != UNTIMED_SOURCE
