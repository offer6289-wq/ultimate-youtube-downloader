"""Android platform bridge using pyjnius & android.permissions.

Handles:
- Extracting bundled Termux/youtubedl-android FFmpeg shared libraries from
  nativeLibraryDir/libffmpeg.zip.so into app-private storage (preserving all
  Unix symlinks) and constructing subprocess LD_LIBRARY_PATH safely without
  mutating the host Python process environment.
- Discovering nativeLibraryDir/libffmpeg.so, libffprobe.so, and libqjs.so (QuickJS).
- MediaStore.Downloads (API 29+), legacy Downloads (API <= 28), SAF picker,
  FileProvider / MediaStore Intent.ACTION_VIEW, and Android clipboard.

All functions fail gracefully outside Android so the same codebase runs on
both Android (Buildozer / python-for-android) and Desktop OSes.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
import stat
import threading
import zipfile
from typing import Callable, Optional

from .constants import ANDROID_DOWNLOAD_DIR, get_android_api_level, is_android

_FFMPEG_LOCK = threading.Lock()
_FFMPEG_READY_CACHE: Optional[tuple[str, str, dict[str, str], str]] = None


def _get_activity():
    from jnius import autoclass  # type: ignore

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    return PythonActivity.mActivity


def get_android_private_dir() -> str:
    """Return the app-private writable directory on Android."""
    if not is_android():
        return ""
    try:
        activity = _get_activity()
        if activity is not None:
            path = str(activity.getFilesDir().getAbsolutePath())
            if path:
                return path
    except Exception:
        pass
    env_dir = os.environ.get("ANDROID_PRIVATE") or os.environ.get("ANDROID_ARGUMENT")
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    return ""


def get_android_cache_dir() -> str:
    """Return the app-private cache directory for temporary streams before merging."""
    if not is_android():
        return ""
    try:
        activity = _get_activity()
        if activity is not None:
            return str(activity.getCacheDir().getAbsolutePath())
    except Exception:
        pass
    priv = get_android_private_dir()
    return os.path.join(priv, "cache") if priv else ""


def get_android_native_lib_dir() -> str:
    """Return nativeLibraryDir (the W^X-compliant location for .so executables on API 29+)."""
    if not is_android():
        return ""
    try:
        activity = _get_activity()
        if activity is not None:
            return str(activity.getApplicationInfo().nativeLibraryDir)
    except Exception:
        pass
    try:
        from jnius import autoclass  # type: ignore

        PythonService = autoclass("org.kivy.android.PythonService")
        if PythonService.mService is not None:
            return str(PythonService.mService.getApplicationInfo().nativeLibraryDir)
    except Exception:
        pass
    return ""


def extract_zip_preserving_symlinks(zip_path: str, dest_dir: str) -> int:
    """Extract a zip archive while recreating Unix symlinks and file modes safely.

    Required for youtubedl-android's libffmpeg.zip.so, which contains 55+ versioned
    soname symlinks (e.g., libavformat.so -> libavformat.so.61.7.100) that Python's
    standard zipfile.extractall() would otherwise write as plain text files.

    Returns the number of extracted files/symlinks.
    """
    os.makedirs(dest_dir, exist_ok=True)
    real_dest = os.path.realpath(dest_dir)
    count = 0
    symlinks: list[tuple[str, str]] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename
            if not name or name.startswith("/") or ".." in name.replace("\\", "/").split("/"):
                continue

            target_path = os.path.join(real_dest, name)
            # Ensure resolved parent stays inside dest_dir (Zip Slip protection)
            norm_target = os.path.normpath(target_path)
            if not (norm_target == real_dest or norm_target.startswith(real_dest + os.sep)):
                continue

            if info.is_dir():
                os.makedirs(norm_target, exist_ok=True)
                continue

            os.makedirs(os.path.dirname(norm_target), exist_ok=True)
            unix_mode = info.external_attr >> 16

            if stat.S_ISLNK(unix_mode):
                link_target = zf.read(info).decode("utf-8", errors="ignore").strip()
                symlinks.append((norm_target, link_target))
                continue

            if os.path.lexists(norm_target):
                os.unlink(norm_target)

            with zf.open(info, "r") as src, open(norm_target, "wb") as dst:
                shutil.copyfileobj(src, dst, length=64 * 1024)

            if unix_mode:
                try:
                    os.chmod(norm_target, unix_mode & 0o777)
                except OSError:
                    pass
            count += 1

        # Create symlinks after regular files are in place
        for link_path, link_target in symlinks:
            if not link_target or link_target.startswith("/"):
                continue
            if os.path.lexists(link_path):
                os.unlink(link_path)
            try:
                os.symlink(link_target, link_path)
                count += 1
            except OSError:
                # Fallback if filesystem forbids symlinks: copy relative target if present
                rel_src = os.path.normpath(os.path.join(os.path.dirname(link_path), link_target))
                if os.path.isfile(rel_src) and rel_src.startswith(real_dest + os.sep):
                    shutil.copy2(rel_src, link_path)
                    count += 1

    return count


def _build_ld_env(lib_dirs: list[str]) -> dict[str, str]:
    """Return a clean copy of os.environ with lib_dirs prepended to LD_LIBRARY_PATH.

    IMPORTANT: Never mutate global os.environ LD_LIBRARY_PATH inside the Python
    process, because FFmpeg's usr/lib contains libffi.so/libz.so/libssl.so which
    can collide with Python/Kivy's own native libs.
    """
    env = os.environ.copy()
    clean_dirs = [d for d in lib_dirs if d and os.path.isdir(d)]
    existing = env.get("LD_LIBRARY_PATH", "")
    if existing:
        clean_dirs.extend(p for p in existing.split(":") if p and p not in clean_dirs)
    if clean_dirs:
        env["LD_LIBRARY_PATH"] = ":".join(clean_dirs)
    return env


def ensure_android_ffmpeg_ready(force: bool = False) -> tuple[str, str, dict[str, str], str]:
    """Extract bundled FFmpeg shared libraries (if needed) and return execution metadata.

    Returns (ffmpeg_path, ffprobe_path, subprocess_env, diagnostic_note).
    """
    global _FFMPEG_READY_CACHE
    if not is_android():
        return "", "", os.environ.copy(), ""

    with _FFMPEG_LOCK:
        if _FFMPEG_READY_CACHE is not None and not force:
            return _FFMPEG_READY_CACHE

        lib_dir = get_android_native_lib_dir()
        priv_dir = get_android_private_dir()
        ffmpeg_path = ""
        ffprobe_path = ""
        extra_lib_dirs: list[str] = []
        note = ""

        # 1. Locate libffmpeg.so / libffprobe.so inside nativeLibraryDir
        if lib_dir:
            for cand in ("libffmpeg.so", "ffmpeg"):
                p = os.path.join(lib_dir, cand)
                if os.path.isfile(p):
                    ffmpeg_path = p
                    break
            for cand in ("libffprobe.so", "ffprobe"):
                p = os.path.join(lib_dir, cand)
                if os.path.isfile(p):
                    ffprobe_path = p
                    break

            # 2. Extract libffmpeg.zip.so (contains libavcodec.so.61, libavformat.so.61, etc. + symlinks)
            zip_so = os.path.join(lib_dir, "libffmpeg.zip.so")
            if os.path.isfile(zip_so) and priv_dir:
                extract_root = os.path.join(priv_dir, "ffmpeg_libs")
                usr_lib = os.path.join(extract_root, "usr", "lib")
                st = os.stat(zip_so)
                marker = os.path.join(extract_root, f".extracted_{st.st_size}_{int(st.st_mtime)}")

                if force or not (os.path.isfile(marker) and os.path.isdir(usr_lib)):
                    try:
                        if os.path.isdir(extract_root):
                            shutil.rmtree(extract_root, ignore_errors=True)
                        n_items = extract_zip_preserving_symlinks(zip_so, extract_root)
                        with open(marker, "w", encoding="utf-8") as mf:
                            mf.write(str(n_items))
                        note = f"Extracted {n_items} FFmpeg runtime libs/symlinks from libffmpeg.zip.so."
                    except Exception as exc:
                        note = f"Failed to extract libffmpeg.zip.so: {exc}"
                else:
                    note = "Using cached extracted FFmpeg runtime libraries."

                if os.path.isdir(usr_lib):
                    extra_lib_dirs.append(usr_lib)
            elif ffmpeg_path and not os.path.isfile(zip_so):
                note = f"Using FFmpeg at {ffmpeg_path} (no libffmpeg.zip.so archive found)."

            extra_lib_dirs.append(lib_dir)

        # 3. Fallback to Termux FFmpeg if bundled libffmpeg.so is absent
        if not ffmpeg_path:
            termux_ff = "/data/data/com.termux/files/usr/bin/ffmpeg"
            if os.path.isfile(termux_ff) and os.access(termux_ff, os.X_OK):
                ffmpeg_path = termux_ff
                extra_lib_dirs.append("/data/data/com.termux/files/usr/lib")
                note = "Using Termux FFmpeg installation."
                termux_fp = "/data/data/com.termux/files/usr/bin/ffprobe"
                if os.path.isfile(termux_fp) and os.access(termux_fp, os.X_OK):
                    ffprobe_path = termux_fp
            elif not note:
                note = f"libffmpeg.so not found in nativeLibraryDir ({lib_dir or 'unavailable'})."

        env = _build_ld_env(extra_lib_dirs)
        _FFMPEG_READY_CACHE = (ffmpeg_path, ffprobe_path, env, note)
        return _FFMPEG_READY_CACHE


def get_android_ffmpeg_env() -> dict[str, str]:
    """Return subprocess environment with LD_LIBRARY_PATH configured for Android FFmpeg."""
    if not is_android():
        return os.environ.copy()
    _ff, _fp, env, _note = ensure_android_ffmpeg_ready()
    return env


def discover_android_ffmpeg() -> Optional[str]:
    """Locate a runnable FFmpeg binary on Android respecting W^X SELinux rules."""
    if not is_android():
        return None
    ffmpeg_path, _fp, _env, _note = ensure_android_ffmpeg_ready()
    return ffmpeg_path or None


def discover_android_ffprobe() -> Optional[str]:
    if not is_android():
        return None
    _ff, ffprobe_path, _env, _note = ensure_android_ffmpeg_ready()
    return ffprobe_path or None


def discover_android_qjs() -> Optional[str]:
    """Locate QuickJS (libqjs.so / qjs) bundled in nativeLibraryDir or Termux."""
    if not is_android():
        return None
    lib_dir = get_android_native_lib_dir()
    candidates: list[str] = []
    if lib_dir:
        candidates.append(os.path.join(lib_dir, "libqjs.so"))
        candidates.append(os.path.join(lib_dir, "qjs"))
    candidates.extend([
        "/data/data/com.termux/files/usr/bin/qjs",
        "/system/bin/qjs",
    ])
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def get_android_clipboard() -> str:
    if not is_android():
        return ""
    try:
        from jnius import autoclass  # type: ignore

        Context = autoclass("android.content.Context")
        activity = _get_activity()
        cm = activity.getSystemService(Context.CLIPBOARD_SERVICE)
        if cm and cm.hasPrimaryClip():
            clip = cm.getPrimaryClip()
            if clip and clip.getItemCount() > 0:
                text = clip.getItemAt(0).coerceToText(activity)
                return str(text).strip() if text else ""
    except Exception:
        pass
    return ""


def get_required_storage_permissions() -> list[str]:
    """Return runtime permissions appropriate for the device's Android API level."""
    if not is_android():
        return []
    api = get_android_api_level()
    if api >= 33:  # Android 13+
        return [
            "android.permission.READ_MEDIA_VIDEO",
            "android.permission.READ_MEDIA_AUDIO",
            "android.permission.POST_NOTIFICATIONS",
        ]
    if api >= 29:  # Android 10-12: MediaStore.Downloads needs no WRITE permission for own files
        return ["android.permission.READ_EXTERNAL_STORAGE"]
    # Android 9 and below
    return [
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
    ]


def has_storage_permission() -> bool:
    if not is_android():
        return True
    api = get_android_api_level()
    if api >= 29:
        return True
    try:
        from android.permissions import Permission, check_permission  # type: ignore

        return bool(check_permission(Permission.WRITE_EXTERNAL_STORAGE))
    except Exception:
        return False


def request_storage_permissions(callback: Optional[Callable[[bool, list[str]], None]] = None) -> None:
    """Request runtime permissions asynchronously via android.permissions."""
    if not is_android():
        if callback:
            callback(True, [])
        return
    try:
        from android.permissions import request_permissions  # type: ignore

        perms = get_required_storage_permissions()

        def _on_result(permissions, grant_results):
            denied = [p for p, ok in zip(permissions, grant_results) if not ok]
            if callback:
                callback(len(denied) == 0, denied)

        request_permissions(perms, _on_result)
    except Exception:
        if callback:
            callback(False, get_required_storage_permissions())


def save_file_to_mediastore_downloads(
    src_path: str,
    display_name: str,
    mime_type: Optional[str] = None,
    subdir: str = "",
) -> tuple[str, str]:
    """Copy a local temp file into Android's public Downloads folder via MediaStore (API 29+).

    Returns (human_readable_path, content_uri_string).
    """
    if not is_android():
        raise RuntimeError("MediaStore is only available on Android.")

    api = get_android_api_level()
    if api < 29:
        target_dir = os.path.join(ANDROID_DOWNLOAD_DIR, subdir) if subdir else ANDROID_DOWNLOAD_DIR
        os.makedirs(target_dir, exist_ok=True)
        dest = os.path.join(target_dir, display_name)
        shutil.copy2(src_path, dest)
        scan_media_file(dest)
        return dest, f"file://{dest}"

    from jnius import autoclass  # type: ignore

    ContentValues = autoclass("android.content.ContentValues")
    MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
    MediaStoreColumns = autoclass("android.provider.MediaStore$MediaColumns")
    Environment = autoclass("android.os.Environment")
    FileInputStream = autoclass("java.io.FileInputStream")

    guessed_mime = mime_type or mimetypes.guess_type(display_name)[0] or "application/octet-stream"
    rel_path = Environment.DIRECTORY_DOWNLOADS
    if subdir:
        rel_path = f"{Environment.DIRECTORY_DOWNLOADS}/{subdir.strip('/')}"

    values = ContentValues()
    values.put(MediaStoreColumns.DISPLAY_NAME, display_name)
    values.put(MediaStoreColumns.MIME_TYPE, guessed_mime)
    values.put(MediaStoreColumns.RELATIVE_PATH, rel_path)
    values.put(MediaStoreColumns.IS_PENDING, 1)

    activity = _get_activity()
    resolver = activity.getContentResolver()
    uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise PermissionError("MediaStore refused to create entry in Downloads folder.")

    out_stream = None
    in_stream = None
    try:
        out_stream = resolver.openOutputStream(uri)
        if out_stream is None:
            raise PermissionError("Could not open MediaStore output stream.")
        in_stream = FileInputStream(src_path)
        buf = bytearray(64 * 1024)
        while True:
            read_count = in_stream.read(buf)
            if read_count <= 0:
                break
            out_stream.write(buf, 0, read_count)
        out_stream.flush()
    except Exception:
        try:
            resolver.delete(uri, None, None)
        except Exception:
            pass
        raise
    finally:
        if in_stream is not None:
            try:
                in_stream.close()
            except Exception:
                pass
        if out_stream is not None:
            try:
                out_stream.close()
            except Exception:
                pass

    update_values = ContentValues()
    update_values.put(MediaStoreColumns.IS_PENDING, 0)
    resolver.update(uri, update_values, None, None)

    human_path = os.path.join(ANDROID_DOWNLOAD_DIR, subdir, display_name) if subdir else os.path.join(ANDROID_DOWNLOAD_DIR, display_name)
    return human_path, str(uri.toString())


def save_file_to_saf_tree(src_path: str, tree_uri_str: str, display_name: str, mime_type: Optional[str] = None) -> tuple[str, str]:
    """Copy a file into a user-selected Storage Access Framework (SAF) directory URI."""
    from jnius import autoclass  # type: ignore

    Uri = autoclass("android.net.Uri")
    DocumentsContract = autoclass("android.provider.DocumentsContract")
    FileInputStream = autoclass("java.io.FileInputStream")

    guessed_mime = mime_type or mimetypes.guess_type(display_name)[0] or "application/octet-stream"
    activity = _get_activity()
    resolver = activity.getContentResolver()
    tree_uri = Uri.parse(tree_uri_str)
    doc_id = DocumentsContract.getTreeDocumentId(tree_uri)
    parent_uri = DocumentsContract.buildDocumentUriUsingTree(tree_uri, doc_id)

    created_uri = DocumentsContract.createDocument(resolver, parent_uri, guessed_mime, display_name)
    if created_uri is None:
        raise PermissionError("Failed to create file in selected SAF folder.")

    out_stream = None
    in_stream = None
    try:
        out_stream = resolver.openOutputStream(created_uri)
        in_stream = FileInputStream(src_path)
        buf = bytearray(64 * 1024)
        while True:
            read_count = in_stream.read(buf)
            if read_count <= 0:
                break
            out_stream.write(buf, 0, read_count)
        out_stream.flush()
    finally:
        if in_stream is not None:
            try:
                in_stream.close()
            except Exception:
                pass
        if out_stream is not None:
            try:
                out_stream.close()
            except Exception:
                pass

    return display_name, str(created_uri.toString())


_SAF_REQUEST_CODE = 42077


def launch_saf_folder_picker(on_selected: Callable[[str], None]) -> bool:
    """Open Android's system SAF directory picker (ACTION_OPEN_DOCUMENT_TREE)."""
    if not is_android():
        return False
    try:
        from android import activity as android_activity  # type: ignore
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
        intent.addFlags(
            Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
        )

        def _on_result(request_code, result_code, data):
            if request_code != _SAF_REQUEST_CODE:
                return
            try:
                android_activity.unbind(on_activity_result=_on_result)
            except Exception:
                pass
            if result_code == -1 and data is not None:
                uri = data.getData()
                if uri is not None:
                    flags = data.getFlags() & (
                        Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    )
                    try:
                        _get_activity().getContentResolver().takePersistableUriPermission(uri, flags)
                    except Exception:
                        pass
                    on_selected(str(uri.toString()))

        android_activity.bind(on_activity_result=_on_result)
        _get_activity().startActivityForResult(intent, _SAF_REQUEST_CODE)
        return True
    except Exception:
        return False


_COOKIES_REQUEST_CODE = 42078


def launch_cookies_file_picker(on_done: Callable[[str, str], None]) -> bool:
    """Open Android's document picker to import a cookies.txt file.

    The picked file is read through the ContentResolver and copied into
    app-private storage (files/cookies.txt) after Netscape-format
    validation, so yt-dlp can use it by path. on_done(path, error) is
    called with exactly one of the two non-empty.
    """
    if not is_android():
        return False
    try:
        from android import activity as android_activity  # type: ignore
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("*/*")
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)

        def _on_result(request_code, result_code, data):
            if request_code != _COOKIES_REQUEST_CODE:
                return
            try:
                android_activity.unbind(on_activity_result=_on_result)
            except Exception:
                pass
            if result_code != -1 or data is None or data.getData() is None:
                on_done("", "Cookies import cancelled.")
                return
            try:
                uri = data.getData()
                resolver = _get_activity().getContentResolver()
                in_stream = resolver.openInputStream(uri)
                if in_stream is None:
                    on_done("", "Could not open the selected file.")
                    return
                chunks = []
                total = 0
                max_bytes = 5 * 1024 * 1024
                buf = bytearray(64 * 1024)
                try:
                    while True:
                        read_count = in_stream.read(buf)
                        if read_count <= 0:
                            break
                        total += read_count
                        if total > max_bytes:
                            on_done("", "Selected file is too large to be a cookies.txt export (max 5 MB).")
                            return
                        chunks.append(bytes(buf[:read_count]))
                finally:
                    in_stream.close()
                from .cookies import import_cookies_bytes

                dest_dir = get_android_private_dir()
                if not dest_dir:
                    on_done("", "App-private storage is unavailable.")
                    return
                path = import_cookies_bytes(b"".join(chunks), dest_dir)
                on_done(path, "")
            except Exception as exc:
                on_done("", str(exc))

        android_activity.bind(on_activity_result=_on_result)
        _get_activity().startActivityForResult(intent, _COOKIES_REQUEST_CODE)
        return True
    except Exception:
        return False


def scan_media_file(path: str) -> None:
    """Notify Android's MediaScanner so legacy-copied files appear in Gallery/Files apps."""
    if not is_android():
        return
    try:
        from jnius import autoclass  # type: ignore

        MediaScannerConnection = autoclass("android.media.MediaScannerConnection")
        MediaScannerConnection.scanFile(_get_activity(), [path], None, None)
    except Exception:
        pass


def open_file_android(path: str, content_uri: str = "", mime_type: Optional[str] = None) -> tuple[bool, str]:
    """Open a downloaded file on Android using MediaStore/SAF URI or FileProvider."""
    if not is_android():
        return False, "Not running on Android."
    try:
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        File = autoclass("java.io.File")

        activity = _get_activity()
        guessed_mime = mime_type or mimetypes.guess_type(path)[0] or "*/*"

        if content_uri and content_uri.startswith("content://"):
            uri = Uri.parse(content_uri)
        else:
            FileProvider = autoclass("androidx.core.content.FileProvider")
            authority = f"{activity.getPackageName()}.fileprovider"
            uri = FileProvider.getUriForFile(activity, authority, File(path))

        intent = Intent(Intent.ACTION_VIEW)
        intent.setDataAndType(uri, guessed_mime)
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK)
        activity.startActivity(intent)
        return True, ""
    except Exception as exc:
        return False, f"Could not open file on Android: {exc}"


def open_downloads_app_android() -> tuple[bool, str]:
    """Open the system Downloads viewer on Android."""
    if not is_android():
        return False, "Not running on Android."
    try:
        from jnius import autoclass  # type: ignore

        DownloadManager = autoclass("android.app.DownloadManager")
        Intent = autoclass("android.content.Intent")
        intent = Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        _get_activity().startActivity(intent)
        return True, ""
    except Exception as exc:
        return False, f"Could not open Downloads app: {exc}"
