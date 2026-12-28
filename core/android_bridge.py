"""Android platform bridge using pyjnius & android.permissions.

All functions fail gracefully outside Android so the same codebase runs on
both Android (Buildozer / python-for-android / Chaquopy) and Desktop OSes.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
from typing import Callable, Optional

from .constants import ANDROID_DOWNLOAD_DIR, get_android_api_level, is_android


def _get_activity():
    from jnius import autoclass  # type: ignore

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    return PythonActivity.mActivity


def get_android_private_dir() -> str:
    """Return the app-private writable directory on Android."""
    if not is_android():
        return ""
    env_dir = os.environ.get("ANDROID_PRIVATE") or os.environ.get("ANDROID_ARGUMENT")
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    try:
        activity = _get_activity()
        return str(activity.getFilesDir().getAbsolutePath())
    except Exception:
        return ""


def get_android_cache_dir() -> str:
    """Return the app-private cache directory for temporary streams before merging."""
    if not is_android():
        return ""
    try:
        activity = _get_activity()
        return str(activity.getCacheDir().getAbsolutePath())
    except Exception:
        priv = get_android_private_dir()
        return os.path.join(priv, "cache") if priv else ""


def get_android_native_lib_dir() -> str:
    """Return nativeLibraryDir (the W^X-compliant location for libffmpeg.so on API 29+)."""
    if not is_android():
        return ""
    try:
        activity = _get_activity()
        return str(activity.getApplicationInfo().nativeLibraryDir)
    except Exception:
        return ""


def discover_android_ffmpeg() -> Optional[str]:
    """Locate a runnable FFmpeg binary on Android respecting W^X SELinux rules."""
    if not is_android():
        return None

    candidates: list[str] = []
    lib_dir = get_android_native_lib_dir()
    if lib_dir:
        # Recommended: package FFmpeg binary as libffmpeg.so inside jniLibs/<abi>/
        # with android:extractNativeLibs="true". Android extracts it with +x here.
        candidates.append(os.path.join(lib_dir, "libffmpeg.so"))
        candidates.append(os.path.join(lib_dir, "ffmpeg"))

    # Optional Termux or system locations (may be blocked by SELinux on some devices)
    candidates.extend([
        "/data/data/com.termux/files/usr/bin/ffmpeg",
        "/system/bin/ffmpeg",
    ])

    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def discover_android_ffprobe() -> Optional[str]:
    if not is_android():
        return None
    lib_dir = get_android_native_lib_dir()
    candidates = []
    if lib_dir:
        candidates.append(os.path.join(lib_dir, "libffprobe.so"))
        candidates.append(os.path.join(lib_dir, "ffprobe"))
    candidates.append("/data/data/com.termux/files/usr/bin/ffprobe")
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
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
    # On Android 10+ (API 29+), writing new files to MediaStore.Downloads works without
    # runtime storage permissions!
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
        # Android 9 and below: direct file copy to /storage/emulated/0/Download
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
            if result_code == -1 and data is not None:  # Activity.RESULT_OK == -1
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
