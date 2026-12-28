"""Real yt-dlp + FFmpeg download, merge, audio conversion, pause/resume & cancel engine."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

from .constants import SUPPORTED_AUDIO_OUTPUT_FORMATS
from .dependency_manager import find_ffmpeg
from .errors import (
    DownloadCancelledError,
    DownloadPausedError,
    FFmpegError,
    MissingDependencyError,
    UnsupportedFormatError,
    classify_error,
)
from .extractor import build_common_ydl_opts, choose_output_container
from .models import (
    AppSettings,
    AudioFormat,
    DownloadMode,
    DownloadStatus,
    DownloadTask,
    VideoFormat,
)
from .storage import (
    ensure_storage_ready,
    finalize_to_downloads,
    get_temp_work_root,
    resolve_download_dir,
)
from .utils import sanitize_filename

ProgressCallback = Callable[[DownloadTask], None]


class TaskControl:
    """Thread-safe cancellation and pause signal for a single download task."""

    def __init__(self) -> None:
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self._lock = threading.Lock()
        self._active_proc: Optional[subprocess.Popen] = None

    def set_process(self, proc: Optional[subprocess.Popen]) -> None:
        with self._lock:
            self._active_proc = proc

    def _terminate_proc(self) -> None:
        with self._lock:
            proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def cancel(self) -> None:
        self.cancel_event.set()
        self._terminate_proc()

    def pause(self) -> None:
        self.pause_event.set()
        self._terminate_proc()

    def reset_for_resume(self) -> None:
        self.pause_event.clear()

    def check(self) -> None:
        if self.cancel_event.is_set():
            raise DownloadCancelledError()
        if self.pause_event.is_set():
            raise DownloadPausedError()


def _find_downloaded_file(directory: str, prefix: str) -> Optional[str]:
    pattern = os.path.join(directory, f"{prefix}.*")
    candidates = [
        p
        for p in glob.glob(pattern)
        if os.path.isfile(p)
        and not p.endswith((".part", ".ytdl", ".temp", ".f", ".aria2"))
        and not re.search(r"\.part-Frag\d+", p)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return candidates[0]


def _run_ffmpeg(
    ffmpeg_path: str,
    args: list[str],
    control: TaskControl,
    duration_sec: Optional[float] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> None:
    """Execute FFmpeg with real-time progress parsing, cancellation, and clean errors."""
    if not ffmpeg_path:
        raise MissingDependencyError(
            "FFmpeg is not installed or could not be found. Merging and audio conversion require FFmpeg."
        )

    from .dependency_manager import get_ffmpeg_subprocess_env

    cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats", *args]
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "bufsize": 1,
        "env": get_ffmpeg_subprocess_env(),
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]

    proc = subprocess.Popen(cmd, **kwargs)
    control.set_process(proc)
    stderr_lines: list[str] = []

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line.strip())

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            control.check()
            line = raw_line.strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key == "out_time_us" and duration_sec and duration_sec > 0:
                try:
                    us = int(val)
                    pct = min(99.0, max(0.0, (us / 1_000_000.0) / duration_sec * 100.0))
                    if on_progress:
                        on_progress(pct, f"Processing... {pct:.0f}%")
                except ValueError:
                    pass
            elif key == "progress" and val == "end":
                if on_progress:
                    on_progress(100.0, "Finalizing output...")

        proc.wait()
        err_thread.join(timeout=3)
    except (DownloadCancelledError, DownloadPausedError):
        control._terminate_proc()
        err_thread.join(timeout=2)
        raise
    finally:
        control.set_process(None)

    if proc.returncode != 0:
        err_text = "\n".join(line for line in stderr_lines if line)[-400:]
        raise FFmpegError(
            f"FFmpeg failed (exit code {proc.returncode}). {err_text}" if err_text else f"FFmpeg failed with exit code {proc.returncode}.",
            err_text,
        )


def _download_single_stream(
    url: str,
    format_id: str,
    out_dir: str,
    file_prefix: str,
    control: TaskControl,
    cookies_file: str,
    ffmpeg_path: str,
    on_bytes: Callable[[int, Optional[int], Optional[float], Optional[float]], None],
) -> str:
    """Download one yt-dlp format ID into out_dir/<file_prefix>.<ext> with .part resume."""
    import yt_dlp

    # If the stream already completed before pause/retry, reuse it!
    existing = _find_downloaded_file(out_dir, file_prefix)
    if existing and os.path.getsize(existing) > 0:
        size = os.path.getsize(existing)
        on_bytes(size, size, None, 0.0)
        return existing

    outtmpl = os.path.join(out_dir, f"{file_prefix}.%(ext)s")
    last_emit = 0.0

    def _hook(d: dict) -> None:
        nonlocal last_emit
        control.check()
        status = d.get("status")
        if status == "downloading":
            now = time.monotonic()
            downloaded = int(d.get("downloaded_bytes") or 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            total_int = int(total) if total else None
            speed = float(d["speed"]) if d.get("speed") is not None else None
            eta = float(d["eta"]) if d.get("eta") is not None else None
            if now - last_emit >= 0.08 or (total_int and downloaded >= total_int):
                last_emit = now
                on_bytes(downloaded, total_int, speed, eta)
        elif status == "finished":
            total = d.get("total_bytes") or d.get("downloaded_bytes") or 0
            on_bytes(int(total), int(total) if total else None, None, 0.0)

    opts = build_common_ydl_opts(cookies_file=cookies_file, ffmpeg_path=ffmpeg_path)
    opts.update({
        "format": format_id,
        "outtmpl": outtmpl,
        "continuedl": True,
        "nopart": False,
        "overwrites": False,
        "progress_hooks": [_hook],
    })

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    control.check()
    result = _find_downloaded_file(out_dir, file_prefix)
    if not result:
        raise UnsupportedFormatError(
            f"Stream '{format_id}' finished without producing an output file."
        )
    return result


def _convert_audio_ffmpeg(
    ffmpeg_path: str,
    src_path: str,
    dest_path: str,
    output_format: str,
    quality: str,
    task: DownloadTask,
    control: TaskControl,
    on_progress: Callable[[float, str], None],
) -> None:
    """Convert downloaded audio stream to MP3, M4A, AAC, WAV, or OPUS using FFmpeg."""
    fmt = output_format.lower().lstrip(".")
    if fmt not in SUPPORTED_AUDIO_OUTPUT_FORMATS:
        raise UnsupportedFormatError(f"Unsupported audio output format: {fmt.upper()}")

    ext_low = os.path.splitext(src_path)[1].lower().lstrip(".")
    q = (quality or "best").lower()
    is_bitrate = q.isdigit()

    args: list[str] = ["-i", src_path, "-vn"]

    # Stream-copy when source already matches target container & user asked for 'best'
    if fmt == "mp3":
        args.extend(["-c:a", "libmp3lame"])
        if is_bitrate:
            args.extend(["-b:a", f"{q}k"])
        else:
            args.extend(["-q:a", "0"])  # Highest LAME VBR quality (~245 kbps)
        args.extend(["-id3v2_version", "3"])
    elif fmt == "m4a":
        if ext_low == "m4a" and not is_bitrate:
            args.extend(["-c:a", "copy", "-movflags", "+faststart"])
        else:
            args.extend(["-c:a", "aac", "-movflags", "+faststart"])
            if is_bitrate:
                args.extend(["-b:a", f"{q}k"])
            else:
                args.extend(["-b:a", "256k"])
    elif fmt == "aac":
        if ext_low == "aac" and not is_bitrate:
            args.extend(["-c:a", "copy"])
        else:
            args.extend(["-c:a", "aac"])
            if is_bitrate:
                args.extend(["-b:a", f"{q}k"])
            else:
                args.extend(["-b:a", "256k"])
        args.extend(["-f", "adts"])
    elif fmt == "wav":
        args.extend(["-c:a", "pcm_s16le", "-ar", "48000"])
    elif fmt == "opus":
        if ext_low in ("opus", "webm", "ogg") and not is_bitrate:
            args.extend(["-c:a", "copy"])
        else:
            args.extend(["-c:a", "libopus"])
            if is_bitrate:
                args.extend(["-b:a", f"{q}k"])
            else:
                args.extend(["-b:a", "192k"])

    # Embed basic metadata when supported by the container
    if task.embed_metadata and fmt in ("mp3", "m4a", "opus"):
        if task.title:
            args.extend(["-metadata", f"title={task.title}"])
        if task.channel:
            args.extend(["-metadata", f"artist={task.channel}"])
        if task.audio_language:
            args.extend(["-metadata", f"comment=Language: {task.audio_language}"])

    args.append(dest_path)
    _run_ffmpeg(
        ffmpeg_path=ffmpeg_path,
        args=args,
        control=control,
        duration_sec=task.duration,
        on_progress=on_progress,
    )


def _embed_thumbnail_mutagen(audio_path: str, thumb_url: str, output_format: str) -> None:
    """Best-effort cover art embedding for MP3 and M4A using requests + mutagen."""
    if not thumb_url:
        return
    fmt = output_format.lower()
    if fmt not in ("mp3", "m4a"):
        return
    try:
        import requests

        resp = requests.get(thumb_url, timeout=10)
        if resp.status_code != 200 or not resp.content:
            return
        img_bytes = resp.content
        mime = "image/jpeg"
        if img_bytes[:4] == b"\x89PNG":
            mime = "image/png"
        elif img_bytes[:4] == b"RIFF":
            # Convert WebP thumbnail to JPEG via Pillow for player compatibility
            try:
                from io import BytesIO
                from PIL import Image

                buf = BytesIO()
                Image.open(BytesIO(img_bytes)).convert("RGB").save(buf, format="JPEG", quality=90)
                img_bytes = buf.getvalue()
                mime = "image/jpeg"
            except Exception:
                return

        if fmt == "mp3":
            from mutagen.id3 import APIC, ID3, error as ID3Error

            try:
                tags = ID3(audio_path)
            except ID3Error:
                tags = ID3()
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=img_bytes))
            tags.save(audio_path, v2_version=3)
        elif fmt == "m4a":
            from mutagen.mp4 import MP4, MP4Cover

            mp4 = MP4(audio_path)
            img_fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
            mp4["covr"] = [MP4Cover(img_bytes, imageformat=img_fmt)]
            mp4.save()
    except Exception:
        # Cover art is non-critical; never fail a completed download for it
        pass


def _cleanup_dir(path: str) -> None:
    if path and os.path.isdir(path):
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass


def execute_download_task(
    task: DownloadTask,
    settings: AppSettings,
    control: TaskControl,
    on_update: ProgressCallback,
    video_format_obj: Optional[VideoFormat] = None,
    audio_format_obj: Optional[AudioFormat] = None,
    estimated_total_bytes: Optional[int] = None,
) -> DownloadTask:
    """Run a complete download workflow (video+audio merge, video-only, or audio-only)."""
    def emit(
        status: Optional[DownloadStatus] = None,
        progress: Optional[float] = None,
        speed: Optional[float] = None,
        eta: Optional[float] = None,
        message: Optional[str] = None,
        downloaded: Optional[int] = None,
        total: Optional[int] = None,
    ) -> None:
        if status is not None:
            task.status = status
        if progress is not None:
            task.progress = max(0.0, min(100.0, progress))
        if speed is not None:
            task.speed_bps = speed
        elif status in (DownloadStatus.MERGING, DownloadStatus.CONVERTING, DownloadStatus.SAVING, DownloadStatus.PAUSED, DownloadStatus.COMPLETED):
            task.speed_bps = None
        if eta is not None:
            task.eta_seconds = eta
        elif status in (DownloadStatus.MERGING, DownloadStatus.CONVERTING, DownloadStatus.SAVING, DownloadStatus.PAUSED, DownloadStatus.COMPLETED):
            task.eta_seconds = None
        if message is not None:
            task.status_message = message
        if downloaded is not None:
            task.downloaded_bytes = downloaded
        if total is not None:
            task.total_bytes = total
        on_update(task)

    target_dir = resolve_download_dir(task.output_dir or settings.download_dir)
    task.output_dir = target_dir
    ffmpeg_path = find_ffmpeg()

    # Reuse temp_dir when resuming a paused download!
    if not task.temp_dir:
        task.temp_dir = os.path.join(get_temp_work_root(), f"task_{task.task_id}")
    os.makedirs(task.temp_dir, exist_ok=True)

    keep_temp = False
    try:
        control.check()
        emit(status=DownloadStatus.PREPARING, progress=0.0, message="Checking storage & dependencies...")

        # Check storage permissions & disk space before downloading
        ensure_storage_ready(
            target_dir,
            required_bytes=estimated_total_bytes,
            saf_tree_uri=settings.saf_tree_uri,
        )

        # Require FFmpeg when merging separate streams or converting audio formats
        if task.mode == DownloadMode.VIDEO_MERGE and not ffmpeg_path:
            raise MissingDependencyError(
                "FFmpeg is required to merge video and audio streams. Install FFmpeg and retry."
            )
        if task.mode == DownloadMode.AUDIO_ONLY and not ffmpeg_path:
            target_fmt = (task.audio_output_format or "mp3").lower()
            if target_fmt in ("mp3", "wav", "aac", "opus", "m4a"):
                # Allow raw stream download only if formats already match & no conversion needed;
                # otherwise clearly report missing FFmpeg.
                raise MissingDependencyError(
                    f"FFmpeg is required to convert and save audio as {target_fmt.upper()}. Install FFmpeg and retry."
                )

        # Build clean base output filename stem
        if task.mode == DownloadMode.AUDIO_ONLY:
            lang_suffix = f" [{task.audio_language}]" if task.audio_language else ""
            stem = sanitize_filename(f"{task.title}{lang_suffix}")
        else:
            res_tag = ""
            if video_format_obj and video_format_obj.resolution_label:
                res_tag = f" [{video_format_obj.resolution_label}]"
            elif task.video_format_label:
                short_res = task.video_format_label.split("•")[0].strip()
                res_tag = f" [{short_res}]"
            lang_suffix = f" [{task.audio_language}]" if (task.mode == DownloadMode.VIDEO_MERGE and task.audio_language) else ""
            stem = sanitize_filename(f"{task.title}{res_tag}{lang_suffix}")

        control.check()

        # ================= MODE 1: VIDEO + AUDIO MERGE =================
        if task.mode == DownloadMode.VIDEO_MERGE:
            if not task.video_format_id or not task.audio_format_id:
                raise UnsupportedFormatError("Both a video stream and an audio stream must be selected.")

            decision = choose_output_container(
                video_format_obj,
                audio_format_obj,
                prefer_mp4=settings.prefer_mp4_compatible,
            )
            out_container = (task.container_hint or decision.container or "mkv").lower()

            # Check resume support hint
            is_frag = bool(
                (video_format_obj and video_format_obj.is_hls_or_dash)
                or (audio_format_obj and audio_format_obj.is_hls_or_dash)
            )
            task.resume_supported = not is_frag

            # Step 1: Download video stream (0% -> 65%)
            emit(
                status=DownloadStatus.DOWNLOADING_VIDEO,
                progress=task.progress if task.progress < 65 else 0.0,
                message="Downloading video stream...",
            )

            def _on_video_bytes(dl: int, tot: Optional[int], spd: Optional[float], eta: Optional[float]) -> None:
                pct = (dl / tot * 65.0) if (tot and tot > 0) else min(60.0, task.progress)
                emit(
                    status=DownloadStatus.DOWNLOADING_VIDEO,
                    progress=pct,
                    speed=spd,
                    eta=eta,
                    downloaded=dl,
                    total=tot,
                    message=f"Downloading video stream ({(dl / tot * 100):.0f}%)" if tot else "Downloading video stream...",
                )

            video_file = _download_single_stream(
                url=task.url,
                format_id=task.video_format_id,
                out_dir=task.temp_dir,
                file_prefix="video_stream",
                control=control,
                cookies_file=settings.use_cookies_file,
                ffmpeg_path=ffmpeg_path,
                on_bytes=_on_video_bytes,
            )

            control.check()

            # Step 2: Download audio stream (65% -> 88%)
            emit(
                status=DownloadStatus.DOWNLOADING_AUDIO,
                progress=65.0,
                message=f"Downloading audio stream ({task.audio_language or 'selected'})...",
            )

            def _on_audio_bytes(dl: int, tot: Optional[int], spd: Optional[float], eta: Optional[float]) -> None:
                pct = 65.0 + ((dl / tot * 23.0) if (tot and tot > 0) else 10.0)
                emit(
                    status=DownloadStatus.DOWNLOADING_AUDIO,
                    progress=pct,
                    speed=spd,
                    eta=eta,
                    downloaded=dl,
                    total=tot,
                    message=f"Downloading audio stream ({(dl / tot * 100):.0f}%)" if tot else "Downloading audio stream...",
                )

            audio_file = _download_single_stream(
                url=task.url,
                format_id=task.audio_format_id,
                out_dir=task.temp_dir,
                file_prefix="audio_stream",
                control=control,
                cookies_file=settings.use_cookies_file,
                ffmpeg_path=ffmpeg_path,
                on_bytes=_on_audio_bytes,
            )

            control.check()

            # Step 3: Merge with FFmpeg (88% -> 97%)
            merged_path = os.path.join(task.temp_dir, f"merged.{out_container}")
            merge_args: list[str] = [
                "-i", video_file,
                "-i", audio_file,
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
            ]
            if decision.audio_stream_copy or not decision.audio_reencode_codec:
                merge_args.extend(["-c:a", "copy"])
            else:
                merge_args.extend(["-c:a", decision.audio_reencode_codec, "-b:a", "192k"])

            if out_container == "mp4":
                merge_args.extend(["-movflags", "+faststart"])
            merge_args.extend(["-shortest", merged_path])

            emit(
                status=DownloadStatus.MERGING,
                progress=88.0,
                message=f"Merging video & audio into {out_container.upper()} with FFmpeg...",
            )

            def _on_merge_progress(pct: float, msg: str) -> None:
                emit(
                    status=DownloadStatus.MERGING,
                    progress=88.0 + (pct / 100.0) * 9.0,
                    message=f"Merging with FFmpeg ({pct:.0f}%)",
                )

            _run_ffmpeg(
                ffmpeg_path=ffmpeg_path,
                args=merge_args,
                control=control,
                duration_sec=task.duration,
                on_progress=_on_merge_progress,
            )

            final_src = merged_path
            final_ext = out_container

        # ================= MODE 2: VIDEO-ONLY / PROGRESSIVE =================
        elif task.mode == DownloadMode.VIDEO_ONLY:
            if not task.video_format_id:
                raise UnsupportedFormatError("Please select a video resolution first.")
            task.resume_supported = not (video_format_obj and video_format_obj.is_hls_or_dash)
            emit(status=DownloadStatus.DOWNLOADING_VIDEO, progress=0.0, message="Downloading video stream...")

            def _on_vid_only(dl: int, tot: Optional[int], spd: Optional[float], eta: Optional[float]) -> None:
                pct = (dl / tot * 95.0) if (tot and tot > 0) else min(90.0, task.progress)
                emit(
                    status=DownloadStatus.DOWNLOADING_VIDEO,
                    progress=pct,
                    speed=spd,
                    eta=eta,
                    downloaded=dl,
                    total=tot,
                    message=f"Downloading video ({(dl / tot * 100):.0f}%)" if tot else "Downloading video...",
                )

            video_file = _download_single_stream(
                url=task.url,
                format_id=task.video_format_id,
                out_dir=task.temp_dir,
                file_prefix="video_stream",
                control=control,
                cookies_file=settings.use_cookies_file,
                ffmpeg_path=ffmpeg_path,
                on_bytes=_on_vid_only,
            )
            final_src = video_file
            final_ext = os.path.splitext(video_file)[1].lstrip(".").lower() or "mp4"

        # ================= MODE 3: AUDIO-ONLY + CONVERSION =================
        elif task.mode == DownloadMode.AUDIO_ONLY:
            target_fmt = (task.audio_output_format or "mp3").lower().lstrip(".")
            if target_fmt not in SUPPORTED_AUDIO_OUTPUT_FORMATS:
                raise UnsupportedFormatError(f"Unsupported audio format: {target_fmt.upper()}")
            fmt_id = task.audio_format_id or "bestaudio/best"
            task.resume_supported = not (audio_format_obj and audio_format_obj.is_hls_or_dash)

            emit(
                status=DownloadStatus.DOWNLOADING_AUDIO,
                progress=0.0,
                message=f"Downloading audio ({task.audio_language or 'best'})...",
            )

            def _on_audio_only(dl: int, tot: Optional[int], spd: Optional[float], eta: Optional[float]) -> None:
                pct = (dl / tot * 75.0) if (tot and tot > 0) else min(70.0, task.progress)
                emit(
                    status=DownloadStatus.DOWNLOADING_AUDIO,
                    progress=pct,
                    speed=spd,
                    eta=eta,
                    downloaded=dl,
                    total=tot,
                    message=f"Downloading audio ({(dl / tot * 100):.0f}%)" if tot else "Downloading audio...",
                )

            raw_audio = _download_single_stream(
                url=task.url,
                format_id=fmt_id,
                out_dir=task.temp_dir,
                file_prefix="audio_raw",
                control=control,
                cookies_file=settings.use_cookies_file,
                ffmpeg_path=ffmpeg_path,
                on_bytes=_on_audio_only,
            )

            control.check()
            converted_path = os.path.join(task.temp_dir, f"audio_out.{target_fmt}")
            emit(
                status=DownloadStatus.CONVERTING,
                progress=76.0,
                message=f"Converting audio to {target_fmt.upper()} with FFmpeg...",
            )

            def _on_conv_progress(pct: float, msg: str) -> None:
                emit(
                    status=DownloadStatus.CONVERTING,
                    progress=76.0 + (pct / 100.0) * 19.0,
                    message=f"Converting to {target_fmt.upper()} ({pct:.0f}%)",
                )

            _convert_audio_ffmpeg(
                ffmpeg_path=ffmpeg_path,
                src_path=raw_audio,
                dest_path=converted_path,
                output_format=target_fmt,
                quality=task.audio_quality,
                task=task,
                control=control,
                on_progress=_on_conv_progress,
            )

            if task.embed_thumbnail and target_fmt in ("mp3", "m4a"):
                emit(status=DownloadStatus.CONVERTING, progress=96.0, message="Embedding cover art...")
                _embed_thumbnail_mutagen(converted_path, task.thumbnail_url, target_fmt)

            final_src = converted_path
            final_ext = target_fmt

        else:
            raise UnsupportedFormatError(f"Unknown download mode: {task.mode}")

        # ================= FINALIZE INTO DOWNLOADS =================
        control.check()
        emit(status=DownloadStatus.SAVING, progress=97.5, message=f"Saving to {target_dir}...")
        final_size = os.path.getsize(final_src)
        display_path, uri = finalize_to_downloads(
            src_file=final_src,
            target_dir=target_dir,
            desired_stem=stem,
            ext=final_ext,
            saf_tree_uri=settings.saf_tree_uri,
        )
        task.output_path = display_path
        task.final_uri = uri
        task.file_size_final = final_size
        task.error_message = ""
        emit(
            status=DownloadStatus.COMPLETED,
            progress=100.0,
            message=f"Saved to {display_path}",
            downloaded=final_size,
            total=final_size,
        )
        return task

    except DownloadPausedError:
        keep_temp = True
        emit(
            status=DownloadStatus.PAUSED,
            message="Paused — tap Resume to continue from partial download.",
        )
        return task

    except DownloadCancelledError:
        task.error_message = ""
        emit(
            status=DownloadStatus.CANCELLED,
            message="Cancelled — temporary files removed.",
        )
        return task

    except Exception as exc:
        err = classify_error(exc)
        task.error_message = err.user_message
        keep_temp = settings.keep_temp_on_failure
        emit(
            status=DownloadStatus.FAILED,
            message=err.user_message,
        )
        return task

    finally:
        if not keep_temp:
            _cleanup_dir(task.temp_dir)
            task.temp_dir = ""
        from .async_ops import detach_android_jni_thread

        detach_android_jni_thread()
