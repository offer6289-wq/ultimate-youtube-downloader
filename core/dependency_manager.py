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


def get_ffmpeg_subprocess_env() -> dict[str, str]:
    """Return subprocess environment configured for executing FFmpeg (sets LD_LIBRARY_PATH on Android)."""
    if is_android():
        from .android_bridge import get_android_ffmpeg_env

        return get_android_ffmpeg_env()
    return os.environ.copy()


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
    """Detect available JS runtime (deno/node/bun/qjs or Android bundled libqjs.so)."""
    for name in ("deno", "node", "bun", "qjs"):
        path = shutil.which(name)
        if path:
            return f"{name} ({path})"
    if is_android():
        from .android_bridge import discover_android_qjs

        qjs_path = discover_android_qjs()
        if qjs_path:
            return f"quickjs ({qjs_path})"
    return ""


def _run_quick(cmd: list[str], timeout: float = 5.0, env: Optional[dict[str, str]] = None) -> tuple[int, str]:
    try:
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        if env is not None:
            kwargs["env"] = env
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


def check_ffmpeg_codecs(ffmpeg_path: str, env: Optional[dict[str, str]] = None) -> dict[str, bool]:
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

    rc, out = _run_quick([ffmpeg_path, "-hide_banner", "-encoders"], timeout=8.0, env=env)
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
    """Perform a live check of Python, yt-dlp, FFmpeg, FFprobe, codecs, and JS runtime."""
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

    on_android = is_android()
    api_level = get_android_api_level()
    notes: list[str] = []

    ffmpeg_env: Optional[dict[str, str]] = None
    if on_android:
        from .android_bridge import ensure_android_ffmpeg_ready

        ffmpeg_path, ffprobe_path, ffmpeg_env, ff_note = ensure_android_ffmpeg_ready()
        if ff_note:
            notes.append(ff_note)
    else:
        ffmpeg_path = find_ffmpeg()
        ffprobe_path = find_ffprobe()
        ffmpeg_env = os.environ.copy()

    ffmpeg_ok = bool(ffmpeg_path)
    ffmpeg_ver = "Not found"
    if ffmpeg_ok:
        rc, out = _run_quick([ffmpeg_path, "-version"], timeout=8.0, env=ffmpeg_env)
        if rc == 0 and out:
            ffmpeg_ver = out.splitlines()[0].strip()
        else:
            ffmpeg_ok = False
            detail = " ".join(out.strip().splitlines())[:160]
            ffmpeg_ver = f"Failed ({rc}): {detail}" if detail else f"Found at {ffmpeg_path}, failed to execute ({rc})"

    ffprobe_ok = bool(ffprobe_path)
    codecs = check_ffmpeg_codecs(ffmpeg_path, env=ffmpeg_env) if ffmpeg_ok else {}
    js_rt = find_js_runtime()

    if on_android:
        notes.append(f"Android runtime detected (API {api_level}).")
        if api_level >= 29:
            notes.append(
                "Android 10+ uses MediaStore.Downloads to save directly to /storage/emulated/0/Download/."
            )
            notes.append(
                "FFmpeg runs from nativeLibraryDir/libffmpeg.so with extracted runtime libs via LD_LIBRARY_PATH."
            )
    else:
        notes.append(f"Desktop runtime ({sys.platform}).")

    if not ytdlp_ok:
        notes.append("Install yt-dlp: pip install --upgrade yt-dlp")
    if not ffmpeg_ok:
        if on_android:
            notes.append(
                "FFmpeg unavailable: verify libffmpeg.so, libffmpeg.zip.so, and libc++_shared.so are bundled in lib/arm64-v8a/."
            )
        else:
            notes.append(
                "Install FFmpeg: sudo apt install ffmpeg (Linux) | brew install ffmpeg (macOS) | winget install Gyan.FFmpeg (Windows)"
            )
    if not js_rt:
        notes.append(
            "No JS runtime (QuickJS/Node/Deno) detected. YouTube client fallback mode will be used; some high-res formats may require QuickJS."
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
            "Install an updated APK release to get the latest yt-dlp extractors.",
        )

    if progress_cb:
        progress_cb("Updating yt-dlp via pip...")

    cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"]
    rc, out = _run_quick(cmd, timeout=180.0)
    if rc != 0:
        return False, f"Failed to update yt-dlp:\n{out[-400:]}"

    try:
        import importlib
        import yt_dlp.version

        importlib.reload(yt_dlp.version)
        new_ver = yt_dlp.version.__version__
    except Exception:
        new_ver = "latest"

    return True, f"yt-dlp updated successfully (version: {new_ver}). Restart the app to load all updated extractors."
