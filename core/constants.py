"""Application-wide constants and configuration defaults."""

from __future__ import annotations

import os
import sys

APP_NAME = "Ultimate YouTube Downloader"
APP_SLUG = "ultimate_youtube_downloader"
APP_VERSION = "1.0.4"

ANDROID_DOWNLOAD_DIR = "/storage/emulated/0/Download"


def is_android() -> bool:
    """Return True when running inside an Android Python runtime (p4a / Chaquopy)."""
    return (
        "ANDROID_ARGUMENT" in os.environ
        or "ANDROID_PRIVATE" in os.environ
        or hasattr(sys, "getandroidapilevel")
    )


def get_android_api_level() -> int:
    """Return the Android SDK API level, or 0 when not on Android."""
    if not is_android():
        return 0
    if hasattr(sys, "getandroidapilevel"):
        try:
            return int(sys.getandroidapilevel())
        except Exception:
            pass
    try:
        from jnius import autoclass  # type: ignore

        BuildVersion = autoclass("android.os.Build$VERSION")
        return int(BuildVersion.SDK_INT)
    except Exception:
        return 0


SUPPORTED_AUDIO_OUTPUT_FORMATS = ("mp3", "m4a", "aac", "wav", "opus")

AUDIO_QUALITY_PRESETS = {
    "Best (Original / Highest)": "best",
    "320 kbps": "320",
    "256 kbps": "256",
    "192 kbps": "192",
    "128 kbps": "128",
    "96 kbps": "96",
    "64 kbps": "64",
}

# ISO 639-1 / BCP-47 fallback display names (used ONLY to make dynamic yt-dlp
# language codes human-readable when yt-dlp doesn't supply a localized name).
# Languages themselves are ALWAYS detected dynamically from YouTube metadata.
LANGUAGE_NAME_MAP: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "ja": "Japanese",
    "ta": "Tamil",
    "te": "Telugu",
    "ko": "Korean",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "zh": "Chinese",
    "ar": "Arabic",
    "bn": "Bengali",
    "mr": "Marathi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "tr": "Turkish",
    "vi": "Vietnamese",
    "th": "Thai",
    "id": "Indonesian",
    "ms": "Malay",
    "fil": "Filipino",
    "nl": "Dutch",
    "pl": "Polish",
    "sv": "Swedish",
    "da": "Danish",
    "no": "Norwegian",
    "fi": "Finnish",
    "cs": "Czech",
    "sk": "Slovak",
    "ro": "Romanian",
    "hu": "Hungarian",
    "uk": "Ukrainian",
    "el": "Greek",
    "he": "Hebrew",
    "fa": "Persian",
    "sw": "Swahili",
    "und": "Unknown",
    "orig": "Original",
}

# Friendly labels for standard video heights (higher resolutions auto-label as "{h}p").
RESOLUTION_LABELS: dict[int, str] = {
    144: "144p",
    240: "240p",
    360: "360p",
    480: "480p",
    720: "720p HD",
    1080: "1080p Full HD",
    1440: "1440p 2K",
    2160: "2160p 4K",
    4320: "4320p 8K",
}

# Container compatibility rules for stream copy (-c copy) without re-encoding
MP4_VIDEO_CODECS = ("avc", "h264", "hev", "h265", "hvc", "mp4v", "av01", "av1")
MP4_AUDIO_CODECS = ("aac", "mp4a", "mp3", "ac-3", "ac3", "ec-3", "eac3", "alac")
WEBM_VIDEO_CODECS = ("vp8", "vp9", "vp09", "av01", "av1")
WEBM_AUDIO_CODECS = ("opus", "vorbis")

DEFAULT_CONCURRENT_DOWNLOADS = 2
MIN_REQUIRED_FREE_BYTES = 50 * 1024 * 1024  # 50 MiB safety floor
