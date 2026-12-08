"""Transcripts via youtube-transcript-api (reads the captions the web player uses; not the official API).
Works best from a home IP; YouTube blocks most cloud/datacenter IPs."""
from youtube_transcript_api import (CouldNotRetrieveTranscript, NoTranscriptFound, TranscriptsDisabled,
                                    YouTubeTranscriptApi)


class TranscriptError(RuntimeError):
    pass


def fetch(video_id: str, languages: list[str]) -> tuple[str, bool, list[list]]:
    """Returns (language_code, is_generated, [[start_s, text], ...])."""
    api = YouTubeTranscriptApi()
    try:
        tl = api.list(video_id)
        try:
            t = tl.find_transcript(languages)
        except NoTranscriptFound:
            t = next(iter(tl), None)  # any language beats nothing; the LLM can read it
            if t is None:
                raise TranscriptError("no transcripts available")
        fetched = t.fetch()
    except TranscriptsDisabled:
        raise TranscriptError("transcripts are disabled for this video")
    except CouldNotRetrieveTranscript as e:
        name = type(e).__name__
        if name in ("IpBlocked", "RequestBlocked"):
            raise TranscriptError(f"{name}: YouTube is rate-limiting caption requests from this IP; "
                                  "retry later (usually lifts within hours)")
        first = next((ln.strip() for ln in str(e).splitlines() if ln.strip()), "")
        raise TranscriptError(f"{name}: {first}")
    snippets = [[round(s.start, 1), s.text.replace("\n", " ")] for s in fetched.snippets]
    return t.language_code, bool(t.is_generated), snippets


def as_text(snippets: list[list], every_s: int = 30) -> str:
    """Compact transcript with a [mm:ss] marker roughly every `every_s` seconds."""
    lines, cur, mark = [], [], None
    for start, text in snippets:
        if mark is None or start - mark >= every_s:
            if cur:
                lines.append(f"[{fmt_ts(mark)}] " + " ".join(cur))
            cur, mark = [], start
        cur.append(text)
    if cur:
        lines.append(f"[{fmt_ts(mark)}] " + " ".join(cur))
    return "\n".join(lines)


def fmt_ts(s: float | int | None) -> str:
    s = int(s or 0)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
