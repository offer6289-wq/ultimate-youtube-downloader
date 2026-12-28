"""Dependency checker for Python, yt-dlp, FFmpeg, FFprobe, codecs, and JS runtimes."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Callable, Optional

from .constants import get_android_api_level, is_android
from .models import DependencyStatus


def find_ffmpeg() -> str:
    """Locate FFmpeg binary on Android or Desktop platforms."""
    if is_android():
        from .android_bridge import discover_android_ffmpeg

        android_path = discover_android_ffmpeg()
        if android_path:
            return android_path

    env_path = os.environ.get("FFMPEG_BINARY")
    if env_path and os.path.isfile(env_path) and os.access(env_path, os.X_OK):
        return env_path

    which_path = shutil.which("ffmpeg")
    if which_path:
        return which_path

    # Common fallback paths on Linux/macOS/Windows/Termux
    fallbacks = [
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
        "/data/data/com.termux/files/usr/bin/ffmpeg",
    ]
    for path in fallbacks:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


def find_ffprobe() -> str:
    if is_android():
        from .android_bridge import discover_android_ffprobe

        android_path = discover_android_ffprobe()
        if android_path:
            return android_path

    which_path = shutil.which("ffprobe")
    if which_path:
        return which_path

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        sibling = os.path.join(os.path.dirname(ffmpeg), "ffprobe")
        if os.path.isfile(sibling) and os.access(sibling, os.X_OK):
            return sibling
    return ""


def find_js_runtime() -> str:
    """Detect available JS runtime (used by yt-dlp for YouTube n-sig/EJS challenges)."""
    for name in ("deno", "node", "bun", "qjs"):
        path = shutil.which(name)
        if path:
            return f"{name} ({path})"
    return ""


def _run_quick(cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
            **kwargs,
        )
        return proc.returncode, proc.stdout or ""
    except Exception as exc:
        return -1, str(exc)


def check_ffmpeg_codecs(ffmpeg_path: str) -> dict[str, bool]:
    """Inspect whether FFmpeg supports key encoders needed for audio conversion."""
    needed = {
        "mp3 (libmp3lame)": "libmp3lame",
        "opus (libopus)": "libopus",
        "aac": "aac",
        "wav (pcm_s16le)": "pcm_s16le",
        "copy": None,
    }
    if not ffmpeg_path:
        return {label: False for label in needed}

    rc, out = _run_quick([ffmpeg_path, "-hide_banner", "-encoders"], timeout=6.0)
    if rc != 0:
        return {label: (enc is None) for label, enc in needed.items()}

    result: dict[str, bool] = {}
    for label, encoder in needed.items():
        if encoder is None:
            result[label] = True
        else:
            result[label] = bool(re.search(rf"\b{re.escape(encoder)}\b", out))
    return result


def check_dependencies() -> DependencyStatus:
    """Perform a live check of Python, yt-dlp, FFmpeg, FFprobe, codecs, and platform."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    ytdlp_ok = False
    ytdlp_ver = ""
    try:
        import yt_dlp

        ytdlp_ok = True
        ytdlp_ver = getattr(yt_dlp.version, "__version__", "installed")
    except Exception:
        ytdlp_ok = False
        ytdlp_ver = "Not installed"

    ffmpeg_path = find_ffmpeg()
    ffmpeg_ok = bool(ffmpeg_path)
    ffmpeg_ver = "Not found"
    if ffmpeg_ok:
        rc, out = _run_quick([ffmpeg_path, "-version"], timeout=5.0)
        if rc == 0 and out:
            ffmpeg_ver = out.splitlines()[0].strip()
        else:
            ffmpeg_ok = False
            ffmpeg_ver = f"Found at {ffmpeg_path}, but failed to execute"

    ffprobe_path = find_ffprobe()
    ffprobe_ok = bool(ffprobe_path)

    codecs = check_ffmpeg_codecs(ffmpeg_path) if ffmpeg_ok else {}
    js_rt = find_js_runtime()
    on_android = is_android()
    api_level = get_android_api_level()

    notes: list[str] = []
    if on_android:
        notes.append(f"Android runtime detected (API {api_level}).")
        if api_level >= 29:
            notes.append(
                "Android 10+ uses MediaStore.Downloads to save directly to /storage/emulated/0/Download/ without broad file permissions."
            )
            notes.append(
                "On Android 10+, FFmpeg must live in nativeLibraryDir (libffmpeg.so) due to W^X SELinux rules."
            )
    else:
        notes.append(f"Desktop runtime ({sys.platform}).")

    if not ytdlp_ok:
        notes.append("Install yt-dlp: pip install --upgrade yt-dlp")
    if not ffmpeg_ok:
        if on_android:
            notes.append(
                "FFmpeg missing: bundle libffmpeg.so in jniLibs/arm64-v8a/ when building APK (see android/ANDROID_SETUP.md)."
            )
        else:
            notes.append(
                "Install FFmpeg: sudo apt install ffmpeg (Linux) | brew install ffmpeg (macOS) | winget install Gyan.FFmpeg (Windows)"
            )
    if not js_rt:
        notes.append(
            "No JS runtime (deno/node/bun) found. Some YouTube videos may require one for full format access."
        )

    return DependencyStatus(
        python_version=py_ver,
        ytdlp_installed=ytdlp_ok,
        ytdlp_version=ytdlp_ver,
        ffmpeg_installed=ffmpeg_ok,
        ffmpeg_path=ffmpeg_path,
        ffmpeg_version=ffmpeg_ver,
        ffprobe_installed=ffprobe_ok,
        ffprobe_path=ffprobe_path,
        ffmpeg_codecs=codecs,
        js_runtime=js_rt or "None detected",
        android_mode=on_android,
        android_api_level=api_level,
        platform_notes=notes,
    )


def update_ytdlp(progress_cb: Optional[Callable[[str], None]] = None) -> tuple[bool, str]:
    """Update yt-dlp via pip (desktop) or explain APK limitation on Android."""
    if is_android():
        return (
            False,
            "On Android APKs, pip cannot overwrite bundled read-only libraries directly. "
            "Update yt-dlp in requirements/buildozer.spec or use a Chaquopy/user-site wheel updater.",
        )

    if progress_cb:
        progress_cb("Updating yt-dlp via pip...")

    cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"]
    rc, out = _run_quick(cmd, timeout=180.0)
    if rc != 0:
        return False, f"Failed to update yt-dlp:\n{out[-400:]}"

    # Refresh module version in-process (note: full reload of all submodules requires restart)
    try:
        import importlib
        import yt_dlp.version

        importlib.reload(yt_dlp.version)
        new_ver = yt_dlp.version.__version__
    except Exception:
        new_ver = "latest"

    return True, f"yt-dlp updated successfully (version: {new_ver}). Restart the app to load all updated extractors."
