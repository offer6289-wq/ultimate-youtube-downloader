"""Strict YouTube URL validation, normalization, and video ID extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from .errors import InvalidURLError

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
    "youtu.be",
    "www.youtu.be",
}


@dataclass(frozen=True)
class ValidatedURL:
    original_url: str
    normalized_url: str
    video_id: str
    is_shorts: bool = False
    is_music: bool = False


def extract_video_id(url: str) -> str | None:
    """Return the 11-character YouTube video ID if present in the URL."""
    raw = (url or "").strip()
    if not raw:
        return None
    if not raw.startswith(("http://", "https://")):
        # Allow bare scheme-less YouTube URLs such as youtu.be/xxx
        if any(raw.lower().startswith(h) for h in ("youtube.com/", "www.youtube.com/", "m.youtube.com/", "youtu.be/", "music.youtube.com/")):
            raw = "https://" + raw
        else:
            return None

    try:
        parsed = urlparse(raw)
    except ValueError:
        return None

    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return None

    path_parts = [p for p in parsed.path.split("/") if p]
    qs = parse_qs(parsed.query)

    # youtu.be/<id>
    if host in ("youtu.be", "www.youtu.be"):
        if path_parts and _VIDEO_ID_RE.match(path_parts[0]):
            return path_parts[0]
        return None

    # /watch?v=<id>
    if "v" in qs and qs["v"]:
        vid = qs["v"][0]
        if _VIDEO_ID_RE.match(vid):
            return vid

    # /shorts/<id>, /embed/<id>, /live/<id>, /v/<id>
    if len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live", "v", "e"):
        vid = path_parts[1]
        if _VIDEO_ID_RE.match(vid):
            return vid

    return None


def validate_youtube_url(url: str) -> ValidatedURL:
    """Validate and normalize a YouTube video URL, raising InvalidURLError if invalid."""
    raw = (url or "").strip()
    if not raw:
        raise InvalidURLError("Please enter or paste a YouTube video URL.")

    if not raw.startswith(("http://", "https://")):
        if any(
            raw.lower().startswith(prefix)
            for prefix in (
                "youtube.com/",
                "www.youtube.com/",
                "m.youtube.com/",
                "youtu.be/",
                "music.youtube.com/",
            )
        ):
            raw = "https://" + raw
        else:
            raise InvalidURLError(
                "Invalid URL format. Please enter a complete YouTube link (e.g., https://www.youtube.com/watch?v=...)."
            )

    try:
        parsed = urlparse(raw)
    except ValueError as exc:
        raise InvalidURLError("The provided URL could not be parsed.", str(exc)) from exc

    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        raise InvalidURLError(
            f"Unsupported website '{host or raw}'. Only YouTube video URLs are supported."
        )

    path_low = parsed.path.lower()
    if path_low.startswith("/playlist") and "v=" not in parsed.query:
        raise InvalidURLError(
            "Playlist-only URLs are not supported in single-video mode. Paste a specific video URL instead."
        )

    vid = extract_video_id(raw)
    if not vid:
        raise InvalidURLError(
            "Could not find a valid 11-character YouTube video ID in this URL. Check the link and try again."
        )

    is_shorts = path_low.startswith("/shorts/")
    is_music = host == "music.youtube.com"
    normalized = f"https://www.youtube.com/watch?v={vid}"
    return ValidatedURL(
        original_url=url.strip(),
        normalized_url=normalized,
        video_id=vid,
        is_shorts=is_shorts,
        is_music=is_music,
    )
