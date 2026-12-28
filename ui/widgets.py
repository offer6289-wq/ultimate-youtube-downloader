"""Reusable modern dark-mode Kivy widgets."""

from __future__ import annotations

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.graphics import Color, Line, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from .theme import Metrics, Palette, apply_card_bg


class AutoLabel(Label):
    """Label that automatically wraps cleanly to its width and computes its exact height."""

    def __init__(self, **kwargs):
        kwargs.setdefault("color", Palette.TEXT)
        kwargs.setdefault("font_size", sp(13))
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("size_hint_y", None)
        super().__init__(**kwargs)
        self.bind(width=self._update_text_size, texture_size=self._update_height)
        self._update_text_size()

    def _update_text_size(self, *_args):
        if self.width > 0:
            self.text_size = (self.width, None)

    def _update_height(self, *_args):
        if not self.text and self.opacity == 0:
            self.height = 0
            return
        self.height = max(dp(18), self.texture_size[1] + dp(4))


class Card(BoxLayout):
    """Rounded container panel with subtle dark border."""

    def __init__(
        self,
        bg_color=Palette.CARD,
        border_color=Palette.BORDER,
        radius=Metrics.RADIUS_LG,
        border_width=1.0,
        **kwargs,
    ):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("padding", [dp(14), dp(12), dp(14), dp(12)])
        kwargs.setdefault("spacing", dp(10))
        super().__init__(**kwargs)
        self._c_bg, self._rect, self._c_border, self._border = apply_card_bg(
            self, bg_color=bg_color, border_color=border_color, radius=radius, border_width=border_width
        )

    def set_colors(self, bg_color=None, border_color=None):
        if bg_color is not None:
            self._c_bg.rgba = bg_color
        if border_color is not None:
            self._c_border.rgba = border_color


class StyledButton(ButtonBehavior, BoxLayout):
    """Clean rounded dark-mode button with press feedback."""

    text = StringProperty("")
    bg_color = ListProperty(list(Palette.SURFACE_BTN))
    pressed_color = ListProperty(list(Palette.SURFACE_BTN_PRESSED))
    border_color = ListProperty(list(Palette.BORDER_LIGHT))
    text_color = ListProperty(list(Palette.TEXT))
    active = BooleanProperty(False)
    active_bg_color = ListProperty(list(Palette.SECONDARY))

    def __init__(
        self,
        text: str = "",
        bg_color=Palette.SURFACE_BTN,
        pressed_color=Palette.SURFACE_BTN_PRESSED,
        border_color=Palette.TRANSPARENT,
        text_color=Palette.TEXT,
        font_size=sp(13),
        bold=True,
        radius=Metrics.RADIUS_MD,
        height=dp(40),
        **kwargs,
    ):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", height)
        kwargs.setdefault("padding", [dp(12), dp(4), dp(12), dp(4)])
        super().__init__(**kwargs)
        self.text = text
        self.bg_color = list(bg_color)
        self.pressed_color = list(pressed_color)
        self.border_color = list(border_color)
        self.text_color = list(text_color)

        self._c_bg, self._rect, self._c_border, self._border = apply_card_bg(
            self,
            bg_color=bg_color,
            border_color=border_color,
            radius=radius,
            border_width=1.1,
        )

        self._label = Label(
            text=text,
            color=text_color,
            font_size=font_size,
            bold=bold,
            halign="center",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        self._label.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.add_widget(self._label)

        self.bind(
            text=lambda _w, v: setattr(self._label, "text", v),
            text_color=lambda _w, v: setattr(self._label, "color", v),
            state=self._refresh_bg,
            disabled=self._refresh_bg,
            bg_color=self._refresh_bg,
            border_color=self._refresh_bg,
            active=self._refresh_bg,
        )
        self._refresh_bg()

    def _refresh_bg(self, *_args):
        if self.disabled:
            self._c_bg.rgba = (self.bg_color[0], self.bg_color[1], self.bg_color[2], 0.42)
            self._label.opacity = 0.5
        elif self.state == "down":
            self._c_bg.rgba = tuple(self.pressed_color)
            self._label.opacity = 0.92
        elif self.active:
            self._c_bg.rgba = tuple(self.active_bg_color)
            self._label.opacity = 1.0
        else:
            self._c_bg.rgba = tuple(self.bg_color)
            self._label.opacity = 1.0
        self._c_border.rgba = tuple(self.border_color)


class PrimaryButton(StyledButton):
    def __init__(self, **kwargs):
        kwargs.setdefault("bg_color", Palette.PRIMARY)
        kwargs.setdefault("pressed_color", Palette.PRIMARY_PRESSED)
        kwargs.setdefault("text_color", Palette.WHITE)
        super().__init__(**kwargs)


class SecondaryButton(StyledButton):
    def __init__(self, **kwargs):
        kwargs.setdefault("bg_color", Palette.SECONDARY)
        kwargs.setdefault("pressed_color", Palette.SECONDARY_PRESSED)
        kwargs.setdefault("text_color", Palette.WHITE)
        super().__init__(**kwargs)


class OutlineButton(StyledButton):
    def __init__(self, **kwargs):
        kwargs.setdefault("bg_color", Palette.CARD_ALT)
        kwargs.setdefault("pressed_color", Palette.CARD_HOVER)
        kwargs.setdefault("border_color", Palette.BORDER_LIGHT)
        kwargs.setdefault("text_color", Palette.TEXT)
        super().__init__(**kwargs)


class StyledTextInput(TextInput):
    """Dark-mode single-line text input with rounded border."""

    def __init__(self, **kwargs):
        kwargs.setdefault("multiline", False)
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_active", "")
        kwargs.setdefault("background_color", Palette.CARD_ALT)
        kwargs.setdefault("foreground_color", Palette.TEXT)
        kwargs.setdefault("hint_text_color", Palette.TEXT_MUTED)
        kwargs.setdefault("cursor_color", Palette.PRIMARY)
        kwargs.setdefault("selection_color", (0.23, 0.51, 0.96, 0.35))
        kwargs.setdefault("font_size", sp(13.5))
        kwargs.setdefault("padding", [dp(12), dp(11), dp(12), dp(10)])
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(42))
        super().__init__(**kwargs)
        with self.canvas.after:
            self._c_border = Color(*Palette.BORDER_LIGHT)
            self._border_line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, Metrics.RADIUS_MD),
                width=1.1,
            )
        self.bind(pos=self._sync_border, size=self._sync_border, focus=self._sync_focus)

    def _sync_border(self, *_args):
        self._border_line.rounded_rectangle = (
            self.x,
            self.y,
            self.width,
            self.height,
            Metrics.RADIUS_MD,
        )

    def _sync_focus(self, _inst, focused):
        self._c_border.rgba = Palette.BORDER_ACTIVE if focused else Palette.BORDER_LIGHT


class Badge(BoxLayout):
    """Small colored metadata pill (e.g., 'Video-only', 'MP4', 'HDR', 'Original')."""

    def __init__(self, text: str, bg_color=Palette.INFO_BG, text_color=Palette.SECONDARY, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("height", dp(22))
        kwargs.setdefault("padding", [dp(8), dp(2), dp(8), dp(2)])
        super().__init__(**kwargs)
        self._c_bg, _r, _cb, _b = apply_card_bg(
            self, bg_color=bg_color, border_color=None, radius=dp(6), border_width=0
        )
        self._lbl = Label(
            text=text,
            color=text_color,
            font_size=sp(10.5),
            bold=True,
            size_hint=(None, 1),
        )
        self._lbl.bind(texture_size=self._sync_width)
        self.add_widget(self._lbl)
        self.width = dp(52)

    def _sync_width(self, _w, s):
        self._lbl.width = s[0] + dp(2)
        self.width = s[0] + dp(18)

    def set_badge(self, text: str, bg_color, text_color):
        if self._lbl.text != text:
            self._lbl.text = text
        self._c_bg.rgba = bg_color
        self._lbl.color = text_color


class SleekProgressBar(Widget):
    """Smooth rounded progress bar with custom track and fill color."""

    value = NumericProperty(0.0)  # 0 .. 100
    bar_color = ListProperty(list(Palette.PRIMARY))
    track_color = ListProperty(list(Palette.CARD_ALT))

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(8))
        super().__init__(**kwargs)
        with self.canvas:
            self._c_track = Color(*self.track_color)
            self._track = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(4)])
            self._c_bar = Color(*self.bar_color)
            self._bar = RoundedRectangle(pos=self.pos, size=(0, self.height), radius=[dp(4)])
        self.bind(
            pos=self._redraw,
            size=self._redraw,
            value=self._redraw,
            bar_color=self._redraw,
            track_color=self._redraw,
        )

    def _redraw(self, *_args):
        r = max(dp(2), self.height / 2.0)
        self._c_track.rgba = tuple(self.track_color)
        self._track.pos = self.pos
        self._track.size = self.size
        self._track.radius = [r]

        pct = max(0.0, min(100.0, float(self.value)))
        fill_w = self.width * (pct / 100.0)
        self._c_bar.rgba = tuple(self.bar_color)
        self._bar.pos = self.pos
        self._bar.size = (fill_w if pct > 0.2 else 0, self.height)
        self._bar.radius = [r]


class StatusBanner(BoxLayout):
    """Inline error / warning / info / success banner."""

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("padding", [dp(12), dp(9), dp(12), dp(9)])
        kwargs.setdefault("spacing", dp(8))
        super().__init__(**kwargs)
        self._visible = False
        self._c_bg, _r, self._c_border, _b = apply_card_bg(
            self, bg_color=Palette.DANGER_BG, border_color=Palette.DANGER, radius=Metrics.RADIUS_MD
        )
        self._label = AutoLabel(text="", color=Palette.TEXT, font_size=sp(12.5), height=0)
        self._label.bind(height=self._sync_banner_height)
        self.add_widget(self._label)
        self.hide()

    def _sync_banner_height(self, _w, h):
        if self._visible:
            self.height = max(dp(38), h + dp(18))

    def show(self, message: str, level: str = "error"):
        if level == "success":
            bg, brd, fg = Palette.SUCCESS_BG, Palette.SUCCESS, Palette.SUCCESS
        elif level == "warning":
            bg, brd, fg = Palette.WARNING_BG, Palette.WARNING, Palette.WARNING
        elif level == "info":
            bg, brd, fg = Palette.INFO_BG, Palette.SECONDARY, Palette.TEXT
        else:
            bg, brd, fg = Palette.DANGER_BG, Palette.DANGER, Palette.TEXT

        self._visible = True
        self.padding = [dp(12), dp(9), dp(12), dp(9)]
        self._c_bg.rgba = bg
        self._c_border.rgba = brd
        self._label.color = fg
        self._label.opacity = 1.0
        self._label.disabled = False
        self._label.text = message
        self._label.texture_update()
        self.opacity = 1.0
        self.disabled = False
        self.size_hint_y = None
        self.height = max(dp(38), self._label.texture_size[1] + dp(22))

    def hide(self):
        self._visible = False
        self.opacity = 0.0
        self.disabled = True
        self.padding = [0, 0, 0, 0]
        self._label.text = ""
        self._label.opacity = 0.0
        self._label.height = 0
        self.size_hint_y = None
        self.height = 0

    def on_touch_down(self, touch):
        if not self._visible or self.opacity == 0 or self.height <= 0:
            return False
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if not self._visible or self.opacity == 0 or self.height <= 0:
            return False
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if not self._visible or self.opacity == 0 or self.height <= 0:
            return False
        return super().on_touch_up(touch)


class SelectableRow(ButtonBehavior, BoxLayout):
    """Selectable stream card row used for video resolutions and audio languages."""

    selected = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(56))
        kwargs.setdefault("padding", [dp(12), dp(8), dp(12), dp(8)])
        kwargs.setdefault("spacing", dp(10))
        super().__init__(**kwargs)
        self._c_bg, _r, self._c_border, _b = apply_card_bg(
            self,
            bg_color=Palette.CARD_ALT,
            border_color=Palette.BORDER,
            radius=Metrics.RADIUS_MD,
            border_width=1.2,
        )
        self.bind(selected=self._update_style, state=self._update_style)

    def _update_style(self, *_args):
        if self.selected:
            self._c_bg.rgba = Palette.SELECTED_BG
            self._c_border.rgba = Palette.BORDER_ACTIVE
        elif self.state == "down":
            self._c_bg.rgba = Palette.CARD_HOVER
            self._c_border.rgba = Palette.BORDER_LIGHT
        else:
            self._c_bg.rgba = Palette.CARD_ALT
            self._c_border.rgba = Palette.BORDER


class ToastBar(BoxLayout):
    """Transient bottom toast notification (never intercepts touch events)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint", (0.9, None))
        kwargs.setdefault("height", dp(44))
        kwargs.setdefault("padding", [dp(16), dp(8), dp(16), dp(8)])
        kwargs.setdefault("pos_hint", {"center_x": 0.5, "y": 0.03})
        super().__init__(**kwargs)
        self._c_bg, _r, self._c_border, _b = apply_card_bg(
            self, bg_color=Palette.CARD_HOVER, border_color=Palette.BORDER_LIGHT, radius=dp(12)
        )
        self._label = Label(
            text="",
            color=Palette.TEXT,
            font_size=sp(13),
            bold=True,
            halign="center",
            valign="middle",
        )
        self._label.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.add_widget(self._label)
        self.opacity = 0.0
        self._ev = None

    def on_touch_down(self, touch):
        return False

    def on_touch_move(self, touch):
        return False

    def on_touch_up(self, touch):
        return False

    def show_message(self, message: str, level: str = "info", duration: float = 3.0):
        if level == "success":
            self._c_border.rgba = Palette.SUCCESS
        elif level == "error":
            self._c_border.rgba = Palette.DANGER
        elif level == "warning":
            self._c_border.rgba = Palette.WARNING
        else:
            self._c_border.rgba = Palette.SECONDARY

        self._label.text = message
        Animation.cancel_all(self)
        self.opacity = 1.0
        if self._ev:
            self._ev.cancel()
        self._ev = Clock.schedule_once(lambda _dt: Animation(opacity=0.0, duration=0.35).start(self), duration)


def show_info_dialog(title: str, body: str, ok_text: str = "OK") -> Popup:
    """Display a clean dark-mode modal message dialog."""
    content = BoxLayout(orientation="vertical", padding=[dp(16), dp(14)], spacing=dp(12))
    apply_card_bg(content, bg_color=Palette.CARD, border_color=Palette.BORDER_LIGHT, radius=Metrics.RADIUS_LG)
    lbl = AutoLabel(text=body, color=Palette.TEXT, font_size=sp(13))
    content.add_widget(lbl)
    btn_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
    btn_row.add_widget(Widget())
    ok_btn = SecondaryButton(text=ok_text, size_hint_x=None, width=dp(110), height=dp(38))
    btn_row.add_widget(ok_btn)
    content.add_widget(btn_row)

    popup = Popup(
        title=title,
        title_color=Palette.TEXT,
        title_size=sp(15),
        content=content,
        size_hint=(0.86, None),
        height=dp(240),
        separator_color=Palette.BORDER,
        background="",
        background_color=(0, 0, 0, 0.72),
        auto_dismiss=True,
    )
    ok_btn.bind(on_release=popup.dismiss)
    popup.open()
    return popup


def show_text_input_dialog(title: str, hint: str, initial: str, on_confirm) -> Popup:
    """Dark-mode prompt dialog for configuring a path or folder on desktop."""
    content = BoxLayout(orientation="vertical", padding=[dp(16), dp(14)], spacing=dp(12))
    apply_card_bg(content, bg_color=Palette.CARD, border_color=Palette.BORDER_LIGHT, radius=Metrics.RADIUS_LG)
    ti = StyledTextInput(text=initial, hint_text=hint)
    content.add_widget(ti)
    btn_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
    btn_row.add_widget(Widget())
    cancel_btn = OutlineButton(text="Cancel", size_hint_x=None, width=dp(100), height=dp(38))
    save_btn = SecondaryButton(text="Save", size_hint_x=None, width=dp(110), height=dp(38))
    btn_row.add_widget(cancel_btn)
    btn_row.add_widget(save_btn)
    content.add_widget(btn_row)

    popup = Popup(
        title=title,
        title_color=Palette.TEXT,
        title_size=sp(15),
        content=content,
        size_hint=(0.88, None),
        height=dp(180),
        separator_color=Palette.BORDER,
        background="",
        background_color=(0, 0, 0, 0.72),
        auto_dismiss=True,
    )
    cancel_btn.bind(on_release=popup.dismiss)

    def _confirm(_btn):
        popup.dismiss()
        on_confirm(ti.text.strip())

    save_btn.bind(on_release=_confirm)
    popup.open()
    return popup
