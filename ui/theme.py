"""Modern dark-mode design tokens and canvas helper utilities for Kivy."""

from __future__ import annotations

from kivy.graphics import Color, Line, RoundedRectangle
from kivy.metrics import dp


def hex_rgba(hex_color: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_color.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (r, g, b, alpha)


class Palette:
    BG = hex_rgba("#0B0F17")
    SIDEBAR = hex_rgba("#0F1522")
    CARD = hex_rgba("#141B29")
    CARD_ALT = hex_rgba("#1A2334")
    CARD_HOVER = hex_rgba("#202B40")
    SELECTED_BG = hex_rgba("#162B49")

    BORDER = hex_rgba("#243047")
    BORDER_LIGHT = hex_rgba("#31405C")
    BORDER_ACTIVE = hex_rgba("#3B82F6")

    PRIMARY = hex_rgba("#FF3B5C")
    PRIMARY_PRESSED = hex_rgba("#D92646")
    SECONDARY = hex_rgba("#3B82F6")
    SECONDARY_PRESSED = hex_rgba("#2563EB")
    SURFACE_BTN = hex_rgba("#1F2A3E")
    SURFACE_BTN_PRESSED = hex_rgba("#2A3852")

    SUCCESS = hex_rgba("#22C55E")
    SUCCESS_BG = hex_rgba("#122B22")
    WARNING = hex_rgba("#F59E0B")
    WARNING_BG = hex_rgba("#2E2312")
    DANGER = hex_rgba("#EF4444")
    DANGER_BG = hex_rgba("#32161B")
    INFO_BG = hex_rgba("#13233C")

    TEXT = hex_rgba("#F1F5F9")
    TEXT_SECONDARY = hex_rgba("#94A3B8")
    TEXT_MUTED = hex_rgba("#64748B")
    WHITE = (1.0, 1.0, 1.0, 1.0)
    TRANSPARENT = (0.0, 0.0, 0.0, 0.0)


class Metrics:
    RADIUS_SM = dp(6)
    RADIUS_MD = dp(10)
    RADIUS_LG = dp(14)
    PAD_XS = dp(4)
    PAD_SM = dp(8)
    PAD_MD = dp(14)
    PAD_LG = dp(18)
    BREAKPOINT_WIDE = dp(760)


def apply_card_bg(
    widget,
    bg_color=Palette.CARD,
    border_color=Palette.BORDER,
    radius=Metrics.RADIUS_LG,
    border_width=1.0,
):
    """Attach a dynamic rounded background + optional subtle border to any Kivy widget."""
    with widget.canvas.before:
        c_bg = Color(*bg_color)
        rect = RoundedRectangle(pos=widget.pos, size=widget.size, radius=[radius])
        c_border = Color(*border_color) if border_color else Color(0, 0, 0, 0)
        border = Line(
            rounded_rectangle=(widget.x, widget.y, widget.width, widget.height, radius),
            width=border_width,
        )

    def _sync(*_args):
        rect.pos = widget.pos
        rect.size = widget.size
        border.rounded_rectangle = (widget.x, widget.y, widget.width, widget.height, radius)

    widget.bind(pos=_sync, size=_sync)
    return c_bg, rect, c_border, border
