"""Lightweight background IO executor and UI-thread dispatcher.

Serves as the Python/Kivy equivalent of Kotlin Coroutines (Dispatchers.IO / Dispatchers.Main),
ensuring all network, yt-dlp, FFmpeg, zip extraction, and filesystem operations run strictly
off the main UI thread with safe pyjnius thread detachment on Android.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Optional

from .constants import is_android

_IO_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="uytdl_io")


def detach_android_jni_thread() -> None:
    """Release pyjnius JNI thread attachment on worker threads to avoid ART ref leaks/stalls."""
    if not is_android():
        return
    try:
        import jnius  # type: ignore

        if hasattr(jnius, "detach"):
            jnius.detach()
    except Exception:
        pass


def submit_io(
    fn: Callable[[], Any],
    on_success: Optional[Callable[[Any], None]] = None,
    on_error: Optional[Callable[[BaseException], None]] = None,
) -> Future:
    """Run fn on the shared IO thread pool and optionally dispatch callbacks on the UI thread."""

    def _runner() -> Any:
        try:
            result = fn()
        except BaseException as exc:
            if on_error is not None:
                run_on_ui(on_error, exc)
            raise
        else:
            if on_success is not None:
                run_on_ui(on_success, result)
            return result
        finally:
            detach_android_jni_thread()

    return _IO_EXECUTOR.submit(_runner)


def run_on_ui(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Dispatch a callable onto Kivy's main UI thread (or run inline when headless)."""
    try:
        from kivy.clock import Clock

        Clock.schedule_once(lambda _dt: fn(*args, **kwargs), 0)
    except Exception:
        fn(*args, **kwargs)


def shutdown_io() -> None:
    """Cleanly stop queued background IO tasks on app exit."""
    try:
        _IO_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
