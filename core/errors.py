"""Structured exceptions and user-friendly error classification."""

from __future__ import annotations

import errno
import re


class DownloaderError(Exception):
    """Base error carrying a clean user-facing message and optional technical detail."""

    def __init__(self, user_message: str, detail: str = "", category: str = "general"):
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail
        self.category = category


class InvalidURLError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="invalid_url")


class VideoUnavailableError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="unavailable")


class UnsupportedFormatError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="format")


class NetworkError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="network")


class FFmpegError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="ffmpeg")


class MissingDependencyError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="dependency")


class StoragePermissionError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="permission")


class InsufficientStorageError(DownloaderError):
    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message, detail, category="storage_space")


class DownloadCancelledError(DownloaderError):
    def __init__(self, message: str = "Download cancelled by user."):
        super().__init__(message, "", category="cancelled")


class DownloadPausedError(DownloaderError):
    def __init__(self, message: str = "Download paused by user."):
        super().__init__(message, "", category="paused")


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[mK]", "", text or "")


def classify_error(exc: BaseException) -> DownloaderError:
    """Convert any raw yt-dlp, FFmpeg, network, or OS error into a clear DownloaderError."""
    if isinstance(exc, DownloaderError):
        return exc

    raw = _strip_ansi(str(exc)).strip()
    low = raw.lower()

    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC or "no space left on device" in low:
            return InsufficientStorageError(
                "Not enough free storage space to save this file. Free up space and retry.",
                raw,
            )
        if exc.errno in (errno.EACCES, errno.EPERM) or "permission denied" in low:
            return StoragePermissionError(
                "Storage permission denied. Grant Downloads access or choose a writable folder via Settings.",
                raw,
            )

    if "no space left on device" in low or "disk full" in low:
        return InsufficientStorageError(
            "Not enough free storage space to complete the download.",
            raw,
        )

    if "permission denied" in low or "read-only file system" in low or "operation not permitted" in low:
        return StoragePermissionError(
            "Cannot write to the selected Downloads folder. Check storage permissions or select a folder using the picker.",
            raw,
        )

    if "no module named" in low and "yt_dlp" in low:
        return MissingDependencyError(
            "yt-dlp is not installed. Install it using: pip install --upgrade yt-dlp",
            raw,
        )

    if "ffmpeg" in low and ("not found" in low or "not installed" in low or "no such file" in low):
        return MissingDependencyError(
            "FFmpeg is required for merging streams or converting audio, but it was not found.",
            raw,
        )

    if "private video" in low:
        return VideoUnavailableError(
            "This video is private and cannot be downloaded without authorized account cookies.",
            raw,
        )
    if "sign in to confirm your age" in low or "age-restricted" in low:
        return VideoUnavailableError(
            "This video is age-restricted. Provide valid browser cookies in Settings to access it.",
            raw,
        )
    if (
        "members-only" in low
        or "members only" in low
        or "join this channel" in low
        or "only available to members" in low
    ):
        return VideoUnavailableError(
            "This is a members-only video. It can be downloaded only with "
            "cookies from an account that owns the channel or has its "
            "membership: export cookies.txt (Netscape format) from a browser "
            "logged in to that account, then import it in Settings > "
            "Import Cookies File and analyze again.",
            raw,
        )
    if "not available in your country" in low or "geo-restricted" in low or "blocked it in your country" in low:
        return VideoUnavailableError(
            "This video is blocked or unavailable in your region.",
            raw,
        )
    if "sign in to confirm you" in low or "not a bot" in low:
        return VideoUnavailableError(
            "YouTube requested bot verification (sign-in). Update yt-dlp, try another network, or configure cookies in Settings.",
            raw,
        )
    if (
        "video unavailable" in low
        or "has been removed" in low
        or "does not exist" in low
        or "account associated with this video has been terminated" in low
        or "this video is no longer available" in low
        or "incomplete youtube id" in low
    ):
        return VideoUnavailableError(
            "This video is unavailable, deleted, or the YouTube link is invalid.",
            raw,
        )
    if "premieres in" in low or "live event will begin" in low:
        return VideoUnavailableError(
            "This livestream or premiere has not started yet.",
            raw,
        )

    if "the downloaded file is empty" in low:
        return UnsupportedFormatError(
            "The selected stream returned empty data (common with some HLS/m3u8 streams). Please select a direct HTTPS MP4/WebM format instead.",
            raw,
        )
    if "requested format is not available" in low or "no suitable format" in low:
        return UnsupportedFormatError(
            "The selected resolution or audio format is no longer available for this video. Re-analyze the URL and choose another format.",
            raw,
        )
    if "unsupported url" in low:
        return InvalidURLError(
            "This URL is not supported. Please enter a valid YouTube video URL.",
            raw,
        )

    if "ffmpeg" in low or "ffprobe" in low or "postprocessing" in low or "encoder" in low:
        return FFmpegError(
            f"FFmpeg processing failed: {raw[:240]}" if raw else "FFmpeg processing failed.",
            raw,
        )

    network_markers = (
        "connection reset",
        "connection aborted",
        "connection refused",
        "timed out",
        "timeout",
        "temporary failure in name resolution",
        "name or service not known",
        "network is unreachable",
        "ssl:",
        "certificate verify failed",
        "http error 5",
        "http error 429",
        "unable to download webpage",
        "unable to download video data",
        "incomplete read",
        "read timed out",
        "remote disconnected",
    )
    if any(m in low for m in network_markers):
        if "http error 429" in low:
            return NetworkError(
                "YouTube temporarily rate-limited requests (HTTP 429). Wait a few moments and retry.",
                raw,
            )
        if "certificate verify failed" in low:
            return NetworkError(
                "SSL certificate verification failed. Ensure your device date/time is accurate and certifi is installed.",
                raw,
            )
        return NetworkError(
            "Network error or interrupted connection. Check your internet connection and retry.",
            raw,
        )

    if "http error 403" in low or "forbidden" in low:
        return NetworkError(
            "Access to the media stream was rejected (HTTP 403). Updating yt-dlp usually fixes this issue.",
            raw,
        )

    return DownloaderError(
        raw[:280] if raw else "An unexpected error occurred during the operation.",
        raw,
        category="general",
    )
