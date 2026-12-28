"""Settings & Dependencies View: dependency checker, yt-dlp updater, Downloads folder & Android SAF."""

from __future__ import annotations

import threading
from typing import Callable

from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.stacklayout import StackLayout

from core.constants import ANDROID_DOWNLOAD_DIR, SUPPORTED_AUDIO_OUTPUT_FORMATS, is_android
from core.dependency_manager import check_dependencies, update_ytdlp
from core.manager import DownloadManager
from core.models import DependencyStatus
from core.storage import check_free_space, resolve_download_dir, show_file_location
from core.utils import format_bytes

from ..theme import Palette
from ..widgets import (
    AutoLabel,
    Badge,
    Card,
    OutlineButton,
    PrimaryButton,
    SecondaryButton,
    StatusBanner,
    StyledButton,
    show_info_dialog,
    show_text_input_dialog,
)


class SettingsView(BoxLayout):
    """Dependencies checker, yt-dlp updater, storage/SAF controls, and preferences."""

    def __init__(self, manager: DownloadManager, on_toast: Callable[[str, str], None], **kwargs):
        kwargs.setdefault("orientation", "vertical")
        super().__init__(**kwargs)
        self.manager = manager
        self.on_toast = on_toast
        self._updating = False

        self._build_ui()
        self.run_dep_check()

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
        hdr = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(52), spacing=dp(2))
        hdr.add_widget(AutoLabel(text="Settings & Dependencies", font_size=sp(21), bold=True, color=Palette.TEXT))
        hdr.add_widget(
            AutoLabel(
                text="Verify Python, yt-dlp, FFmpeg, Android permissions, and Downloads folder configuration",
                font_size=sp(12.5),
                color=Palette.TEXT_SECONDARY,
            )
        )
        self.content.add_widget(hdr)

        # ---- 1. Dependency Checker Card ----
        dep_card = Card(size_hint_y=None)
        dep_card.bind(minimum_height=dep_card.setter("height"))
        dep_card.add_widget(
            AutoLabel(text="SYSTEM DEPENDENCIES", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED)
        )
        self.dep_status_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6))
        self.dep_status_box.bind(minimum_height=self.dep_status_box.setter("height"))
        self.dep_status_box.add_widget(AutoLabel(text="Checking environment...", color=Palette.TEXT_SECONDARY))
        dep_card.add_widget(self.dep_status_box)

        self.dep_banner = StatusBanner()
        dep_card.add_widget(self.dep_banner)

        dep_btns = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        self.recheck_btn = OutlineButton(text="Re-check", size_hint_x=0.45, height=dp(40))
        self.recheck_btn.bind(on_release=lambda _b: self.run_dep_check())
        self.update_ytdlp_btn = PrimaryButton(text="Update yt-dlp", size_hint_x=0.55, height=dp(40))
        self.update_ytdlp_btn.bind(on_release=lambda _b: self._update_ytdlp())
        dep_btns.add_widget(self.recheck_btn)
        dep_btns.add_widget(self.update_ytdlp_btn)
        dep_card.add_widget(dep_btns)

        install_btn = OutlineButton(text="View Dependency Install Instructions", height=dp(36), font_size=sp(12))
        install_btn.bind(on_release=lambda _b: self._show_install_instructions())
        dep_card.add_widget(install_btn)
        self.content.add_widget(dep_card)

        # ---- 2. Storage & Downloads Folder Card ----
        storage_card = Card(size_hint_y=None)
        storage_card.bind(minimum_height=storage_card.setter("height"))
        storage_card.add_widget(
            AutoLabel(text="DOWNLOADS FOLDER & STORAGE", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED)
        )
        self.storage_path_lbl = AutoLabel(text="", font_size=sp(13), bold=True, color=Palette.TEXT)
        self.storage_free_lbl = AutoLabel(text="", font_size=sp(12), color=Palette.TEXT_SECONDARY)
        storage_card.add_widget(self.storage_path_lbl)
        storage_card.add_widget(self.storage_free_lbl)

        st_btns = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        change_btn = SecondaryButton(
            text="Pick Folder (SAF)" if is_android() else "Change Folder",
            size_hint_x=0.55,
            height=dp(40),
        )
        change_btn.bind(on_release=lambda _b: self._pick_folder())
        open_dl_btn = OutlineButton(text="Open Folder", size_hint_x=0.45, height=dp(40))
        open_dl_btn.bind(on_release=lambda _b: self._open_downloads_dir())
        st_btns.add_widget(change_btn)
        st_btns.add_widget(open_dl_btn)
        storage_card.add_widget(st_btns)

        if is_android():
            perm_btn = OutlineButton(text="Grant Storage Permission", height=dp(38), font_size=sp(12))
            perm_btn.bind(on_release=lambda _b: self._request_android_perms())
            storage_card.add_widget(perm_btn)

        reset_dir_btn = OutlineButton(text="Reset to Default Downloads Folder", height=dp(34), font_size=sp(11.5))
        reset_dir_btn.bind(on_release=lambda _b: self._reset_download_dir())
        storage_card.add_widget(reset_dir_btn)

        self.content.add_widget(storage_card)
        self._refresh_storage_labels()

        # ---- 3. Download Preferences Card ----
        pref_card = Card(size_hint_y=None)
        pref_card.bind(minimum_height=pref_card.setter("height"))
        pref_card.add_widget(
            AutoLabel(text="PREFERENCES", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED)
        )

        pref_card.add_widget(
            AutoLabel(text="Default Audio Output Format", font_size=sp(12), color=Palette.TEXT_SECONDARY)
        )
        fmt_row = StackLayout(size_hint_y=None, spacing=dp(6))
        fmt_row.bind(minimum_height=fmt_row.setter("height"))
        self._def_fmt_btns = {}
        for fmt in SUPPORTED_AUDIO_OUTPUT_FORMATS:
            btn = StyledButton(
                text=fmt.upper(),
                size_hint=(None, None),
                width=dp(72),
                height=dp(34),
                font_size=sp(12),
                bg_color=Palette.CARD_ALT,
                border_color=Palette.BORDER_LIGHT,
                active=(self.manager.settings.default_audio_format == fmt),
                active_bg_color=Palette.SECONDARY,
            )
            btn.bind(on_release=lambda _b, f=fmt: self._set_default_audio_fmt(f))
            self._def_fmt_btns[fmt] = btn
            fmt_row.add_widget(btn)
        pref_card.add_widget(fmt_row)

        self.mp4_toggle = StyledButton(
            text=f"Prefer MP4-compatible merge: {'ON' if self.manager.settings.prefer_mp4_compatible else 'OFF'}",
            height=dp(38),
            font_size=sp(12.5),
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER_LIGHT,
            active=self.manager.settings.prefer_mp4_compatible,
            active_bg_color=Palette.SUCCESS,
        )
        self.mp4_toggle.bind(on_release=lambda _b: self._toggle_mp4_pref())
        pref_card.add_widget(self.mp4_toggle)
        pref_card.add_widget(
            AutoLabel(
                text="When OFF (recommended), incompatible video+audio pairs use MKV stream copy for zero quality loss. When ON, H.264+Opus converts audio to AAC inside MP4.",
                font_size=sp(11),
                color=Palette.TEXT_MUTED,
            )
        )

        self.cookies_lbl = AutoLabel(
            text=f"Cookies file (optional): {self.manager.settings.use_cookies_file or 'Not set'}",
            font_size=sp(12),
            color=Palette.TEXT_SECONDARY,
        )
        pref_card.add_widget(self.cookies_lbl)
        pref_card.add_widget(
            AutoLabel(
                text=(
                    "Members-only, private, and age-restricted videos need cookies from an "
                    "account allowed to watch them. In a browser logged in to that account, "
                    "export cookies.txt (Netscape format, e.g. 'Get cookies.txt LOCALLY' "
                    "extension on youtube.com), save it on this phone, then tap Import."
                ),
                font_size=sp(11),
                color=Palette.TEXT_MUTED,
            )
        )
        import_cookies_btn = PrimaryButton(
            text="Import Cookies File (Members-Only Videos)", height=dp(40), font_size=sp(12.5)
        )
        import_cookies_btn.bind(on_release=lambda _b: self._import_cookies())
        pref_card.add_widget(import_cookies_btn)
        cookies_btn = OutlineButton(text="Set Cookies File Path Manually", height=dp(36), font_size=sp(12))
        cookies_btn.bind(on_release=lambda _b: self._edit_cookies_path())
        pref_card.add_widget(cookies_btn)
        clear_cookies_btn = OutlineButton(text="Clear Cookies", height=dp(34), font_size=sp(11.5))
        clear_cookies_btn.bind(on_release=lambda _b: self._clear_cookies())
        pref_card.add_widget(clear_cookies_btn)

        self.content.add_widget(pref_card)

        # ---- 4. Android Compatibility Info Card ----
        android_card = Card(size_hint_y=None)
        android_card.bind(minimum_height=android_card.setter("height"))
        android_card.add_widget(
            AutoLabel(text="ANDROID COMPATIBILITY NOTES", font_size=sp(11), bold=True, color=Palette.TEXT_MUTED)
        )
        android_card.add_widget(
            AutoLabel(
                text=(
                    f"• Target Downloads folder: {ANDROID_DOWNLOAD_DIR}/\n"
                    "• Android 10+ (API 29+) saves via MediaStore.Downloads so no broad storage permission is needed.\n"
                    "• If direct access is restricted, use 'Pick Folder (SAF)' for Storage Access Framework.\n"
                    "• FFmpeg runs from nativeLibraryDir (libffmpeg.so) on Android 10+ to comply with W^X SELinux rules.\n"
                    "• Background downloads run while app is active; Android Doze mode may pause background sockets without a foreground service."
                ),
                font_size=sp(12),
                color=Palette.TEXT_SECONDARY,
            )
        )
        self.content.add_widget(android_card)

    def _refresh_storage_labels(self):
        target = resolve_download_dir(self.manager.settings.download_dir)
        if is_android() and self.manager.settings.saf_tree_uri:
            self.storage_path_lbl.text = f"SAF Folder URI active\n{self.manager.settings.saf_tree_uri}"
        else:
            self.storage_path_lbl.text = target
        self.storage_free_lbl.text = "Checking free disk space..."
        from core.async_ops import submit_io

        def _on_space(result):
            _ok, free, _needed = result
            if free >= 0:
                self.storage_free_lbl.text = f"Free disk space available: {format_bytes(free)}"
            else:
                self.storage_free_lbl.text = "Free disk space: managed by Android storage provider"

        submit_io(lambda: check_free_space(target), on_success=_on_space)

    def run_dep_check(self):
        from core.async_ops import submit_io

        submit_io(check_dependencies, on_success=self._render_dep_status)

    def _render_dep_status(self, st: DependencyStatus):
        self.dep_status_box.clear_widgets()

        def _add_row(label: str, value: str, ok: bool):
            row = BoxLayout(size_hint_y=None, spacing=dp(8))
            row.bind(minimum_height=row.setter("height"))
            row.add_widget(
                AutoLabel(text=f"{label}: {value}", font_size=sp(12.5), color=Palette.TEXT, size_hint_x=0.76)
            )
            row.add_widget(
                Badge(
                    "OK" if ok else "MISSING",
                    bg_color=Palette.SUCCESS_BG if ok else Palette.DANGER_BG,
                    text_color=Palette.SUCCESS if ok else Palette.DANGER,
                )
            )
            self.dep_status_box.add_widget(row)

        _add_row("Python", st.python_version, True)
        _add_row("yt-dlp", st.ytdlp_version, st.ytdlp_installed)
        _add_row("FFmpeg", st.ffmpeg_version[:48] + ("..." if len(st.ffmpeg_version) > 48 else ""), st.ffmpeg_installed)
        _add_row("FFprobe", st.ffprobe_path or "Not found", st.ffprobe_installed)
        _add_row("JS Runtime", st.js_runtime, st.js_runtime != "None detected")

        if st.ffmpeg_codecs:
            self.dep_status_box.add_widget(
                AutoLabel(text="FFmpeg Encoders:", font_size=sp(11.5), color=Palette.TEXT_MUTED)
            )
            codecs_row = StackLayout(size_hint_y=None, spacing=dp(6))
            codecs_row.bind(minimum_height=codecs_row.setter("height"))
            for name, ok in st.ffmpeg_codecs.items():
                codecs_row.add_widget(
                    Badge(
                        name,
                        bg_color=Palette.SUCCESS_BG if ok else Palette.DANGER_BG,
                        text_color=Palette.SUCCESS if ok else Palette.DANGER,
                    )
                )
            self.dep_status_box.add_widget(codecs_row)

        for note in st.platform_notes:
            self.dep_status_box.add_widget(
                AutoLabel(text=f"• {note}", font_size=sp(11.5), color=Palette.TEXT_SECONDARY)
            )

    def _update_ytdlp(self):
        if self._updating:
            return
        self._updating = True
        self.update_ytdlp_btn.disabled = True
        self.update_ytdlp_btn.text = "Updating..."
        self.dep_banner.show("Running yt-dlp update...", level="info")
        from core.async_ops import submit_io

        submit_io(
            update_ytdlp,
            on_success=lambda res: self._on_update_done(res[0], res[1]),
            on_error=lambda exc: self._on_update_done(False, str(exc)),
        )

    def _on_update_done(self, ok: bool, msg: str):
        self._updating = False
        self.update_ytdlp_btn.disabled = False
        self.update_ytdlp_btn.text = "Update yt-dlp"
        self.dep_banner.show(msg, level="success" if ok else "warning")
        if ok:
            self.run_dep_check()
            self.on_toast("yt-dlp updated!", "success")

    def _show_install_instructions(self):
        body = (
            "Linux (Ubuntu/Debian):\n"
            "  sudo apt update && sudo apt install ffmpeg\n"
            "  pip install --upgrade yt-dlp kivy mutagen requests pillow\n\n"
            "macOS:\n"
            "  brew install ffmpeg\n"
            "  pip3 install --upgrade yt-dlp kivy mutagen requests pillow\n\n"
            "Windows:\n"
            "  winget install Gyan.FFmpeg\n"
            "  pip install --upgrade yt-dlp kivy mutagen requests pillow\n\n"
            "Android APK:\n"
            "  See android/ANDROID_SETUP.md and buildozer.spec to bundle "
            "Python, yt-dlp, Kivy, and arm64-v8a libffmpeg.so."
        )
        show_info_dialog("Installation Instructions", body)

    def _pick_folder(self):
        if is_android():
            from core.android_bridge import launch_saf_folder_picker

            def _on_uri(uri: str):
                self.manager.settings.saf_tree_uri = uri
                self.manager.save_settings()
                Clock.schedule_once(lambda _dt: self._refresh_storage_labels(), 0)
                Clock.schedule_once(lambda _dt: self.on_toast("SAF folder saved!", "success"), 0)

            started = launch_saf_folder_picker(_on_uri)
            if not started:
                self.on_toast("Could not open Android folder picker.", "error")
            return

        def _save_path(path: str):
            if not path:
                return
            self.manager.settings.download_dir = path
            self.manager.save_settings()
            self._refresh_storage_labels()
            self.on_toast(f"Downloads folder updated.", "success")

        show_text_input_dialog(
            title="Set Downloads Folder",
            hint="/path/to/Downloads",
            initial=self.manager.settings.download_dir,
            on_confirm=_save_path,
        )

    def _reset_download_dir(self):
        self.manager.settings.download_dir = ""
        self.manager.settings.saf_tree_uri = ""
        self.manager.save_settings()
        self._refresh_storage_labels()
        self.on_toast("Reset to default Downloads folder.", "info")

    def _open_downloads_dir(self):
        ok, err = show_file_location(resolve_download_dir(self.manager.settings.download_dir))
        if not ok:
            self.on_toast(err or "Could not open Downloads folder.", "error")

    def _request_android_perms(self):
        from core.android_bridge import request_storage_permissions

        def _done(all_ok: bool, denied: list[str]):
            msg = "Permissions granted." if all_ok else f"Denied: {', '.join(denied)}"
            Clock.schedule_once(lambda _dt: self.on_toast(msg, "success" if all_ok else "warning"), 0)

        request_storage_permissions(_done)

    def _set_default_audio_fmt(self, fmt: str):
        self.manager.settings.default_audio_format = fmt
        self.manager.save_settings()
        for f, btn in self._def_fmt_btns.items():
            btn.active = f == fmt
        self.on_toast(f"Default audio format: {fmt.upper()}", "info")

    def _toggle_mp4_pref(self):
        new_val = not self.manager.settings.prefer_mp4_compatible
        self.manager.settings.prefer_mp4_compatible = new_val
        self.manager.save_settings()
        self.mp4_toggle.active = new_val
        self.mp4_toggle.text = f"Prefer MP4-compatible merge: {'ON' if new_val else 'OFF'}"

    def _import_cookies(self):
        if is_android():
            from core.android_bridge import launch_cookies_file_picker

            def _done(path: str, error: str):
                def _apply(_dt):
                    if path:
                        self.manager.settings.use_cookies_file = path
                        self.manager.save_settings()
                        self.cookies_lbl.text = f"Cookies file (optional): {path}"
                        self.on_toast("Cookies imported! Now analyze the members-only video.", "success")
                    else:
                        self.on_toast(error or "Cookies import failed.", "error")

                Clock.schedule_once(_apply, 0)

            if not launch_cookies_file_picker(_done):
                self.on_toast("Could not open Android file picker.", "error")
            return
        # Desktop: pick by path, validate, and copy into the app data dir.
        def _save_path(path: str):
            if not path:
                return
            try:
                import os

                from core.cookies import import_cookies_file

                dest_dir = os.path.join(os.path.expanduser("~"), ".ultimate_youtube_downloader")
                dest = import_cookies_file(path, dest_dir)
            except Exception as exc:
                self.on_toast(str(exc), "error")
                return
            self.manager.settings.use_cookies_file = dest
            self.manager.save_settings()
            self.cookies_lbl.text = f"Cookies file (optional): {dest}"
            self.on_toast("Cookies imported! Now analyze the members-only video.", "success")

        show_text_input_dialog(
            title="Import Cookies File (Netscape cookies.txt)",
            hint="/path/to/cookies.txt",
            initial="",
            on_confirm=_save_path,
        )

    def _clear_cookies(self):
        self.manager.settings.use_cookies_file = ""
        self.manager.save_settings()
        self.cookies_lbl.text = "Cookies file (optional): Not set"
        self.on_toast("Cookies cleared.", "info")

    def _edit_cookies_path(self):
        def _save_cookies(path: str):
            self.manager.settings.use_cookies_file = path
            self.manager.save_settings()
            self.cookies_lbl.text = f"Cookies file (optional): {path or 'Not set'}"
            self.on_toast("Cookies setting updated.", "info")

        show_text_input_dialog(
            title="Cookies File Path (Netscape format)",
            hint="/path/to/cookies.txt (leave blank to clear)",
            initial=self.manager.settings.use_cookies_file,
            on_confirm=_save_cookies,
        )
