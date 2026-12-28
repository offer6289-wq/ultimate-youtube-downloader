"""Responsive dark-mode Kivy application shell (desktop sidebar + mobile bottom bar)."""

from __future__ import annotations

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.screenmanager import NoTransition, Screen, ScreenManager
from kivy.uix.widget import Widget

from core.constants import APP_NAME, APP_VERSION, is_android
from core.manager import DownloadManager
from core.storage import resolve_download_dir

from .theme import Metrics, Palette, apply_card_bg
from .views.analyze_view import AnalyzeView
from .views.downloads_view import DownloadsView
from .views.settings_view import SettingsView
from .widgets import AutoLabel, StyledButton, ToastBar


class UltimateDownloaderApp(App):
    title = APP_NAME

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.manager = DownloadManager()
        self._current_tab = "analyze"
        self._is_wide: bool | None = None
        self._nav_buttons: dict[str, list[StyledButton]] = {"analyze": [], "downloads": [], "settings": []}

    def build(self):
        Window.clearcolor = Palette.BG
        if is_android():
            Window.softinput_mode = "below_target"
        else:
            Window.size = (1040, 740)
            Window.minimum_width = 360
            Window.minimum_height = 520

        self.root_float = FloatLayout()
        with self.root_float.canvas.before:
            Color(*Palette.BG)
            self._bg_rect = Rectangle(pos=(0, 0), size=Window.size)
        self.root_float.bind(size=self._sync_bg, pos=self._sync_bg)

        self.shell = BoxLayout(orientation="horizontal")
        self.root_float.add_widget(self.shell)

        # ---- Sidebar (visible on desktop / tablet landscape) ----
        self.sidebar = BoxLayout(
            orientation="vertical",
            size_hint_x=None,
            width=dp(210),
            padding=[dp(14), dp(18), dp(14), dp(14)],
            spacing=dp(10),
        )
        with self.sidebar.canvas.before:
            Color(*Palette.SIDEBAR)
            self._sb_rect = Rectangle(pos=self.sidebar.pos, size=self.sidebar.size)
            Color(*Palette.BORDER)
            self._sb_line = Rectangle(pos=(self.sidebar.right - 1, self.sidebar.y), size=(1, self.sidebar.height))
        self.sidebar.bind(pos=self._sync_sb, size=self._sync_sb)

        # Branding block
        brand_box = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(58), spacing=dp(2))
        brand_dot_row = BoxLayout(size_hint_y=None, height=dp(26), spacing=dp(8))
        dot = BoxLayout(size_hint=(None, None), size=(dp(12), dp(22)))
        apply_card_bg(dot, bg_color=Palette.PRIMARY, border_color=None, radius=dp(4), border_width=0)
        brand_dot_row.add_widget(dot)
        b_title = Label(
            text="Ultimate YTDL",
            color=Palette.TEXT,
            font_size=sp(17),
            bold=True,
            halign="left",
            valign="middle",
        )
        b_title.bind(size=lambda w, s: setattr(w, "text_size", s))
        brand_dot_row.add_widget(b_title)
        brand_box.add_widget(brand_dot_row)
        brand_box.add_widget(
            AutoLabel(text=f"v{APP_VERSION} • yt-dlp + FFmpeg", font_size=sp(10.5), color=Palette.TEXT_MUTED)
        )
        self.sidebar.add_widget(brand_box)

        self.sidebar.add_widget(Widget(size_hint_y=None, height=dp(6)))

        for key, label in (("analyze", "Analyze & Download"), ("downloads", "Downloads"), ("settings", "Settings & Deps")):
            btn = StyledButton(
                text=label,
                height=dp(42),
                font_size=sp(13),
                bg_color=Palette.TRANSPARENT,
                pressed_color=Palette.CARD_HOVER,
                border_color=Palette.TRANSPARENT,
                active=(key == "analyze"),
                active_bg_color=Palette.PRIMARY if key == "analyze" else Palette.SECONDARY,
                radius=Metrics.RADIUS_MD,
            )
            btn.bind(on_release=lambda _b, k=key: self.switch_tab(k))
            self._nav_buttons[key].append(btn)
            self.sidebar.add_widget(btn)

        self.sidebar.add_widget(Widget())
        dl_hint = resolve_download_dir(self.manager.settings.download_dir)
        self.sidebar.add_widget(
            AutoLabel(
                text="SAVE TARGET",
                font_size=sp(9.5),
                bold=True,
                color=Palette.TEXT_MUTED,
            )
        )
        self.sidebar_path_lbl = AutoLabel(
            text=dl_hint,
            font_size=sp(10.5),
            color=Palette.TEXT_SECONDARY,
        )
        self.sidebar.add_widget(self.sidebar_path_lbl)

        # ---- Main area (compact top bar on mobile + screen manager + bottom nav on mobile) ----
        self.main_col = BoxLayout(orientation="vertical")

        self.mobile_topbar = BoxLayout(
            size_hint_y=None,
            height=dp(48),
            padding=[dp(14), dp(8), dp(14), dp(8)],
            spacing=dp(8),
        )
        with self.mobile_topbar.canvas.before:
            Color(*Palette.SIDEBAR)
            self._mt_rect = Rectangle(pos=self.mobile_topbar.pos, size=self.mobile_topbar.size)
            Color(*Palette.BORDER)
            self._mt_line = Rectangle(pos=self.mobile_topbar.pos, size=(self.mobile_topbar.width, 1))
        self.mobile_topbar.bind(pos=self._sync_mt, size=self._sync_mt)
        m_dot = BoxLayout(size_hint=(None, None), size=(dp(8), dp(22)), pos_hint={"center_y": 0.5})
        apply_card_bg(m_dot, bg_color=Palette.PRIMARY, border_color=None, radius=dp(4), border_width=0)
        self.mobile_topbar.add_widget(m_dot)
        mt_lbl = Label(
            text="Ultimate YouTube Downloader",
            color=Palette.TEXT,
            font_size=sp(15.5),
            bold=True,
            halign="left",
            valign="middle",
        )
        mt_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.mobile_topbar.add_widget(mt_lbl)
        self.main_col.add_widget(self.mobile_topbar)

        self.sm = ScreenManager(transition=NoTransition())
        self.analyze_view = AnalyzeView(
            manager=self.manager,
            on_toast=self.show_toast,
            on_open_downloads=lambda: self.switch_tab("downloads"),
        )
        self.downloads_view = DownloadsView(
            manager=self.manager,
            on_toast=self.show_toast,
            on_redownload=self._reanalyze_url,
        )
        self.settings_view = SettingsView(
            manager=self.manager,
            on_toast=self.show_toast,
        )

        for name, view in (
            ("analyze", self.analyze_view),
            ("downloads", self.downloads_view),
            ("settings", self.settings_view),
        ):
            scr = Screen(name=name)
            scr.add_widget(view)
            self.sm.add_widget(scr)
        self.main_col.add_widget(self.sm)

        # ---- Bottom Nav (visible on mobile / portrait) ----
        self.bottom_nav = BoxLayout(
            size_hint_y=None,
            height=dp(56),
            padding=[dp(8), dp(6), dp(8), dp(8)],
            spacing=dp(6),
        )
        with self.bottom_nav.canvas.before:
            Color(*Palette.SIDEBAR)
            self._bn_rect = Rectangle(pos=self.bottom_nav.pos, size=self.bottom_nav.size)
            Color(*Palette.BORDER)
            self._bn_line = Rectangle(pos=(self.bottom_nav.x, self.bottom_nav.top - 1), size=(self.bottom_nav.width, 1))
        self.bottom_nav.bind(pos=self._sync_bn, size=self._sync_bn)

        for key, label in (("analyze", "Analyze"), ("downloads", "Downloads"), ("settings", "Settings")):
            btn = StyledButton(
                text=label,
                height=dp(42),
                font_size=sp(12.5),
                bg_color=Palette.TRANSPARENT,
                pressed_color=Palette.CARD_HOVER,
                border_color=Palette.TRANSPARENT,
                active=(key == "analyze"),
                active_bg_color=Palette.PRIMARY if key == "analyze" else Palette.SECONDARY,
                radius=Metrics.RADIUS_MD,
            )
            btn.bind(on_release=lambda _b, k=key: self.switch_tab(k))
            self._nav_buttons[key].append(btn)
            self.bottom_nav.add_widget(btn)

        self.main_col.add_widget(self.bottom_nav)

        self.shell.add_widget(self.sidebar)
        self.shell.add_widget(self.main_col)

        # Toast overlay
        self.toast = ToastBar()
        self.root_float.add_widget(self.toast)

        # Responsive layout listener + badge updates
        Window.bind(size=self._on_window_resize)
        self._apply_responsive_layout(Window.width)
        self.manager.add_listener(lambda: Clock.schedule_once(lambda _dt: self._update_nav_badges(), 0))
        Clock.schedule_once(lambda _dt: self._prewarm_background(), 0.25)
        return self.root_float

    def _prewarm_background(self):
        """Extract bundled FFmpeg libs and warm up yt-dlp import strictly off the UI thread."""
        from core.async_ops import submit_io

        def _warm():
            if is_android():
                try:
                    from core.android_bridge import ensure_android_ffmpeg_ready

                    ensure_android_ffmpeg_ready()
                except Exception:
                    pass
            try:
                import yt_dlp  # noqa: F401
            except Exception:
                pass

        submit_io(_warm)

    def _sync_bg(self, inst, _val):
        self._bg_rect.pos = inst.pos
        self._bg_rect.size = inst.size

    def _sync_sb(self, inst, _val):
        self._sb_rect.pos = inst.pos
        self._sb_rect.size = inst.size
        self._sb_line.pos = (inst.right - 1, inst.y)
        self._sb_line.size = (1, inst.height)

    def _sync_mt(self, inst, _val):
        self._mt_rect.pos = inst.pos
        self._mt_rect.size = inst.size
        self._mt_line.pos = inst.pos
        self._mt_line.size = (inst.width, 1)

    def _sync_bn(self, inst, _val):
        self._bn_rect.pos = inst.pos
        self._bn_rect.size = inst.size
        self._bn_line.pos = (inst.x, inst.top - 1)
        self._bn_line.size = (inst.width, 1)

    def _on_window_resize(self, _win, size):
        self._apply_responsive_layout(size[0])

    def _apply_responsive_layout(self, width: float):
        wide = width >= Metrics.BREAKPOINT_WIDE
        if self._is_wide == wide:
            return
        self._is_wide = wide
        if wide:
            if self.sidebar.parent is None:
                self.shell.add_widget(self.sidebar, index=1)
            self.sidebar.opacity = 1.0
            self.sidebar.disabled = False
            self.sidebar.width = dp(210)
            if self.mobile_topbar.parent is not None:
                self.main_col.remove_widget(self.mobile_topbar)
            if self.bottom_nav.parent is not None:
                self.main_col.remove_widget(self.bottom_nav)
        else:
            if self.sidebar.parent is not None:
                self.shell.remove_widget(self.sidebar)
            if self.mobile_topbar.parent is None:
                self.main_col.add_widget(self.mobile_topbar, index=len(self.main_col.children))
            self.mobile_topbar.opacity = 1.0
            self.mobile_topbar.height = dp(48)
            self.mobile_topbar.disabled = False
            if self.bottom_nav.parent is None:
                self.main_col.add_widget(self.bottom_nav, index=0)
            self.bottom_nav.opacity = 1.0
            self.bottom_nav.height = dp(56)
            self.bottom_nav.disabled = False

    def switch_tab(self, tab_name: str):
        self._current_tab = tab_name
        self.sm.current = tab_name
        for key, buttons in self._nav_buttons.items():
            for btn in buttons:
                btn.active = key == tab_name
                btn.active_bg_color = list(Palette.PRIMARY if key == "analyze" else Palette.SECONDARY)
        self.downloads_view.set_visible(tab_name == "downloads")
        if tab_name == "settings":
            self.settings_view._refresh_storage_labels()
            self.sidebar_path_lbl.text = resolve_download_dir(self.manager.settings.download_dir)

    def _update_nav_badges(self):
        active = self.manager.get_active_count()
        dl_label_wide = f"Downloads ({active})" if active > 0 else "Downloads"
        btns = self._nav_buttons.get("downloads", [])
        for btn in btns:
            btn.text = dl_label_wide
        self.sidebar_path_lbl.text = resolve_download_dir(self.manager.settings.download_dir)

    def _reanalyze_url(self, url: str):
        self.switch_tab("analyze")
        self.analyze_view.prefill_and_analyze(url)

    def show_toast(self, message: str, level: str = "info"):
        Clock.schedule_once(lambda _dt: self.toast.show_message(message, level=level), 0)

    def on_stop(self):
        from core.async_ops import shutdown_io

        self.manager.shutdown()
        shutdown_io()
