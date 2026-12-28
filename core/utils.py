"""Formatting, filename sanitization, and clipboard helper utilities."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from typing import Optional

from .constants import is_android


_STD_STREAM_FALLBACKS: list = []


def ensure_std_streams() -> None:
    """Guarantee sys.stdout/sys.stderr are file-like objects with .write().

    On Android (python-for-android/Kivy) the standard streams can be replaced
    by non-file objects (even plain strings). yt-dlp captures sys.stdout /
    sys.stderr at YoutubeDL construction and later calls .write() on them
    when reporting warnings/errors -- e.g. the members-only error -- which
    crashes with "'str' object has no attribute 'write'" and masks the real
    error. Normal videos never print anything, so they appear to work.
    Replace any broken stream with an in-memory text stream.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not callable(getattr(stream, "write", None)):
            fallback = io.StringIO()
            _STD_STREAM_FALLBACKS.append(fallback)
            setattr(sys, name, fallback)


def format_bytes(num_bytes: Optional[float]) -> str:
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def format_speed(bps: Optional[float]) -> str:
    if bps is None or bps <= 0:
        return "—"
    return f"{format_bytes(bps)}/s"


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "—"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "—"
    total = int(round(seconds))
    if total >= 36000:
        return "10h+"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def format_views(count: Optional[int]) -> str:
    if count is None:
        return ""
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f}B views"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M views"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K views"
    return f"{count} views"


def sanitize_filename(name: str, max_len: int = 120) -> str:
    """Create a cross-platform (Android FAT32/exFAT/ext4, Windows, Linux, macOS) safe filename stem."""
    text = (name or "video").strip()
    # Replace disallowed characters
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    # Collapse whitespace & underscores nicely
    text = re.sub(r"\s+", " ", text).strip(" ._-")
    if not text:
        text = "video"
    # Reserve Windows reserved names just in case
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if text.upper() in reserved:
        text = f"_{text}"
    if len(text) > max_len:
        text = text[:max_len].rstrip(" ._-")
    return text or "video"


def unique_filepath(directory: str, stem: str, ext: str) -> str:
    """Return a non-colliding path inside directory (adds ' (2)', ' (3)', etc.)."""
    clean_ext = ext.lstrip(".").lower()
    base = sanitize_filename(stem)
    candidate = os.path.join(directory, f"{base}.{clean_ext}")
    if not os.path.exists(candidate):
        return candidate
    for idx in range(2, 1000):
        candidate = os.path.join(directory, f"{base} ({idx}).{clean_ext}")
        if not os.path.exists(candidate):
            return candidate
    import time

    return os.path.join(directory, f"{base}_{int(time.time())}.{clean_ext}")


def get_clipboard_text() -> str:
    """Read clipboard text safely across Android, Kivy, and Desktop platforms."""
    if is_android():
        try:
            from .android_bridge import get_android_clipboard

            return get_android_clipboard()
        except Exception:
            pass

    try:
        from kivy.core.clipboard import Clipboard

        text = Clipboard.paste()
        if text:
            return text.strip()
    except Exception:
        pass

    # Fallback on Linux headless/desktop
    if sys.platform.startswith("linux"):
        for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "-ob"], ["wl-paste", "-n"]):
            try:
                out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=2)
                return out.decode("utf-8", errors="ignore").strip()
            except Exception:
                continue
    return ""


def set_clipboard_text(text: str) -> bool:
    """Copy text to clipboard safely."""
    try:
        from kivy.core.clipboard import Clipboard

        Clipboard.copy(text)
        return True
    except Exception:
        return False
