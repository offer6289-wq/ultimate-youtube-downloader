"""yt-dlp metadata, format, dynamic multi-language audio extractor & codec matcher."""

from __future__ import annotations

import os
import shutil
from typing import Any, Optional

from .constants import (
    LANGUAGE_NAME_MAP,
    MP4_AUDIO_CODECS,
    MP4_VIDEO_CODECS,
    RESOLUTION_LABELS,
    WEBM_AUDIO_CODECS,
    WEBM_VIDEO_CODECS,
)
from .errors import InvalidURLError, MissingDependencyError, UnsupportedFormatError, classify_error
from .models import AudioFormat, ContainerDecision, VideoFormat, VideoInfo
from .url_validator import validate_youtube_url
from .utils import ensure_std_streams


class YtdlpLogger:
    """Logger handed to yt-dlp so it never writes to sys.stdout/sys.stderr.

    yt-dlp routes to_screen/report_warning/report_error through
    params['logger'] (debug/warning/error) when one is set. Without it,
    yt-dlp writes to the captured sys.stderr, which on Android/Kivy may
    not be file-like and crashes with
    "'str' object has no attribute 'write'" on error paths such as
    members-only videos. Messages are kept in memory for diagnostics.
    """

    def __init__(self) -> None:
        self.messages: list[str] = []

    def _record(self, level: str, msg: object) -> None:
        try:
            self.messages.append(f"[{level}] {msg}")
            if len(self.messages) > 200:
                del self.messages[:-200]
        except Exception:
            pass

    def debug(self, msg: object) -> None:
        self._record("debug", msg)

    def info(self, msg: object) -> None:
        self._record("info", msg)

    def warning(self, msg: object) -> None:
        self._record("warning", msg)

    def error(self, msg: object) -> None:
        self._record("error", msg)


def build_js_runtime_opts() -> dict[str, Any]:
    """Build yt-dlp js_runtimes options (desktop deno/node/bun/qjs or Android libqjs.so)."""
    from .constants import is_android

    runtimes: dict[str, dict[str, Optional[str]]] = {}
    for name in ("deno", "node", "bun", "qjs"):
        path = shutil.which(name)
        if path:
            key = "quickjs" if name == "qjs" else name
            runtimes[key] = {"path": path}

    if is_android() and "quickjs" not in runtimes:
        try:
            from .android_bridge import discover_android_qjs

            qjs_path = discover_android_qjs()
            if qjs_path:
                runtimes["quickjs"] = {"path": qjs_path}
        except Exception:
            pass

    if not runtimes:
        # Safe Android/no-JS fallback: avoid failing on missing external runtime
        return {
            "extractor_args": {
                "youtube": {
                    "player_client": ["android_vr", "ios", "web"],
                }
            }
        }
    return {
        "js_runtimes": runtimes,
        "remote_components": ["ejs:github"],
    }


def build_common_ydl_opts(cookies_file: str = "", ffmpeg_path: str = "") -> dict[str, Any]:
    """Return baseline yt-dlp options suitable for both desktop and mobile."""
    ensure_std_streams()
    opts: dict[str, Any] = {
        "logger": YtdlpLogger(),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "socket_timeout": 25,
        "retries": 5,
        "fragment_retries": 5,
        "file_access_retries": 3,
        "http_chunk_size": 10 * 1024 * 1024,  # 10 MiB chunks for smoother progress & throttling resistance
        "concurrent_fragment_downloads": 3,
    }
    opts.update(build_js_runtime_opts())
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    if cookies_file and os.path.isfile(cookies_file):
        opts["cookiefile"] = cookies_file
    return opts


def _resolve_language_name(code: str, note: str = "") -> str:
    """Resolve a human-readable language name from a dynamic yt-dlp language code."""
    clean_code = (code or "").strip()
    if not clean_code or clean_code.lower() in ("none", "und"):
        # Check format_note hint if yt-dlp omitted the code
        low_note = (note or "").lower()
        if "original" in low_note:
            return "Original Audio"
        if "default" in low_note:
            return "Default Audio"
        return "Default / Unknown"

    base = clean_code.lower().split("-")[0].split("_")[0]
    if base in LANGUAGE_NAME_MAP:
        name = LANGUAGE_NAME_MAP[base]
        # Preserve regional variant tag if present (e.g., en-IN, pt-BR, es-419)
        if "-" in clean_code:
            region = clean_code.split("-", 1)[1].upper()
            if region not in ("ORIG", "DEFAULT"):
                return f"{name} ({region})"
        return name

    # Attempt optional stdlib/ICU-free friendly capitalization of unknown codes
    return clean_code.upper()


def _label_resolution(height: Optional[int], width: Optional[int]) -> str:
    if height and height > 0:
        if height in RESOLUTION_LABELS:
            return RESOLUTION_LABELS[height]
        return f"{height}p"
    if width and width > 0:
        return f"{width}w"
    return "Unknown"


def _parse_video_format(fmt: dict[str, Any]) -> Optional[VideoFormat]:
    vcodec = fmt.get("vcodec") or "none"
    if vcodec == "none":
        return None
    ext = (fmt.get("ext") or "").lower()
    # Skip storyboard / mhtml frames
    if ext in ("mhtml", "jpg", "jpeg", "png", "webp", "srt", "vtt"):
        return None
    note = str(fmt.get("format_note") or "")
    if "storyboard" in note.lower():
        return None

    acodec = fmt.get("acodec") or "none"
    width = fmt.get("width")
    height = fmt.get("height")
    fps = fmt.get("fps")
    if not height and not width:
        return None

    has_audio = acodec != "none"
    is_video_only = not has_audio

    return VideoFormat(
        format_id=str(fmt.get("format_id", "")),
        ext=ext or "mp4",
        width=int(width) if width else None,
        height=int(height) if height else None,
        fps=float(fps) if fps else None,
        vcodec=str(vcodec),
        acodec=str(acodec),
        tbr=float(fmt["tbr"]) if fmt.get("tbr") is not None else None,
        vbr=float(fmt["vbr"]) if fmt.get("vbr") is not None else None,
        filesize=int(fmt["filesize"]) if fmt.get("filesize") else None,
        filesize_approx=int(fmt["filesize_approx"]) if fmt.get("filesize_approx") else None,
        format_note=note,
        dynamic_range=str(fmt.get("dynamic_range") or "SDR"),
        protocol=str(fmt.get("protocol") or ""),
        resolution_label=_label_resolution(int(height) if height else None, int(width) if width else None),
        is_video_only=is_video_only,
        has_audio=has_audio,
    )


def _parse_audio_format(fmt: dict[str, Any]) -> Optional[AudioFormat]:
    acodec = fmt.get("acodec") or "none"
    vcodec = fmt.get("vcodec") or "none"
    # Dedicated audio-only streams have vcodec == 'none' and acodec != 'none'
    if acodec == "none" or vcodec != "none":
        return None
    ext = (fmt.get("ext") or "").lower()
    if ext in ("mhtml", "jpg", "jpeg", "png", "webp", "srt", "vtt"):
        return None

    raw_lang = str(fmt.get("language") or "").strip()
    note = str(fmt.get("format_note") or "").strip()
    low_note = note.lower()

    lang_code = raw_lang if raw_lang and raw_lang.lower() != "none" else "und"
    lang_name = _resolve_language_name(lang_code, note)

    lang_pref = int(fmt.get("language_preference") or 0)
    src_pref = int(fmt.get("source_preference") or 0)
    is_original = "original" in low_note or lang_pref >= 10
    is_dubbed = "dubbed" in low_note or "auto-dubbed" in low_note
    is_descriptive = "descriptive" in low_note

    return AudioFormat(
        format_id=str(fmt.get("format_id", "")),
        ext=ext or "m4a",
        acodec=str(acodec),
        abr=float(fmt["abr"]) if fmt.get("abr") is not None else None,
        asr=int(fmt["asr"]) if fmt.get("asr") else None,
        tbr=float(fmt["tbr"]) if fmt.get("tbr") is not None else None,
        filesize=int(fmt["filesize"]) if fmt.get("filesize") else None,
        filesize_approx=int(fmt["filesize_approx"]) if fmt.get("filesize_approx") else None,
        language_code=lang_code,
        language_name=lang_name,
        format_note=note,
        protocol=str(fmt.get("protocol") or ""),
        language_preference=lang_pref,
        source_preference=src_pref,
        is_original=is_original,
        is_dubbed=is_dubbed,
        is_descriptive=is_descriptive,
    )


def _codec_matches(codec: str, prefixes: tuple[str, ...]) -> bool:
    c = (codec or "").lower()
    return any(c.startswith(p) for p in prefixes)


def choose_output_container(
    video_fmt: Optional[VideoFormat],
    audio_fmt: Optional[AudioFormat],
    prefer_mp4: bool = False,
) -> ContainerDecision:
    """Select the best output container preserving original quality without unnecessary re-encoding."""
    if video_fmt is None:
        ext = (audio_fmt.ext if audio_fmt else "m4a").lower()
        return ContainerDecision(
            container=ext,
            video_stream_copy=False,
            audio_stream_copy=True,
            needs_ffmpeg=False,
            explanation="Audio-only download.",
        )

    if audio_fmt is None:
        # Video-only or progressive stream downloaded directly as its native container
        return ContainerDecision(
            container=video_fmt.ext or "mp4",
            video_stream_copy=True,
            audio_stream_copy=not video_fmt.is_video_only,
            needs_ffmpeg=False,
            explanation="Saved directly in native container without re-encoding.",
        )

    vcodec = video_fmt.vcodec or ""
    acodec = audio_fmt.acodec or ""

    mp4_ok = _codec_matches(vcodec, MP4_VIDEO_CODECS) and _codec_matches(acodec, MP4_AUDIO_CODECS)
    webm_ok = _codec_matches(vcodec, WEBM_VIDEO_CODECS) and _codec_matches(acodec, WEBM_AUDIO_CODECS)

    if mp4_ok:
        return ContainerDecision(
            container="mp4",
            video_stream_copy=True,
            audio_stream_copy=True,
            needs_ffmpeg=True,
            explanation="Stream copy to MP4 (zero quality loss, fast & widely compatible).",
        )

    if prefer_mp4 and _codec_matches(vcodec, MP4_VIDEO_CODECS):
        # Video fits MP4 cleanly; only audio (e.g. Opus) needs lightweight AAC re-encode for MP4 players
        return ContainerDecision(
            container="mp4",
            video_stream_copy=True,
            audio_stream_copy=False,
            needs_ffmpeg=True,
            audio_reencode_codec="aac",
            explanation="Video copied losslessly into MP4; audio converted to AAC for maximum device compatibility.",
        )

    if webm_ok:
        # MKV or WebM both stream-copy VP9/AV1+Opus with zero loss; WebM matches YouTube native pairing.
        # MKV offers broader mobile player seeking compatibility (e.g. VLC, MX Player, mpv).
        return ContainerDecision(
            container="webm",
            video_stream_copy=True,
            audio_stream_copy=True,
            needs_ffmpeg=True,
            explanation="Stream copy to WebM (preserves original VP9/AV1 video and Opus audio losslessly).",
        )

    # Mixed codecs (e.g. VP9 + AAC or H.264 + Opus): MKV supports virtually every codec via stream copy
    return ContainerDecision(
        container="mkv",
        video_stream_copy=True,
        audio_stream_copy=True,
        needs_ffmpeg=True,
        explanation="Stream copy to MKV (preserves original video and audio codecs with zero re-encoding).",
    )


def estimate_missing_size(filesize: Optional[int], tbr_kbps: Optional[float], duration: Optional[float]) -> Optional[int]:
    if filesize and filesize > 0:
        return filesize
    if tbr_kbps and duration and tbr_kbps > 0 and duration > 0:
        return int((tbr_kbps * 1000.0 / 8.0) * duration)
    return None


def parse_info_dict(url: str, info: dict[str, Any]) -> VideoInfo:
    """Convert a yt-dlp info dict into a structured VideoInfo object."""
    formats = info.get("formats") or []
    duration = info.get("duration")
    dur_float = float(duration) if duration is not None else None

    video_formats: list[VideoFormat] = []
    audio_formats: list[AudioFormat] = []

    for fmt in formats:
        vf = _parse_video_format(fmt)
        if vf is not None:
            if not vf.estimated_size:
                approx = estimate_missing_size(None, vf.vbr or vf.tbr, dur_float)
                if approx:
                    vf.filesize_approx = approx
            video_formats.append(vf)

        af = _parse_audio_format(fmt)
        if af is not None:
            if not af.estimated_size:
                approx = estimate_missing_size(None, af.abr or af.tbr, dur_float)
                if approx:
                    af.filesize_approx = approx
            audio_formats.append(af)

    # Sort video formats: highest resolution -> highest FPS -> prefer direct HTTPS over m3u8 -> video-only -> highest bitrate
    video_formats.sort(
        key=lambda v: (
            v.height or 0,
            v.width or 0,
            v.fps or 0.0,
            0 if v.is_hls_or_dash else 1,
            1 if v.is_video_only else 0,
            v.tbr or v.vbr or 0.0,
        ),
        reverse=True,
    )

    # Sort audio formats: original/higher language preference first, then language name, then highest bitrate
    audio_formats.sort(
        key=lambda a: (
            1 if a.is_original else 0,
            a.language_preference,
            0 if a.is_dubbed else 1,
            0 if a.is_descriptive else 1,
            a.language_name.lower(),
            a.bitrate_kbps or 0.0,
        ),
        reverse=True,
    )

    # Keep the list cleanly ordered by language name alphabetically after original, with highest bitrate first per language
    def _audio_sort_key(a: AudioFormat):
        return (
            0 if a.is_original else 1,
            1 if a.is_descriptive else 0,
            a.language_name.lower(),
            a.language_code.lower(),
            1 if a.is_hls_or_dash else 0,
            -(a.bitrate_kbps or 0.0),
        )

    audio_formats.sort(key=_audio_sort_key)

    # Pick best thumbnail URL
    thumb = str(info.get("thumbnail") or "")
    if not thumb and info.get("thumbnails"):
        thumbs = [t for t in info["thumbnails"] if t.get("url")]
        if thumbs:
            thumb = str(thumbs[-1]["url"])

    if not video_formats and not audio_formats:
        raise UnsupportedFormatError(
            "No downloadable video or audio formats were found for this URL."
        )

    return VideoInfo(
        url=url,
        video_id=str(info.get("id") or ""),
        title=str(info.get("title") or "Untitled Video"),
        channel=str(info.get("channel") or info.get("uploader") or "Unknown Channel"),
        channel_id=str(info.get("channel_id") or info.get("uploader_id") or ""),
        duration=dur_float,
        thumbnail_url=thumb,
        upload_date=str(info.get("upload_date") or ""),
        view_count=int(info["view_count"]) if info.get("view_count") is not None else None,
        description=str(info.get("description") or "")[:600],
        is_live=bool(info.get("is_live")),
        video_formats=video_formats,
        audio_formats=audio_formats,
        raw_format_count=len(formats),
    )


def analyze_url(url: str, cookies_file: str = "", ffmpeg_path: str = "") -> VideoInfo:
    """Validate URL and extract complete video metadata, all resolutions, and all audio streams."""
    validated = validate_youtube_url(url)

    try:
        import yt_dlp
    except ImportError as exc:
        raise MissingDependencyError(
            "yt-dlp is not installed. Run: pip install --upgrade yt-dlp",
            str(exc),
        ) from exc

    opts = build_common_ydl_opts(cookies_file=cookies_file, ffmpeg_path=ffmpeg_path)
    opts["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(validated.normalized_url, download=False)
            if not info:
                raise InvalidURLError("Could not retrieve video information for this URL.")
            return parse_info_dict(validated.normalized_url, info)
    except Exception as exc:
        raise classify_error(exc) from exc
