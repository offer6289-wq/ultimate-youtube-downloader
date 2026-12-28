"""Background Download Manager with concurrency control, persistent history & settings."""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from .downloader import TaskControl, execute_download_task
from .models import (
    AppSettings,
    AudioFormat,
    DownloadMode,
    DownloadStatus,
    DownloadTask,
    HistoryEntry,
    VideoFormat,
)
from .storage import get_app_data_dir, resolve_download_dir

ListenerCallback = Callable[[], None]


class DownloadManager:
    """Thread-safe queue manager keeping the GUI 100% responsive during downloads."""

    def __init__(self, on_change: Optional[ListenerCallback] = None) -> None:
        self._lock = threading.RLock()
        self._data_dir = get_app_data_dir()
        self._settings_path = os.path.join(self._data_dir, "settings.json")
        self._history_path = os.path.join(self._data_dir, "history.json")

        self.settings: AppSettings = self._load_settings()
        self.history: list[HistoryEntry] = self._load_history()
        self.history_rev: int = 0
        self.tasks: dict[str, DownloadTask] = {}
        self.task_order: list[str] = []

        self._controls: dict[str, TaskControl] = {}
        self._format_meta: dict[str, tuple[Optional[VideoFormat], Optional[AudioFormat], Optional[int]]] = {}
        self._listeners: list[ListenerCallback] = []
        if on_change:
            self._listeners.append(on_change)

        self._last_notify = 0.0
        workers = max(1, min(4, int(self.settings.max_concurrent_downloads or 2)))
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ytdl")

    def add_listener(self, cb: ListenerCallback) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def remove_listener(self, cb: ListenerCallback) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def _notify(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_notify) < 0.22:
            return
        self._last_notify = now
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb()
            except Exception:
                pass

    # ---------------- Settings ----------------

    def _load_settings(self) -> AppSettings:
        if os.path.isfile(self._settings_path):
            try:
                with open(self._settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                s = AppSettings.from_dict(data)
                if not s.download_dir:
                    s.download_dir = resolve_download_dir()
                return s
            except Exception:
                pass
        s = AppSettings()
        s.download_dir = resolve_download_dir()
        return s

    def save_settings(self, settings: Optional[AppSettings] = None) -> None:
        with self._lock:
            if settings is not None:
                self.settings = settings
            if not self.settings.download_dir:
                self.settings.download_dir = resolve_download_dir()
            try:
                with open(self._settings_path, "w", encoding="utf-8") as f:
                    json.dump(self.settings.to_dict(), f, indent=2)
            except Exception:
                pass
        self._notify(force=True)

    # ---------------- History ----------------

    def _load_history(self) -> list[HistoryEntry]:
        if os.path.isfile(self._history_path):
            try:
                with open(self._history_path, "r", encoding="utf-8") as f:
                    items = json.load(f)
                if isinstance(items, list):
                    return [HistoryEntry.from_dict(item) for item in items if isinstance(item, dict)]
            except Exception:
                pass
        return []

    def _save_history(self) -> None:
        try:
            with open(self._history_path, "w", encoding="utf-8") as f:
                json.dump([h.to_dict() for h in self.history[:300]], f, indent=2)
        except Exception:
            pass

    def _record_history(self, task: DownloadTask) -> None:
        quality = (
            f"{task.audio_output_format.upper()} • {task.audio_quality}"
            if task.mode == DownloadMode.AUDIO_ONLY
            else (task.video_format_label or "Video")
        )
        entry = HistoryEntry(
            task_id=task.task_id,
            url=task.url,
            title=task.title,
            channel=task.channel,
            mode=task.mode.value,
            quality_summary=quality,
            audio_language=task.audio_language,
            output_path=task.output_path,
            final_uri=task.final_uri,
            file_size=task.file_size_final,
            status=task.status.value,
            completed_at=time.time(),
            thumbnail_url=task.thumbnail_url,
            error_message=task.error_message,
            duration=task.duration,
        )
        with self._lock:
            self.history = [h for h in self.history if h.task_id != task.task_id]
            self.history.insert(0, entry)
            self.history_rev += 1
            self._save_history()

    def remove_history_entry(self, task_id: str) -> None:
        with self._lock:
            self.history = [h for h in self.history if h.task_id != task_id]
            self.history_rev += 1
            self._save_history()
        self._notify(force=True)

    def clear_history(self) -> None:
        with self._lock:
            self.history = []
            self.history_rev += 1
            self._save_history()
        self._notify(force=True)

    # ---------------- Queue Control ----------------

    def enqueue(
        self,
        task: DownloadTask,
        video_format_obj: Optional[VideoFormat] = None,
        audio_format_obj: Optional[AudioFormat] = None,
        estimated_total_bytes: Optional[int] = None,
    ) -> DownloadTask:
        if not task.output_dir:
            task.output_dir = resolve_download_dir(self.settings.download_dir)

        control = TaskControl()
        with self._lock:
            self.tasks[task.task_id] = task
            if task.task_id not in self.task_order:
                self.task_order.insert(0, task.task_id)
            self._controls[task.task_id] = control
            self._format_meta[task.task_id] = (video_format_obj, audio_format_obj, estimated_total_bytes)

        self._submit(task, control, video_format_obj, audio_format_obj, estimated_total_bytes)
        self._notify(force=True)
        return task

    def _submit(
        self,
        task: DownloadTask,
        control: TaskControl,
        video_format_obj: Optional[VideoFormat],
        audio_format_obj: Optional[AudioFormat],
        estimated_total_bytes: Optional[int],
    ) -> None:
        def _on_progress(updated: DownloadTask) -> None:
            force = updated.status in (
                DownloadStatus.COMPLETED,
                DownloadStatus.FAILED,
                DownloadStatus.CANCELLED,
                DownloadStatus.PAUSED,
                DownloadStatus.MERGING,
                DownloadStatus.CONVERTING,
                DownloadStatus.SAVING,
            )
            self._notify(force=force)

        def _worker() -> None:
            result = execute_download_task(
                task=task,
                settings=self.settings,
                control=control,
                on_update=_on_progress,
                video_format_obj=video_format_obj,
                audio_format_obj=audio_format_obj,
                estimated_total_bytes=estimated_total_bytes,
            )
            if result.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED, DownloadStatus.CANCELLED):
                self._record_history(result)
            self._notify(force=True)

        self._executor.submit(_worker)

    def pause_task(self, task_id: str) -> None:
        with self._lock:
            ctrl = self._controls.get(task_id)
            task = self.tasks.get(task_id)
        if ctrl and task and task.is_active():
            ctrl.pause()
            self._notify(force=True)

    def resume_task(self, task_id: str) -> None:
        with self._lock:
            task = self.tasks.get(task_id)
            meta = self._format_meta.get(task_id, (None, None, None))
            if not task or task.status != DownloadStatus.PAUSED:
                return
            ctrl = TaskControl()
            self._controls[task_id] = ctrl
            task.status = DownloadStatus.QUEUED
            task.status_message = "Resuming download..."
        self._submit(task, ctrl, *meta)
        self._notify(force=True)

    def cancel_task(self, task_id: str) -> None:
        with self._lock:
            ctrl = self._controls.get(task_id)
            task = self.tasks.get(task_id)
        if not task:
            return
        if task.status == DownloadStatus.PAUSED:
            # Remove paused temp files immediately
            import shutil

            if task.temp_dir and os.path.isdir(task.temp_dir):
                shutil.rmtree(task.temp_dir, ignore_errors=True)
            task.temp_dir = ""
            task.status = DownloadStatus.CANCELLED
            task.status_message = "Cancelled — temporary files removed."
            self._record_history(task)
            self._notify(force=True)
            return
        if ctrl:
            ctrl.cancel()
        if task.status == DownloadStatus.QUEUED:
            task.status = DownloadStatus.CANCELLED
            task.status_message = "Cancelled."
            self._record_history(task)
        self._notify(force=True)

    def retry_task(self, task_id: str) -> None:
        with self._lock:
            task = self.tasks.get(task_id)
            meta = self._format_meta.get(task_id, (None, None, None))
            if not task or task.status not in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
                return
            task.retry_count += 1
            task.status = DownloadStatus.QUEUED
            task.progress = 0.0
            task.speed_bps = None
            task.eta_seconds = None
            task.error_message = ""
            task.status_message = "Retrying download..."
            ctrl = TaskControl()
            self._controls[task_id] = ctrl
        self._submit(task, ctrl, *meta)
        self._notify(force=True)

    def clear_finished_tasks(self) -> None:
        with self._lock:
            keep = []
            for tid in self.task_order:
                t = self.tasks.get(tid)
                if t and not t.is_terminal():
                    keep.append(tid)
                else:
                    self.tasks.pop(tid, None)
                    self._controls.pop(tid, None)
                    self._format_meta.pop(tid, None)
            self.task_order = keep
        self._notify(force=True)

    def get_ordered_tasks(self) -> list[DownloadTask]:
        with self._lock:
            return [self.tasks[tid] for tid in self.task_order if tid in self.tasks]

    def get_active_count(self) -> int:
        with self._lock:
            return sum(
                1
                for t in self.tasks.values()
                if t.status in (DownloadStatus.QUEUED, DownloadStatus.PREPARING) or t.is_active()
            )

    def shutdown(self) -> None:
        with self._lock:
            for ctrl in self._controls.values():
                ctrl.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
