"""Downloads folder integration, disk space validation, permissions, and file opening."""

from __future__ import annotations

import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from .constants import (
    ANDROID_DOWNLOAD_DIR,
    APP_SLUG,
    MIN_REQUIRED_FREE_BYTES,
    get_android_api_level,
    is_android,
)
from .errors import InsufficientStorageError, StoragePermissionError
from .utils import format_bytes, unique_filepath


def get_app_data_dir() -> str:
    """Return persistent directory for app settings, history, and cached thumbnails."""
    if is_android():
        from .android_bridge import get_android_private_dir

        priv = get_android_private_dir()
        if priv:
            path = os.path.join(priv, "data")
            os.makedirs(path, exist_ok=True)
            return path
    base = os.path.join(Path.home(), f".{APP_SLUG}")
    os.makedirs(base, exist_ok=True)
    return base


def get_temp_work_root() -> str:
    """Return a writable temporary workspace directory for intermediate streams."""
    if is_android():
        from .android_bridge import get_android_cache_dir

        cache = get_android_cache_dir()
        if cache:
            path = os.path.join(cache, "yt_temp")
            os.makedirs(path, exist_ok=True)
            return path
    path = os.path.join(tempfile.gettempdir(), f"{APP_SLUG}_work")
    os.makedirs(path, exist_ok=True)
    return path


def get_default_download_dir() -> str:
    """Resolve the device's Downloads directory explicitly (never silently falls back)."""
    if is_android():
        return ANDROID_DOWNLOAD_DIR

    # Desktop: Linux XDG, macOS, Windows standard Downloads directory
    home_dir = os.path.normpath(str(Path.home()))
    if sys.platform.startswith("linux"):
        try:
            out = subprocess.check_output(
                ["xdg-user-dir", "DOWNLOAD"],
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).decode("utf-8", errors="ignore").strip()
            if out and os.path.isabs(out) and os.path.normpath(out) != home_dir:
                return out
        except Exception:
            pass

    downloads = str(Path.home() / "Downloads")
    return downloads


def resolve_download_dir(configured_dir: str = "") -> str:
    """Return the active target Downloads directory."""
    if configured_dir and configured_dir.strip():
        return configured_dir.strip()
    return get_default_download_dir()


def check_free_space(directory: str, required_bytes: Optional[int] = None) -> tuple[bool, int, int]:
    """Check free space on the filesystem containing directory.

    Returns (enough_space, free_bytes, needed_bytes).
    """
    needed = max(MIN_REQUIRED_FREE_BYTES, int((required_bytes or 0) * 1.15))
    probe = directory
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    if not probe or not os.path.exists(probe):
        probe = get_temp_work_root()
    try:
        usage = shutil.disk_usage(probe)
        return usage.free >= needed, usage.free, needed
    except Exception:
        # Cannot determine free space on virtual storage (e.g., SAF/MediaStore); allow attempt
        return True, -1, needed


def ensure_storage_ready(target_dir: str, required_bytes: Optional[int] = None, saf_tree_uri: str = "") -> None:
    """Validate write permissions and free disk space BEFORE starting a download."""
    if is_android():
        api = get_android_api_level()
        if saf_tree_uri:
            # SAF handles permission via persisted URI grant
            ok, free, needed = check_free_space(get_temp_work_root(), required_bytes)
            if not ok:
                raise InsufficientStorageError(
                    f"Insufficient storage space. Need ~{format_bytes(needed)}, "
                    f"only {format_bytes(free)} free."
                )
            return

        if api >= 29:
            # Android 10+: MediaStore.Downloads handles writing to /storage/emulated/0/Download/
            ok, free, needed = check_free_space(get_temp_work_root(), required_bytes)
            if not ok:
                raise InsufficientStorageError(
                    f"Insufficient storage space. Need ~{format_bytes(needed)}, "
                    f"only {format_bytes(free)} free."
                )
            return

        from .android_bridge import has_storage_permission

        if not has_storage_permission():
            raise StoragePermissionError(
                "Storage permission is required on Android 9 and below to save to "
                f"{ANDROID_DOWNLOAD_DIR}. Tap 'Grant Storage Permission' in Settings."
            )

    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        raise StoragePermissionError(
            f"Cannot create or access Downloads folder '{target_dir}'. "
            "Check folder permissions or choose another directory in Settings.",
            str(exc),
        ) from exc

    # Probe write permission using a tiny temp file
    probe_file = os.path.join(target_dir, f".{APP_SLUG}_write_test")
    try:
        with open(probe_file, "wb") as f:
            f.write(b"ok")
        os.remove(probe_file)
    except OSError as exc:
        raise StoragePermissionError(
            f"No write permission for Downloads folder '{target_dir}'. "
            "Grant storage permissions or select a writable folder in Settings.",
            str(exc),
        ) from exc

    ok, free, needed = check_free_space(target_dir, required_bytes)
    if not ok:
        raise InsufficientStorageError(
            f"Not enough free space in '{target_dir}'. Need ~{format_bytes(needed)}, "
            f"only {format_bytes(free)} available."
        )


def finalize_to_downloads(
    src_file: str,
    target_dir: str,
    desired_stem: str,
    ext: str,
    saf_tree_uri: str = "",
) -> tuple[str, str]:
    """Move a completed file from temp workspace into Downloads cleanly.

    On Android 10+, writes directly into /storage/emulated/0/Download/ via MediaStore
    (or via SAF if user selected a custom SAF directory). Never silently saves elsewhere.

    Returns (display_path, uri_or_path).
    """
    if not os.path.isfile(src_file):
        raise FileNotFoundError(f"Expected output file missing: {src_file}")

    clean_ext = ext.lstrip(".").lower()
    mime_type = mimetypes.guess_type(f"file.{clean_ext}")[0] or "application/octet-stream"

    if is_android():
        from .android_bridge import (
            save_file_to_mediastore_downloads,
            save_file_to_saf_tree,
        )
        from .utils import sanitize_filename

        safe_name = f"{sanitize_filename(desired_stem)}.{clean_ext}"

        if saf_tree_uri:
            try:
                rel_name, uri = save_file_to_saf_tree(src_file, saf_tree_uri, safe_name, mime_type)
                return f"SAF Folder / {rel_name}", uri
            except Exception as exc:
                raise StoragePermissionError(
                    "Failed to save to the selected SAF folder. Re-pick the folder in Settings.",
                    str(exc),
                ) from exc

        try:
            human_path, uri = save_file_to_mediastore_downloads(
                src_file, safe_name, mime_type=mime_type, subdir=""
            )
            return human_path, uri
        except Exception as exc:
            raise StoragePermissionError(
                f"Could not save to {ANDROID_DOWNLOAD_DIR}/. "
                "Grant storage permissions or select a Downloads folder using SAF in Settings.",
                str(exc),
            ) from exc

    # Desktop path
    os.makedirs(target_dir, exist_ok=True)
    dest_path = unique_filepath(target_dir, desired_stem, clean_ext)
    try:
        shutil.move(src_file, dest_path)
    except OSError:
        shutil.copy2(src_file, dest_path)
        try:
            os.remove(src_file)
        except OSError:
            pass
    return dest_path, dest_path


def open_downloaded_file(path: str, content_uri: str = "") -> tuple[bool, str]:
    """Open a downloaded media file with the device's default player."""
    if is_android():
        from .android_bridge import open_file_android

        return open_file_android(path, content_uri=content_uri)

    if not path or not os.path.exists(path):
        return False, f"File not found: {path}"
    try:
        if sys.platform.startswith("darwin"):
            subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, ""
    except Exception as exc:
        return False, f"Could not open file: {exc}"


def show_file_location(path: str) -> tuple[bool, str]:
    """Open the containing folder in the system file manager."""
    if is_android():
        from .android_bridge import open_downloads_app_android

        return open_downloads_app_android()

    if not path:
        return False, "No file path recorded."
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if not os.path.exists(folder):
        return False, f"Folder not found: {folder}"
    try:
        if sys.platform.startswith("darwin"):
            if os.path.isfile(path):
                subprocess.Popen(["open", "-R", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(["open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            if os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                subprocess.Popen(["explorer", os.path.normpath(folder)])
        else:
            subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, ""
    except Exception as exc:
        return False, f"Could not open folder: {exc}"
