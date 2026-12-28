"""Downloads View: lag-free in-place reactive queue updates and cached history list."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Callable, Optional

from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget

from core.manager import DownloadManager
from core.models import DownloadStatus, DownloadTask, HistoryEntry
from core.storage import open_downloaded_file, show_file_location
from core.utils import format_bytes, format_eta, format_speed

from ..theme import Palette
from ..widgets import (
    AutoLabel,
    Badge,
    Card,
    OutlineButton,
    SecondaryButton,
    SleekProgressBar,
    StyledButton,
)


def _status_colors(status: DownloadStatus | str):
    val = status.value if isinstance(status, DownloadStatus) else str(status)
    if val == DownloadStatus.COMPLETED.value:
        return Palette.SUCCESS, Palette.SUCCESS_BG
    if val == DownloadStatus.FAILED.value:
        return Palette.DANGER, Palette.DANGER_BG
    if val == DownloadStatus.CANCELLED.value:
        return Palette.TEXT_MUTED, Palette.CARD_ALT
    if val == DownloadStatus.PAUSED.value:
        return Palette.WARNING, Palette.WARNING_BG
    if val in (DownloadStatus.MERGING.value, DownloadStatus.CONVERTING.value, DownloadStatus.SAVING.value):
        return Palette.SECONDARY, Palette.INFO_BG
    return Palette.PRIMARY, Palette.DANGER_BG


def _action_phase(status: DownloadStatus) -> str:
    if status.is_active() if hasattr(status, "is_active") else status in (
        DownloadStatus.PREPARING,
        DownloadStatus.DOWNLOADING_VIDEO,
        DownloadStatus.DOWNLOADING_AUDIO,
        DownloadStatus.MERGING,
        DownloadStatus.CONVERTING,
        DownloadStatus.SAVING,
    ):
        return "active"
    if status == DownloadStatus.PAUSED:
        return "paused"
    if status == DownloadStatus.QUEUED:
        return "queued"
    if status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
        return "failed"
    return "completed"


@dataclass
class _TaskCardRefs:
    card: Card
    badge: Badge
    detail_lbl: AutoLabel
    bar: SleekProgressBar
    metrics_lbl: AutoLabel
    phase: str


class DownloadsView(BoxLayout):
    """Queue and Download History manager screen with in-place updates (zero widget thrashing)."""

    def __init__(
        self,
        manager: DownloadManager,
        on_toast: Callable[[str, str], None],
        on_redownload: Callable[[str], None],
        **kwargs,
    ):
        kwargs.setdefault("orientation", "vertical")
        super().__init__(**kwargs)
        self.manager = manager
        self.on_toast = on_toast
        self.on_redownload = on_redownload

        self._refresh_scheduled = False
        self._is_visible = False
        self._task_cards: dict[str, _TaskCardRefs] = {}
        self._rendered_order: list[str] = []
        self._rendered_history_rev: int = -1
        self._empty_queue_card: Optional[Card] = None

        self._build_ui()
        self.manager.add_listener(self._schedule_refresh)
        self.refresh()

    def set_visible(self, visible: bool) -> None:
        self._is_visible = visible
        if visible:
            self.refresh()

    def _build_ui(self):
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(5), bar_color=Palette.BORDER_LIGHT)
        self.content = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            padding=[dp(16), dp(14), dp(16), dp(28)],
            spacing=dp(14),
        )
        self.content.bind(minimum_height=self.content.setter("height"))
        scroll.add_widget(self.content)
        self.add_widget(scroll)

        # Header
        hdr_row = BoxLayout(size_hint_y=None, height=dp(52), spacing=dp(10))
        title_col = BoxLayout(orientation="vertical", size_hint_x=0.68, spacing=dp(2))
        title_col.add_widget(AutoLabel(text="Downloads", font_size=sp(21), bold=True, color=Palette.TEXT))
        self.stats_lbl = AutoLabel(text="No active downloads", font_size=sp(12.5), color=Palette.TEXT_SECONDARY)
        title_col.add_widget(self.stats_lbl)
        hdr_row.add_widget(title_col)

        clear_btn = OutlineButton(text="Clear Done", size_hint_x=None, width=dp(108), height=dp(36), font_size=sp(12))
        clear_btn.bind(on_release=lambda _b: self.manager.clear_finished_tasks())
        hdr_row.add_widget(clear_btn)
        self.content.add_widget(hdr_row)

        # Queue section
        self.queue_header = AutoLabel(
            text="ACTIVE & RECENT QUEUE", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED
        )
        self.content.add_widget(self.queue_header)

        self.queue_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(10))
        self.queue_box.bind(minimum_height=self.queue_box.setter("height"))
        self.content.add_widget(self.queue_box)

        # History section
        hist_hdr = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(10))
        hist_hdr.add_widget(
            AutoLabel(text="DOWNLOAD HISTORY", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED)
        )
        clear_hist_btn = OutlineButton(text="Clear History", size_hint_x=None, width=dp(116), height=dp(32), font_size=sp(11.5))
        clear_hist_btn.bind(on_release=lambda _b: self._clear_history())
        hist_hdr.add_widget(clear_hist_btn)
        self.content.add_widget(hist_hdr)

        self.history_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(10))
        self.history_box.bind(minimum_height=self.history_box.setter("height"))
        self.content.add_widget(self.history_box)

    def _schedule_refresh(self):
        if not self._is_visible:
            return
        if not self._refresh_scheduled:
            self._refresh_scheduled = True
            Clock.schedule_once(self._do_refresh, 0.08)

    def _do_refresh(self, _dt):
        self._refresh_scheduled = False
        if self._is_visible:
            self.refresh()

    @staticmethod
    def _format_detail_text(task: DownloadTask) -> str:
        detail_parts = []
        if task.audio_language:
            detail_parts.append(f"Lang: {task.audio_language}")
        if task.video_format_label:
            detail_parts.append(task.video_format_label.split("•")[0].strip())
        else:
            detail_parts.append(task.audio_output_format.upper())
        if task.file_size_final:
            detail_parts.append(format_bytes(task.file_size_final))
        return "  •  ".join(detail_parts)

    @staticmethod
    def _format_metrics_text(task: DownloadTask) -> str:
        metrics_txt = f"{task.progress:.1f}%"
        if task.is_active():
            if task.speed_bps:
                metrics_txt += f"   •   {format_speed(task.speed_bps)}"
            if task.eta_seconds is not None:
                metrics_txt += f"   •   ETA {format_eta(task.eta_seconds)}"
            if task.total_bytes:
                metrics_txt += f"   •   {format_bytes(task.downloaded_bytes)} / {format_bytes(task.total_bytes)}"
        return f"{metrics_txt}  —  {task.status_message}"

    def refresh(self):
        tasks = self.manager.get_ordered_tasks()
        active_n = sum(1 for t in tasks if t.is_active() or t.status == DownloadStatus.QUEUED)
        new_stats = f"{active_n} active  •  {len(tasks)} in queue  •  {len(self.manager.history)} in history"
        if self.stats_lbl.text != new_stats:
            self.stats_lbl.text = new_stats

        # ---- Update queue in-place whenever possible ----
        new_order = [t.task_id for t in tasks]
        needs_queue_rebuild = new_order != self._rendered_order
        if not needs_queue_rebuild:
            for t in tasks:
                ref = self._task_cards.get(t.task_id)
                if ref is None or ref.phase != _action_phase(t.status):
                    needs_queue_rebuild = True
                    break

        if not needs_queue_rebuild and tasks:
            # Fast path: mutate ONLY changed text/progress properties (< 0.1 ms, zero GC!)
            for t in tasks:
                ref = self._task_cards[t.task_id]
                fg, bg = _status_colors(t.status)
                ref.badge.set_badge(t.status.value, bg, fg)
                ref.card.set_colors(border_color=fg if t.is_active() else Palette.BORDER)
                if abs(ref.bar.value - t.progress) > 0.05:
                    ref.bar.value = t.progress
                ref.bar.bar_color = list(fg)
                det = self._format_detail_text(t)
                if ref.detail_lbl.text != det:
                    ref.detail_lbl.text = det
                met = self._format_metrics_text(t)
                if ref.metrics_lbl.text != met:
                    ref.metrics_lbl.text = met
                ref.metrics_lbl.color = Palette.DANGER if t.status == DownloadStatus.FAILED else Palette.TEXT_SECONDARY
        else:
            self.queue_box.clear_widgets()
            self._task_cards.clear()
            self._rendered_order = new_order
            if not tasks:
                empty = Card(size_hint_y=None)
                empty.bind(minimum_height=empty.setter("height"))
                empty.add_widget(
                    AutoLabel(
                        text="Your download queue is empty. Analyze a YouTube URL to start downloading.",
                        color=Palette.TEXT_SECONDARY,
                        font_size=sp(12.5),
                    )
                )
                self._empty_queue_card = empty
                self.queue_box.add_widget(empty)
            else:
                self._empty_queue_card = None
                for task in tasks:
                    ref = self._build_task_card(task)
                    self._task_cards[task.task_id] = ref
                    self.queue_box.add_widget(ref.card)

        # ---- Rebuild history ONLY when history_rev actually changed ----
        if self._rendered_history_rev != self.manager.history_rev:
            self._rendered_history_rev = self.manager.history_rev
            self.history_box.clear_widgets()
            if not self.manager.history:
                empty_h = Card(size_hint_y=None)
                empty_h.bind(minimum_height=empty_h.setter("height"))
                empty_h.add_widget(
                    AutoLabel(
                        text="No completed downloads yet.",
                        color=Palette.TEXT_MUTED,
                        font_size=sp(12.5),
                    )
                )
                self.history_box.add_widget(empty_h)
            else:
                for entry in self.manager.history[:50]:
                    self.history_box.add_widget(self._build_history_card(entry))

    def _build_task_card(self, task: DownloadTask) -> _TaskCardRefs:
        fg, bg = _status_colors(task.status)
        card = Card(size_hint_y=None, border_color=fg if task.is_active() else Palette.BORDER)
        card.bind(minimum_height=card.setter("height"))

        top = BoxLayout(size_hint_y=None, spacing=dp(8))
        top.bind(minimum_height=top.setter("height"))
        title = AutoLabel(text=task.title, font_size=sp(14), bold=True, color=Palette.TEXT, size_hint_x=0.72)
        badge = Badge(task.status.value, bg_color=bg, text_color=fg)
        top.add_widget(title)
        top.add_widget(badge)
        card.add_widget(top)

        detail_lbl = AutoLabel(
            text=self._format_detail_text(task), font_size=sp(11.5), color=Palette.TEXT_SECONDARY
        )
        card.add_widget(detail_lbl)

        bar = SleekProgressBar(value=task.progress, bar_color=fg)
        card.add_widget(bar)

        metrics_lbl = AutoLabel(
            text=self._format_metrics_text(task),
            font_size=sp(12),
            color=Palette.DANGER if task.status == DownloadStatus.FAILED else Palette.TEXT_SECONDARY,
        )
        card.add_widget(metrics_lbl)

        if task.status == DownloadStatus.PAUSED and not task.resume_supported:
            card.add_widget(
                AutoLabel(
                    text="Note: HLS/DASH streams may restart fragments if server disallows range resume.",
                    font_size=sp(11),
                    color=Palette.WARNING,
                )
            )

        actions = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        if task.is_active():
            p_btn = OutlineButton(text="Pause", size_hint_x=None, width=dp(90), height=dp(34), font_size=sp(12))
            p_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.pause_task(tid))
            c_btn = StyledButton(
                text="Cancel",
                size_hint_x=None,
                width=dp(90),
                height=dp(34),
                font_size=sp(12),
                bg_color=Palette.DANGER_BG,
                border_color=Palette.DANGER,
                text_color=Palette.DANGER,
            )
            c_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.cancel_task(tid))
            actions.add_widget(p_btn)
            actions.add_widget(c_btn)
        elif task.status == DownloadStatus.PAUSED:
            r_btn = SecondaryButton(text="Resume", size_hint_x=None, width=dp(100), height=dp(34), font_size=sp(12))
            r_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.resume_task(tid))
            c_btn = OutlineButton(text="Cancel", size_hint_x=None, width=dp(90), height=dp(34), font_size=sp(12))
            c_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.cancel_task(tid))
            actions.add_widget(r_btn)
            actions.add_widget(c_btn)
        elif task.status == DownloadStatus.QUEUED:
            c_btn = OutlineButton(text="Cancel", size_hint_x=None, width=dp(90), height=dp(34), font_size=sp(12))
            c_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.cancel_task(tid))
            actions.add_widget(c_btn)
        elif task.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
            rt_btn = SecondaryButton(text="Retry", size_hint_x=None, width=dp(90), height=dp(34), font_size=sp(12))
            rt_btn.bind(on_release=lambda _b, tid=task.task_id: self.manager.retry_task(tid))
            actions.add_widget(rt_btn)
        elif task.status == DownloadStatus.COMPLETED:
            o_btn = SecondaryButton(text="Open File", size_hint_x=None, width=dp(104), height=dp(34), font_size=sp(12))
            o_btn.bind(on_release=lambda _b, p=task.output_path, u=task.final_uri: self._open_file(p, u))
            f_btn = OutlineButton(text="Show Folder", size_hint_x=None, width=dp(112), height=dp(34), font_size=sp(12))
            f_btn.bind(on_release=lambda _b, p=task.output_path: self._show_folder(p))
            actions.add_widget(o_btn)
            actions.add_widget(f_btn)

        actions.add_widget(Widget())
        card.add_widget(actions)
        return _TaskCardRefs(
            card=card,
            badge=badge,
            detail_lbl=detail_lbl,
            bar=bar,
            metrics_lbl=metrics_lbl,
            phase=_action_phase(task.status),
        )

    def _build_history_card(self, entry: HistoryEntry) -> Card:
        fg, bg = _status_colors(entry.status)
        card = Card(size_hint_y=None, bg_color=Palette.CARD)
        card.bind(minimum_height=card.setter("height"))

        top = BoxLayout(size_hint_y=None, spacing=dp(8))
        top.bind(minimum_height=top.setter("height"))
        top.add_widget(AutoLabel(text=entry.title, font_size=sp(13.5), bold=True, color=Palette.TEXT, size_hint_x=0.72))
        top.add_widget(Badge(entry.status, bg_color=bg, text_color=fg))
        card.add_widget(top)

        ts = datetime.datetime.fromtimestamp(entry.completed_at).strftime("%Y-%m-%d %H:%M")
        meta = f"{entry.quality_summary}"
        if entry.audio_language:
            meta += f"  •  {entry.audio_language}"
        if entry.file_size:
            meta += f"  •  {format_bytes(entry.file_size)}"
        meta += f"  •  {ts}"
        card.add_widget(AutoLabel(text=meta, font_size=sp(11.5), color=Palette.TEXT_SECONDARY))

        if entry.output_path:
            card.add_widget(AutoLabel(text=entry.output_path, font_size=sp(11), color=Palette.TEXT_MUTED))
        elif entry.error_message:
            card.add_widget(AutoLabel(text=entry.error_message, font_size=sp(11.5), color=Palette.DANGER))

        actions = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
        if entry.status == DownloadStatus.COMPLETED.value and entry.output_path:
            o_btn = SecondaryButton(text="Open", size_hint_x=None, width=dp(82), height=dp(32), font_size=sp(11.5))
            o_btn.bind(on_release=lambda _b, p=entry.output_path, u=entry.final_uri: self._open_file(p, u))
            f_btn = OutlineButton(text="Location", size_hint_x=None, width=dp(90), height=dp(32), font_size=sp(11.5))
            f_btn.bind(on_release=lambda _b, p=entry.output_path: self._show_folder(p))
            actions.add_widget(o_btn)
            actions.add_widget(f_btn)
        re_btn = OutlineButton(text="Re-analyze", size_hint_x=None, width=dp(98), height=dp(32), font_size=sp(11.5))
        re_btn.bind(on_release=lambda _b, u=entry.url: self.on_redownload(u))
        del_btn = OutlineButton(text="Remove", size_hint_x=None, width=dp(82), height=dp(32), font_size=sp(11.5))
        del_btn.bind(on_release=lambda _b, tid=entry.task_id: self.manager.remove_history_entry(tid))
        actions.add_widget(re_btn)
        actions.add_widget(del_btn)
        actions.add_widget(Widget())
        card.add_widget(actions)
        return card

    def _open_file(self, path: str, uri: str):
        ok, err = open_downloaded_file(path, content_uri=uri)
        if not ok:
            self.on_toast(err or "Could not open file.", "error")

    def _show_folder(self, path: str):
        ok, err = show_file_location(path)
        if not ok:
            self.on_toast(err or "Could not open folder.", "error")

    def _clear_history(self):
        self.manager.clear_history()
        self.on_toast("Download history cleared.", "info")
