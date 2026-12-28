"""Analyze View: URL input, metadata card, ALL video resolutions, ALL audio languages, Download Video & Audio."""

from __future__ import annotations

import threading
from typing import Callable, Optional

from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import AsyncImage
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.stacklayout import StackLayout
from kivy.uix.widget import Widget

from core.constants import AUDIO_QUALITY_PRESETS, SUPPORTED_AUDIO_OUTPUT_FORMATS
from core.errors import classify_error
from core.extractor import analyze_url, choose_output_container
from core.manager import DownloadManager
from core.models import AudioFormat, DownloadMode, DownloadTask, VideoFormat, VideoInfo
from core.utils import format_bytes, format_duration, format_views, get_clipboard_text

from ..theme import Metrics, Palette, apply_card_bg
from ..widgets import (
    AutoLabel,
    Badge,
    Card,
    OutlineButton,
    PrimaryButton,
    SecondaryButton,
    SelectableRow,
    StatusBanner,
    StyledButton,
    StyledTextInput,
)


class AnalyzeView(BoxLayout):
    """Main screen: paste/analyze YouTube URL, inspect video/audio streams, start downloads."""

    def __init__(
        self,
        manager: DownloadManager,
        on_toast: Callable[[str, str], None],
        on_open_downloads: Callable[[], None],
        **kwargs,
    ):
        kwargs.setdefault("orientation", "vertical")
        super().__init__(**kwargs)
        self.manager = manager
        self.on_toast = on_toast
        self.on_open_downloads = on_open_downloads

        self.current_info: Optional[VideoInfo] = None
        self.selected_video: Optional[VideoFormat] = None
        self.selected_audio: Optional[AudioFormat] = None
        self.selected_lang_filter: str = "ALL"
        self.selected_audio_format: str = (manager.settings.default_audio_format or "mp3").lower()
        self.selected_audio_quality: str = manager.settings.default_audio_quality or "192"
        self.embed_metadata: bool = manager.settings.embed_metadata
        self.embed_thumbnail: bool = manager.settings.embed_thumbnail
        self.active_mode_tab: str = "video"  # "video" or "audio"
        self._analyzing = False

        self._video_rows: list[tuple[VideoFormat, SelectableRow]] = []
        self._audio_rows: list[tuple[AudioFormat, SelectableRow]] = []
        self._lang_chips: dict[str, StyledButton] = {}
        self._fmt_chips: dict[str, StyledButton] = {}
        self._quality_chips: dict[str, StyledButton] = {}

        self._build_ui()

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

        # ---- Header ----
        hdr = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(52), spacing=dp(2))
        title = AutoLabel(
            text="Download Video & Audio",
            font_size=sp(21),
            bold=True,
            color=Palette.TEXT,
        )
        subtitle = AutoLabel(
            text="Analyze any YouTube URL to pick exact resolution, audio language, and output format",
            font_size=sp(12.5),
            color=Palette.TEXT_SECONDARY,
        )
        hdr.add_widget(title)
        hdr.add_widget(subtitle)
        self.content.add_widget(hdr)

        # ---- URL Input Card ----
        url_card = Card(size_hint_y=None)
        url_card.bind(minimum_height=url_card.setter("height"))

        url_lbl = AutoLabel(
            text="YOUTUBE VIDEO URL",
            font_size=sp(11),
            bold=True,
            color=Palette.TEXT_MUTED,
        )
        url_card.add_widget(url_lbl)

        self.url_input = StyledTextInput(
            hint_text="https://www.youtube.com/watch?v=... or https://youtu.be/..."
        )
        self.url_input.bind(on_text_validate=lambda _inst: self.start_analyze())
        url_card.add_widget(self.url_input)

        btn_row = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(10))
        self.paste_btn = OutlineButton(text="Paste URL", size_hint_x=0.32, height=dp(42))
        self.paste_btn.bind(on_release=lambda _b: self._paste_url())
        self.clear_btn = OutlineButton(text="Clear", size_hint_x=0.2, height=dp(42))
        self.clear_btn.bind(on_release=lambda _b: self._clear_url())
        self.analyze_btn = PrimaryButton(text="Analyze", size_hint_x=0.48, height=dp(42))
        self.analyze_btn.bind(on_release=lambda _b: self.start_analyze())
        btn_row.add_widget(self.paste_btn)
        btn_row.add_widget(self.clear_btn)
        btn_row.add_widget(self.analyze_btn)
        url_card.add_widget(btn_row)

        self.banner = StatusBanner()
        url_card.add_widget(self.banner)
        self.content.add_widget(url_card)

        # ---- Empty-state Welcome / Quick Guide Card ----
        self.empty_card = Card(size_hint_y=None, bg_color=Palette.CARD)
        self.empty_card.bind(minimum_height=self.empty_card.setter("height"))
        self.empty_card.add_widget(
            AutoLabel(text="Ready to analyze", font_size=sp(15), bold=True, color=Palette.TEXT)
        )
        self.empty_card.add_widget(
            AutoLabel(
                text=(
                    "1. Paste a YouTube link (watch, shorts, music, or youtu.be) and tap Analyze.\n"
                    "2. Pick any available video resolution (144p up to 4K/8K) including video-only streams.\n"
                    "3. Pick your preferred audio language from dynamically detected tracks.\n"
                    "4. Download Video (merged Lossless with FFmpeg) or Audio-Only (MP3, M4A, AAC, WAV, OPUS)."
                ),
                font_size=sp(12.5),
                color=Palette.TEXT_SECONDARY,
            )
        )
        self.content.add_widget(self.empty_card)

        # ---- Results Container (hidden until analyzed) ----
        self.results_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(14))
        self.results_box.bind(minimum_height=self.results_box.setter("height"))
        self.results_box.opacity = 0.0
        self.results_box.disabled = True
        self.content.add_widget(self.results_box)

    def _paste_url(self):
        text = get_clipboard_text()
        if not text:
            self.banner.show("Clipboard is empty or could not be read.", level="warning")
            return
        self.url_input.text = text.strip()
        self.banner.hide()
        self.on_toast("URL pasted from clipboard.", "info")

    def _clear_url(self):
        self.url_input.text = ""
        self.banner.hide()

    def prefill_and_analyze(self, url: str):
        self.url_input.text = url
        self.start_analyze()

    def start_analyze(self):
        if self._analyzing:
            return
        url = self.url_input.text.strip()
        if not url:
            self.banner.show("Please enter or paste a YouTube video URL first.", level="error")
            return

        self._analyzing = True
        self.analyze_btn.disabled = True
        self.analyze_btn.text = "Analyzing..."
        self.banner.show("Extracting video metadata, resolutions, and audio tracks via yt-dlp...", level="info")

        cookies = self.manager.settings.use_cookies_file

        def _worker():
            try:
                info = analyze_url(url, cookies_file=cookies)
                Clock.schedule_once(lambda _dt: self._on_analyze_success(info), 0)
            except Exception as exc:
                err = classify_error(exc)
                Clock.schedule_once(lambda _dt: self._on_analyze_error(err.user_message), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_analyze_error(self, message: str):
        self._analyzing = False
        self.analyze_btn.disabled = False
        self.analyze_btn.text = "Analyze"
        self.banner.show(message, level="error")
        self.on_toast("Analysis failed.", "error")

    def _on_analyze_success(self, info: VideoInfo):
        self._analyzing = False
        self.analyze_btn.disabled = False
        self.analyze_btn.text = "Analyze"
        self.current_info = info
        self.selected_lang_filter = "ALL"

        # Default selection: highest <= 1080p video (or highest available) and best original audio
        self.selected_video = self._pick_default_video(info)
        self.selected_audio = info.audio_formats[0] if info.audio_formats else None

        n_res = len(info.available_resolutions)
        n_langs = len(info.available_languages)
        self.banner.show(
            f"Found {len(info.video_formats)} video stream(s) across {n_res} resolution(s) "
            f"and {len(info.audio_formats)} audio stream(s) in {n_langs} language(s).",
            level="success",
        )
        if self.empty_card.parent is not None:
            self.content.remove_widget(self.empty_card)
        self._render_results()

    @staticmethod
    def _pick_default_video(info: VideoInfo) -> Optional[VideoFormat]:
        if not info.video_formats:
            return None
        under_1080 = [v for v in info.video_formats if v.height and v.height <= 1080]
        pool = under_1080 if under_1080 else info.video_formats
        # Prefer H.264/MP4 when available for fastest mobile compatibility, otherwise top item
        h264 = [v for v in pool if v.height == pool[0].height and v.codec_short == "H.264"]
        return h264[0] if h264 else pool[0]

    def _render_results(self):
        info = self.current_info
        if not info:
            return
        self.results_box.clear_widgets()
        self.results_box.opacity = 1.0
        self.results_box.disabled = False
        self._video_rows.clear()
        self._audio_rows.clear()
        self._lang_chips.clear()
        self._fmt_chips.clear()
        self._quality_chips.clear()

        # ---- 1. Video Metadata Card ----
        meta_card = Card(size_hint_y=None)
        meta_card.bind(minimum_height=meta_card.setter("height"))

        is_narrow = self.width < dp(560)
        meta_inner = BoxLayout(
            orientation="vertical" if is_narrow else "horizontal",
            size_hint_y=None,
            spacing=dp(14),
        )
        meta_inner.bind(minimum_height=meta_inner.setter("height"))

        thumb_wrap = BoxLayout(
            size_hint=(1, None) if is_narrow else (None, None),
            height=dp(180) if is_narrow else dp(122),
            width=dp(216) if not is_narrow else dp(240),
        )
        apply_card_bg(thumb_wrap, bg_color=Palette.CARD_ALT, border_color=Palette.BORDER, radius=Metrics.RADIUS_MD)
        if info.thumbnail_url:
            img = AsyncImage(source=info.thumbnail_url, fit_mode="contain", nocache=False)
            thumb_wrap.add_widget(img)
        else:
            thumb_wrap.add_widget(Label(text="No Thumbnail", color=Palette.TEXT_MUTED, font_size=sp(12)))
        meta_inner.add_widget(thumb_wrap)

        info_col = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6), pos_hint={"center_y": 0.5})
        info_col.bind(minimum_height=info_col.setter("height"))

        def _sync_meta_layout(_inst, w):
            narrow_now = w < dp(560)
            meta_inner.orientation = "vertical" if narrow_now else "horizontal"
            if narrow_now:
                thumb_wrap.size_hint = (1, None)
                thumb_wrap.height = dp(170)
            else:
                thumb_wrap.size_hint = (None, None)
                thumb_wrap.width = dp(216)
                thumb_wrap.height = dp(122)

        self.bind(width=_sync_meta_layout)

        info_col.add_widget(
            AutoLabel(text=info.title, font_size=sp(15.5), bold=True, color=Palette.TEXT)
        )
        chan_text = f"Channel: {info.channel}"
        if info.view_count is not None:
            chan_text += f"   •   {format_views(info.view_count)}"
        info_col.add_widget(
            AutoLabel(text=chan_text, font_size=sp(12.5), color=Palette.TEXT_SECONDARY)
        )

        badges_row = StackLayout(size_hint_y=None, spacing=dp(6))
        badges_row.bind(minimum_height=badges_row.setter("height"))
        if info.is_live:
            badges_row.add_widget(Badge("LIVE", bg_color=Palette.DANGER_BG, text_color=Palette.DANGER))
        else:
            badges_row.add_widget(
                Badge(
                    f"Duration {format_duration(info.duration)}",
                    bg_color=Palette.CARD_ALT,
                    text_color=Palette.TEXT,
                )
            )
        badges_row.add_widget(
            Badge(f"{len(info.video_formats)} Video Streams", bg_color=Palette.INFO_BG, text_color=Palette.SECONDARY)
        )
        badges_row.add_widget(
            Badge(
                f"{len(info.available_languages)} Audio Lang(s)",
                bg_color=Palette.SUCCESS_BG,
                text_color=Palette.SUCCESS,
            )
        )
        if info.available_resolutions:
            top_h = info.available_resolutions[0]
            badges_row.add_widget(
                Badge(f"Max {top_h}p", bg_color=Palette.WARNING_BG, text_color=Palette.WARNING)
            )
        info_col.add_widget(badges_row)
        meta_inner.add_widget(info_col)
        meta_card.add_widget(meta_inner)
        self.results_box.add_widget(meta_card)

        # ---- 2. Mode Switcher (Download Video vs Audio-Only) ----
        switch_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(10))
        self.tab_video_btn = StyledButton(
            text="Video + Audio Merge",
            active=(self.active_mode_tab == "video"),
            active_bg_color=Palette.PRIMARY,
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER_LIGHT,
            height=dp(42),
        )
        self.tab_video_btn.bind(on_release=lambda _b: self._switch_mode("video"))

        self.tab_audio_btn = StyledButton(
            text="Audio-Only Extractor",
            active=(self.active_mode_tab == "audio"),
            active_bg_color=Palette.SECONDARY,
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER_LIGHT,
            height=dp(42),
        )
        self.tab_audio_btn.bind(on_release=lambda _b: self._switch_mode("audio"))
        switch_row.add_widget(self.tab_video_btn)
        switch_row.add_widget(self.tab_audio_btn)
        self.results_box.add_widget(switch_row)

        # ---- 3. Video Panel (Resolutions + Audio Language + Merge Preview + Actions) ----
        self.video_panel = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(14))
        self.video_panel.bind(minimum_height=self.video_panel.setter("height"))
        self._build_video_panel(info)
        self.results_box.add_widget(self.video_panel)

        # ---- 4. Audio-Only Panel ----
        self.audio_panel = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(14))
        self.audio_panel.bind(minimum_height=self.audio_panel.setter("height"))
        self._build_audio_panel(info)
        self.results_box.add_widget(self.audio_panel)

        # ---- 5. Dynamic Audio Stream Selector Card (shared & always visible) ----
        audio_card = Card(size_hint_y=None)
        audio_card.bind(minimum_height=audio_card.setter("height"))
        audio_card.add_widget(
            AutoLabel(
                text="SELECT AUDIO STREAM / LANGUAGE (DYNAMICALLY DETECTED)",
                font_size=sp(11),
                bold=True,
                color=Palette.TEXT_MUTED,
            )
        )

        # Language filter chips
        langs = info.available_languages
        if len(langs) > 1:
            lang_chip_row = StackLayout(size_hint_y=None, spacing=dp(6))
            lang_chip_row.bind(minimum_height=lang_chip_row.setter("height"))
            all_chip = StyledButton(
                text=f"All ({len(info.audio_formats)})",
                size_hint=(None, None),
                width=dp(88),
                height=dp(32),
                font_size=sp(11.5),
                bg_color=Palette.CARD_ALT,
                border_color=Palette.BORDER_LIGHT,
                active=(self.selected_lang_filter == "ALL"),
                active_bg_color=Palette.SECONDARY,
            )
            all_chip.bind(on_release=lambda _b: self._set_lang_filter("ALL"))
            self._lang_chips["ALL"] = all_chip
            lang_chip_row.add_widget(all_chip)

            for code, name in langs:
                count = sum(1 for a in info.audio_formats if (a.language_code or "und") == code)
                label_txt = f"{name} ({count})"
                chip = StyledButton(
                    text=label_txt,
                    size_hint=(None, None),
                    width=max(dp(96), dp(len(label_txt) * 7.8 + 24)),
                    height=dp(32),
                    font_size=sp(11.5),
                    bg_color=Palette.CARD_ALT,
                    border_color=Palette.BORDER_LIGHT,
                    active=(self.selected_lang_filter == code),
                    active_bg_color=Palette.SECONDARY,
                )
                chip.bind(on_release=lambda _b, c=code: self._set_lang_filter(c))
                self._lang_chips[code] = chip
                lang_chip_row.add_widget(chip)
            audio_card.add_widget(lang_chip_row)

        self.audio_list_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(8))
        self.audio_list_box.bind(minimum_height=self.audio_list_box.setter("height"))
        audio_card.add_widget(self.audio_list_box)
        self._populate_audio_rows(info)
        # Put audio card above action card by adding inside results_box cleanly:
        self.results_box.add_widget(audio_card)

        self._sync_mode_visibility()
        self._refresh_compatibility_preview()

    def _build_video_panel(self, info: VideoInfo):
        # Video Resolution List Card
        res_card = Card(size_hint_y=None)
        res_card.bind(minimum_height=res_card.setter("height"))
        res_card.add_widget(
            AutoLabel(
                text=f"SELECT VIDEO RESOLUTION ({len(info.video_formats)} AVAILABLE FORMATS)",
                font_size=sp(11),
                bold=True,
                color=Palette.TEXT_MUTED,
            )
        )

        # Cap height with inner scroll only when huge so layout stays snappy on phones
        res_list = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(8))
        res_list.bind(minimum_height=res_list.setter("height"))

        for vf in info.video_formats:
            row = SelectableRow(selected=(self.selected_video is not None and vf.format_id == self.selected_video.format_id))
            left = BoxLayout(orientation="vertical", size_hint_x=0.72, spacing=dp(2))
            fps_txt = f" {int(round(vf.fps))}fps" if vf.fps else ""
            hdr_txt = f" {vf.dynamic_range}" if vf.dynamic_range and vf.dynamic_range.upper() != "SDR" else ""
            top_lbl = Label(
                text=f"{vf.resolution_label}{hdr_txt}{fps_txt}   [id {vf.format_id}]",
                color=Palette.TEXT,
                font_size=sp(13.5),
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
            )
            top_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            proto_tag = "  •  HLS" if vf.is_hls_or_dash else ""
            sub_lbl = Label(
                text=f"{vf.codec_short}  •  {vf.ext.upper()}{proto_tag}  •  {'Video-only (auto-merge audio)' if vf.is_video_only else 'Progressive (Video+Audio)'}",
                color=Palette.TEXT_SECONDARY,
                font_size=sp(11.5),
                halign="left",
                valign="middle",
                shorten=True,
            )
            sub_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            left.add_widget(top_lbl)
            left.add_widget(sub_lbl)

            right = BoxLayout(orientation="vertical", size_hint_x=0.28, spacing=dp(2))
            size_lbl = Label(
                text=format_bytes(vf.estimated_size),
                color=Palette.TEXT,
                font_size=sp(12.5),
                bold=True,
                halign="right",
                valign="middle",
            )
            size_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            type_lbl = Label(
                text="Video-only" if vf.is_video_only else "V+A",
                color=Palette.WARNING if vf.is_video_only else Palette.SUCCESS,
                font_size=sp(10.5),
                bold=True,
                halign="right",
                valign="middle",
            )
            type_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            right.add_widget(size_lbl)
            right.add_widget(type_lbl)

            row.add_widget(left)
            row.add_widget(right)
            row.bind(on_release=lambda _r, f=vf: self._select_video(f))
            res_list.add_widget(row)
            self._video_rows.append((vf, row))

        if len(info.video_formats) > 7:
            inner_scroll = ScrollView(size_hint_y=None, height=dp(420), do_scroll_x=False, bar_width=dp(4))
            inner_scroll.add_widget(res_list)
            res_card.add_widget(inner_scroll)
        else:
            res_card.add_widget(res_list)

        self.video_panel.add_widget(res_card)

        # Merge Action Card
        action_card = Card(size_hint_y=None, bg_color=Palette.CARD)
        action_card.bind(minimum_height=action_card.setter("height"))
        self.compat_label = AutoLabel(
            text="Select a video resolution and audio stream below.",
            font_size=sp(12.5),
            color=Palette.TEXT_SECONDARY,
        )
        action_card.add_widget(self.compat_label)

        btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(10))
        self.dl_video_btn = PrimaryButton(
            text="Download Video (Merged)",
            size_hint_x=0.66,
            height=dp(44),
            font_size=sp(13.5),
        )
        self.dl_video_btn.bind(on_release=lambda _b: self._start_video_download(merged=True))

        self.dl_video_only_btn = OutlineButton(
            text="Video Only",
            size_hint_x=0.34,
            height=dp(44),
            font_size=sp(12.5),
        )
        self.dl_video_only_btn.bind(on_release=lambda _b: self._start_video_download(merged=False))
        btn_row.add_widget(self.dl_video_btn)
        btn_row.add_widget(self.dl_video_only_btn)
        action_card.add_widget(btn_row)
        self.video_panel.add_widget(action_card)

    def _build_audio_panel(self, info: VideoInfo):
        card = Card(size_hint_y=None)
        card.bind(minimum_height=card.setter("height"))
        card.add_widget(
            AutoLabel(
                text="AUDIO OUTPUT FORMAT",
                font_size=sp(11),
                bold=True,
                color=Palette.TEXT_MUTED,
            )
        )

        fmt_grid = GridLayout(cols=5, size_hint_y=None, height=dp(40), spacing=dp(8))
        for fmt in SUPPORTED_AUDIO_OUTPUT_FORMATS:
            btn = StyledButton(
                text=fmt.upper(),
                height=dp(38),
                font_size=sp(12.5),
                bg_color=Palette.CARD_ALT,
                border_color=Palette.BORDER_LIGHT,
                active=(self.selected_audio_format == fmt),
                active_bg_color=Palette.SECONDARY,
            )
            btn.bind(on_release=lambda _b, f=fmt: self._select_audio_output_fmt(f))
            self._fmt_chips[fmt] = btn
            fmt_grid.add_widget(btn)
        card.add_widget(fmt_grid)

        card.add_widget(
            AutoLabel(
                text="AUDIO QUALITY / BITRATE",
                font_size=sp(11),
                bold=True,
                color=Palette.TEXT_MUTED,
            )
        )
        q_row = StackLayout(size_hint_y=None, spacing=dp(6))
        q_row.bind(minimum_height=q_row.setter("height"))
        for label, value in AUDIO_QUALITY_PRESETS.items():
            short = "Best" if value == "best" else f"{value} kbps"
            btn = StyledButton(
                text=short,
                size_hint=(None, None),
                width=dp(84),
                height=dp(34),
                font_size=sp(11.5),
                bg_color=Palette.CARD_ALT,
                border_color=Palette.BORDER_LIGHT,
                active=(self.selected_audio_quality == value),
                active_bg_color=Palette.SECONDARY,
            )
            btn.bind(on_release=lambda _b, v=value: self._select_audio_quality(v))
            self._quality_chips[value] = btn
            q_row.add_widget(btn)
        card.add_widget(q_row)

        opts_row = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(10))
        self.meta_toggle_btn = StyledButton(
            text=f"Metadata: {'ON' if self.embed_metadata else 'OFF'}",
            height=dp(34),
            font_size=sp(12),
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER_LIGHT,
            active=self.embed_metadata,
            active_bg_color=Palette.SUCCESS,
        )
        self.meta_toggle_btn.bind(on_release=lambda _b: self._toggle_metadata())

        self.cover_toggle_btn = StyledButton(
            text=f"Cover Art: {'ON' if self.embed_thumbnail else 'OFF'}",
            height=dp(34),
            font_size=sp(12),
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER_LIGHT,
            active=self.embed_thumbnail,
            active_bg_color=Palette.SUCCESS,
        )
        self.cover_toggle_btn.bind(on_release=lambda _b: self._toggle_cover())
        opts_row.add_widget(self.meta_toggle_btn)
        opts_row.add_widget(self.cover_toggle_btn)
        card.add_widget(opts_row)

        self.audio_summary_label = AutoLabel(
            text="", font_size=sp(12.5), color=Palette.TEXT_SECONDARY
        )
        card.add_widget(self.audio_summary_label)

        self.dl_audio_btn = SecondaryButton(
            text=f"Download Audio ({self.selected_audio_format.upper()})",
            height=dp(44),
            font_size=sp(13.5),
        )
        self.dl_audio_btn.bind(on_release=lambda _b: self._start_audio_download())
        card.add_widget(self.dl_audio_btn)
        self.audio_panel.add_widget(card)

    def _populate_audio_rows(self, info: VideoInfo):
        self.audio_list_box.clear_widgets()
        self._audio_rows.clear()

        if not info.audio_formats:
            self.audio_list_box.add_widget(
                AutoLabel(
                    text="No separate audio-only streams returned. Progressive video+audio streams still include sound.",
                    color=Palette.WARNING,
                    font_size=sp(12.5),
                )
            )
            return

        filtered = info.audio_formats
        if self.selected_lang_filter != "ALL":
            filtered = [a for a in info.audio_formats if (a.language_code or "und") == self.selected_lang_filter]

        for af in filtered:
            is_sel = self.selected_audio is not None and af.format_id == self.selected_audio.format_id
            row = SelectableRow(selected=is_sel, height=dp(58))
            left = BoxLayout(orientation="vertical", size_hint_x=0.72, spacing=dp(2))

            tag = ""
            if af.is_original:
                tag = "  [Original]"
            elif af.is_dubbed:
                tag = "  [Dubbed]"
            elif af.is_descriptive:
                tag = "  [Descriptive]"

            top = Label(
                text=f"{af.language_name} ({af.language_code}){tag}  [id {af.format_id}]",
                color=Palette.TEXT,
                font_size=sp(13),
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
            )
            top.bind(size=lambda w, s: setattr(w, "text_size", s))
            br = f"{int(round(af.bitrate_kbps))} kbps" if af.bitrate_kbps else "Unknown kbps"
            note = f"  •  {af.format_note}" if af.format_note and af.format_note.lower() not in (af.language_name.lower(), "default") else ""
            sub = Label(
                text=f"{af.codec_short}  •  {br}  •  {af.ext.upper()}{note}",
                color=Palette.TEXT_SECONDARY,
                font_size=sp(11.5),
                halign="left",
                valign="middle",
                shorten=True,
            )
            sub.bind(size=lambda w, s: setattr(w, "text_size", s))
            left.add_widget(top)
            left.add_widget(sub)

            right = BoxLayout(orientation="vertical", size_hint_x=0.28, spacing=dp(2))
            sz = Label(
                text=format_bytes(af.estimated_size),
                color=Palette.TEXT,
                font_size=sp(12.5),
                bold=True,
                halign="right",
                valign="middle",
            )
            sz.bind(size=lambda w, s: setattr(w, "text_size", s))
            fmt_l = Label(
                text=af.ext.upper(),
                color=Palette.SUCCESS if af.is_original else Palette.SECONDARY,
                font_size=sp(10.5),
                bold=True,
                halign="right",
                valign="middle",
            )
            fmt_l.bind(size=lambda w, s: setattr(w, "text_size", s))
            right.add_widget(sz)
            right.add_widget(fmt_l)

            row.add_widget(left)
            row.add_widget(right)
            row.bind(on_release=lambda _r, f=af: self._select_audio(f))
            self.audio_list_box.add_widget(row)
            self._audio_rows.append((af, row))

    # ---------------- Selection handlers ----------------

    def _switch_mode(self, mode: str):
        self.active_mode_tab = mode
        if hasattr(self, "tab_video_btn"):
            self.tab_video_btn.active = mode == "video"
        if hasattr(self, "tab_audio_btn"):
            self.tab_audio_btn.active = mode == "audio"
        self._sync_mode_visibility()

    def _sync_mode_visibility(self):
        show_video = self.active_mode_tab == "video"
        self.video_panel.opacity = 1.0 if show_video else 0.0
        self.video_panel.disabled = not show_video
        self.video_panel.size_hint_y = None
        if show_video:
            self.video_panel.bind(minimum_height=self.video_panel.setter("height"))
            self.video_panel.height = self.video_panel.minimum_height
        else:
            self.video_panel.unbind(minimum_height=self.video_panel.setter("height"))
            self.video_panel.height = 0

        show_audio = not show_video
        self.audio_panel.opacity = 1.0 if show_audio else 0.0
        self.audio_panel.disabled = not show_audio
        self.audio_panel.size_hint_y = None
        if show_audio:
            self.audio_panel.bind(minimum_height=self.audio_panel.setter("height"))
            self.audio_panel.height = self.audio_panel.minimum_height
        else:
            self.audio_panel.unbind(minimum_height=self.audio_panel.setter("height"))
            self.audio_panel.height = 0

    def _select_video(self, vf: VideoFormat):
        self.selected_video = vf
        for fmt, row in self._video_rows:
            row.selected = fmt.format_id == vf.format_id
        self._refresh_compatibility_preview()

    def _select_audio(self, af: AudioFormat):
        self.selected_audio = af
        for fmt, row in self._audio_rows:
            row.selected = fmt.format_id == af.format_id
        self._refresh_compatibility_preview()

    def _set_lang_filter(self, code: str):
        self.selected_lang_filter = code
        for c, btn in self._lang_chips.items():
            btn.active = c == code
        if self.current_info:
            self._populate_audio_rows(self.current_info)

    def _select_audio_output_fmt(self, fmt: str):
        self.selected_audio_format = fmt
        for f, btn in self._fmt_chips.items():
            btn.active = f == fmt
        if hasattr(self, "dl_audio_btn"):
            self.dl_audio_btn.text = f"Download Audio ({fmt.upper()})"
        self._refresh_compatibility_preview()

    def _select_audio_quality(self, value: str):
        self.selected_audio_quality = value
        for v, btn in self._quality_chips.items():
            btn.active = v == value
        self._refresh_compatibility_preview()

    def _toggle_metadata(self):
        self.embed_metadata = not self.embed_metadata
        self.meta_toggle_btn.active = self.embed_metadata
        self.meta_toggle_btn.text = f"Metadata: {'ON' if self.embed_metadata else 'OFF'}"

    def _toggle_cover(self):
        self.embed_thumbnail = not self.embed_thumbnail
        self.cover_toggle_btn.active = self.embed_thumbnail
        self.cover_toggle_btn.text = f"Cover Art: {'ON' if self.embed_thumbnail else 'OFF'}"

    def _refresh_compatibility_preview(self):
        if hasattr(self, "compat_label"):
            v = self.selected_video
            a = self.selected_audio
            if v and v.is_video_only and a:
                decision = choose_output_container(v, a, prefer_mp4=self.manager.settings.prefer_mp4_compatible)
                total = (v.estimated_size or 0) + (a.estimated_size or 0)
                sz = f" • Est. {format_bytes(total)}" if total > 0 else ""
                self.compat_label.text = (
                    f"Output: {decision.container.upper()}{sz}\n"
                    f"Video: {v.resolution_label} ({v.codec_short})  +  Audio: {a.language_name} ({a.codec_short})\n"
                    f"{decision.explanation}"
                )
            elif v and v.has_audio and a:
                decision = choose_output_container(v, a, prefer_mp4=self.manager.settings.prefer_mp4_compatible)
                self.compat_label.text = (
                    f"Progressive stream selected ({v.resolution_label}). "
                    f"Tap 'Download Video (Merged)' to merge with {a.language_name} audio into {decision.container.upper()}, "
                    f"or 'Video Only' to keep original {v.ext.upper()} as-is."
                )
            elif v:
                sz = f" • Est. {format_bytes(v.estimated_size)}" if v.estimated_size else ""
                self.compat_label.text = f"Selected: {v.resolution_label} ({v.codec_short}, {v.ext.upper()}){sz}"
            else:
                self.compat_label.text = "Select a video resolution above."

        if hasattr(self, "audio_summary_label"):
            a = self.selected_audio
            q_label = "Best available" if self.selected_audio_quality == "best" else f"{self.selected_audio_quality} kbps"
            if self.selected_audio_format == "wav":
                q_label = "Lossless 48kHz PCM"
            if a:
                self.audio_summary_label.text = (
                    f"Source: {a.language_name} ({a.language_code}) • {a.codec_short} "
                    f"• {int(round(a.bitrate_kbps))} kbps\n" if a.bitrate_kbps else f"Source: {a.language_name} ({a.language_code}) • {a.codec_short}\n"
                ) + f"Output: {self.selected_audio_format.upper()} ({q_label}) -> Saved directly to Downloads"
            else:
                self.audio_summary_label.text = f"Output: {self.selected_audio_format.upper()} ({q_label})"

    # ---------------- Start Downloads ----------------

    def _start_video_download(self, merged: bool):
        info = self.current_info
        v = self.selected_video
        a = self.selected_audio
        if not info or not v:
            self.banner.show("Please analyze a video and select a resolution first.", level="warning")
            return

        if merged and v.is_video_only and not a:
            self.banner.show("This video resolution is video-only. Please select an audio track to merge.", level="warning")
            return

        if merged and a:
            decision = choose_output_container(v, a, prefer_mp4=self.manager.settings.prefer_mp4_compatible)
            est_total = (v.estimated_size or 0) + (a.estimated_size or 0) or None
            task = DownloadTask(
                url=info.url,
                title=info.title,
                mode=DownloadMode.VIDEO_MERGE,
                video_id=info.video_id,
                thumbnail_url=info.thumbnail_url,
                channel=info.channel,
                duration=info.duration,
                video_format_id=v.format_id,
                video_format_label=v.display_summary(),
                audio_format_id=a.format_id,
                audio_format_label=a.display_summary(),
                audio_language=f"{a.language_name} ({a.language_code})" if a.language_code != "und" else a.language_name,
                output_dir=self.manager.settings.download_dir,
                container_hint=decision.container,
            )
            self.manager.enqueue(task, video_format_obj=v, audio_format_obj=a, estimated_total_bytes=est_total)
            self.on_toast(f"Queued video merge: {v.resolution_label} + {a.language_name}", "success")
        else:
            task = DownloadTask(
                url=info.url,
                title=info.title,
                mode=DownloadMode.VIDEO_ONLY,
                video_id=info.video_id,
                thumbnail_url=info.thumbnail_url,
                channel=info.channel,
                duration=info.duration,
                video_format_id=v.format_id,
                video_format_label=v.display_summary(),
                output_dir=self.manager.settings.download_dir,
            )
            self.manager.enqueue(task, video_format_obj=v, estimated_total_bytes=v.estimated_size)
            self.on_toast(f"Queued video-only: {v.resolution_label}", "success")

        self.on_open_downloads()

    def _start_audio_download(self):
        info = self.current_info
        a = self.selected_audio
        if not info:
            self.banner.show("Please analyze a video first.", level="warning")
            return
        if not a and not info.audio_formats:
            # Allow fallback to bestaudio extraction from video/progressive stream
            fmt_id = "bestaudio/best"
            lang_label = "Default"
            est = None
        elif not a:
            self.banner.show("Please select an audio stream below.", level="warning")
            return
        else:
            fmt_id = a.format_id
            lang_label = f"{a.language_name} ({a.language_code})" if a.language_code != "und" else a.language_name
            est = a.estimated_size

        task = DownloadTask(
            url=info.url,
            title=info.title,
            mode=DownloadMode.AUDIO_ONLY,
            video_id=info.video_id,
            thumbnail_url=info.thumbnail_url,
            channel=info.channel,
            duration=info.duration,
            audio_format_id=fmt_id,
            audio_format_label=a.display_summary() if a else "Best audio",
            audio_language=lang_label,
            audio_output_format=self.selected_audio_format,
            audio_quality=self.selected_audio_quality,
            embed_metadata=self.embed_metadata,
            embed_thumbnail=self.embed_thumbnail,
            output_dir=self.manager.settings.download_dir,
        )
        self.manager.enqueue(task, audio_format_obj=a, estimated_total_bytes=est)
        self.on_toast(f"Queued {self.selected_audio_format.upper()} audio ({lang_label})", "success")
        self.on_open_downloads()
