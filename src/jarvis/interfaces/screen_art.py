"""Draws the small bar and the big JARVIS screen with GDI+, which is part of Windows.

Only pixels are made here. `screen.py` owns the window, the clicks and the timing.
All positions are in logical units; `Canvas` multiplies them by the Windows display scale.
"""

from __future__ import annotations

import ctypes
import math
from ctypes import byref, c_float, c_int, c_uint32, c_void_p
from dataclasses import dataclass, field
from typing import Any

TEAL, SOFT, WHITE = 0x2CF5DE, 0x2FB9A8, 0xE6F0F2
AMBER, RED, GREY = 0xF2B84B, 0xF26565, 0x7F8C92
SMALL, BIG = (312, 42), (650, 546)
MARGIN = 6  # Clear space around the shape, so its soft edge is not cut off.

_ICONS = {
    "settings": "\ue713", "bigger": "\ue740", "smaller": "\ue73f", "close": "\ue711",
    "keyboard": "\ue765", "mic": "\ue720", "mic_off": "\uf781", "pause": "\ue769",
    "play": "\ue768",
}


@dataclass(frozen=True)
class Button:
    name: str
    x: float
    y: float
    r: float
    icon: float  # Size of the symbol.
    round: bool = False  # Drawn with a ring around it.


SMALL_BUTTONS = (
    Button("orb", 29, 21, 16, 0), Button("bigger", 257, 21, 14, 12),
    Button("close", 290, 21, 14, 11),
)
BIG_BUTTONS = (
    Button("settings", 544, 29, 16, 15), Button("smaller", 582, 29, 16, 14),
    Button("close", 619, 29, 16, 13), Button("keyboard", 249, 466, 21, 19, True),
    Button("mic", 325, 466, 25, 24, True), Button("pause", 401, 466, 21, 17, True),
)


@dataclass
class View:
    """What to show in one picture."""

    label: str = ""
    colour: int = TEAL
    levels: tuple[float, ...] = ()  # 0..1, newest last.
    energy: float = 0.0  # 0 = resting, 1 = loud.
    phase: float = 0.0  # Seconds of movement.
    cpu: float = 0.0
    ram: float = 0.0
    cpu_line: tuple[float, ...] = ()
    paused: bool = False
    mic_off: bool = False
    hover: str = ""


class _BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("size", c_uint32), ("width", c_int), ("height", c_int), ("planes", ctypes.c_uint16),
        ("bits", ctypes.c_uint16), ("compression", c_uint32), ("image", c_uint32),
        ("x", c_int), ("y", c_int), ("used", c_uint32), ("important", c_uint32),
    ]


class _RectF(ctypes.Structure):
    _fields_ = [("x", c_float), ("y", c_float), ("w", c_float), ("h", c_float)]


class _Startup(ctypes.Structure):
    _fields_ = [("version", c_uint32), ("callback", c_void_p), ("a", c_int), ("b", c_int)]


_PARGB = 0xE200B
_lib: Any = None


def _gdiplus() -> Any:
    global _lib
    if _lib is None:
        lib = ctypes.windll.gdiplus
        token = ctypes.c_size_t()
        if lib.GdiplusStartup(byref(token), byref(_Startup(1, None, 0, 0)), None) != 0:
            raise OSError("Windows could not start its drawing part.")
        _lib = lib
    return _lib


def _argb(colour: int, alpha: float) -> c_uint32:
    return c_uint32((max(0, min(255, round(alpha * 255))) << 24) | colour)


class Canvas:
    """A picture in memory that Windows can put on the screen with see-through edges."""

    def __init__(self, width: int, height: int, scale: float) -> None:
        gdi = ctypes.windll.gdi32
        gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = c_void_p
        gdi.SelectObject.restype = c_void_p
        self.width, self.height, self.scale = width, height, scale
        info = _BitmapInfo(40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = c_void_p()
        self.dc = c_void_p(gdi.CreateCompatibleDC(None))
        self._bitmap = c_void_p(
            gdi.CreateDIBSection(self.dc, byref(info), 0, byref(self.bits), None, 0)
        )
        if not self._bitmap.value or not self.bits.value:
            gdi.DeleteDC(self.dc)
            raise OSError("Windows has no memory for the picture.")
        self._old = c_void_p(gdi.SelectObject(self.dc, self._bitmap))
        lib = self.lib = _gdiplus()
        self._image, self.g = c_void_p(), c_void_p()
        lib.GdipCreateBitmapFromScan0(
            width, height, width * 4, _PARGB, self.bits, byref(self._image)
        )
        lib.GdipGetImageGraphicsContext(self._image, byref(self.g))
        lib.GdipSetSmoothingMode(self.g, 4)
        lib.GdipSetPixelOffsetMode(self.g, 4)
        lib.GdipSetTextRenderingHint(self.g, 4)
        self._fonts: dict[tuple[str, float], tuple[c_void_p, c_void_p]] = {}
        self._formats: dict[int, c_void_p] = {}
        self.closed = False

    @property
    def nbytes(self) -> int:
        return self.width * self.height * 4

    def copy_from(self, other: Canvas) -> None:
        self.lib.GdipFlush(self.g, 1)
        ctypes.memmove(self.bits, other.bits, self.nbytes)

    def pixels(self) -> bytes:
        self.lib.GdipFlush(self.g, 1)
        return ctypes.string_at(self.bits, self.nbytes)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for font, family in self._fonts.values():
            self.lib.GdipDeleteFont(font)
            self.lib.GdipDeleteFontFamily(family)
        for form in self._formats.values():
            self.lib.GdipDeleteStringFormat(form)
        self.lib.GdipDeleteGraphics(self.g)
        self.lib.GdipDisposeImage(self._image)
        gdi = ctypes.windll.gdi32
        gdi.SelectObject(self.dc, self._old)
        gdi.DeleteObject(self._bitmap)
        gdi.DeleteDC(self.dc)

    # --- Shapes ------------------------------------------------------------------------------

    def _at(self, value: float) -> c_float:
        return c_float((value + MARGIN) * self.scale)

    def _len(self, value: float) -> c_float:
        return c_float(value * self.scale)

    def _pen(self, colour: int, alpha: float, width: float, round_ends: bool = False) -> c_void_p:
        pen = c_void_p()
        self.lib.GdipCreatePen1(_argb(colour, alpha), self._len(width), 2, byref(pen))
        if round_ends:
            self.lib.GdipSetPenLineCap197819(pen, 2, 2, 0)
        return pen

    def ring(self, x: float, y: float, r: float, colour: int, alpha: float, width: float) -> None:
        pen = self._pen(colour, alpha, width)
        self.lib.GdipDrawEllipse(
            self.g, pen, self._at(x - r), self._at(y - r), self._len(2 * r), self._len(2 * r)
        )
        self.lib.GdipDeletePen(pen)

    def arc(self, x: float, y: float, r: float, start: float, sweep: float, colour: int,
            alpha: float, width: float) -> None:
        pen = self._pen(colour, alpha, width)
        self.lib.GdipDrawArc(
            self.g, pen, self._at(x - r), self._at(y - r), self._len(2 * r), self._len(2 * r),
            c_float(start), c_float(sweep),
        )
        self.lib.GdipDeletePen(pen)

    def line(self, x1: float, y1: float, x2: float, y2: float, colour: int, alpha: float,
             width: float, *, round_ends: bool = False) -> None:
        pen = self._pen(colour, alpha, width, round_ends)
        self.lib.GdipDrawLine(
            self.g, pen, self._at(x1), self._at(y1), self._at(x2), self._at(y2)
        )
        self.lib.GdipDeletePen(pen)

    def disc(self, x: float, y: float, r: float, colour: int, alpha: float) -> None:
        brush = c_void_p()
        self.lib.GdipCreateSolidFill(_argb(colour, alpha), byref(brush))
        self.lib.GdipFillEllipse(
            self.g, brush, self._at(x - r), self._at(y - r), self._len(2 * r), self._len(2 * r)
        )
        self.lib.GdipDeleteBrush(brush)

    def glow(self, x: float, y: float, r: float, colour: int, alpha: float) -> None:
        """A soft light that fades to nothing at `r`."""
        path, brush = c_void_p(), c_void_p()
        self.lib.GdipCreatePath(0, byref(path))
        self.lib.GdipAddPathEllipse(
            path, self._at(x - r), self._at(y - r), self._len(2 * r), self._len(2 * r)
        )
        self.lib.GdipCreatePathGradientFromPath(path, byref(brush))
        self.lib.GdipSetPathGradientCenterColor(brush, _argb(colour, alpha))
        edge, count = (c_uint32 * 1)(_argb(colour, 0.0).value), c_int(1)
        self.lib.GdipSetPathGradientSurroundColorsWithCount(brush, edge, byref(count))
        self.lib.GdipFillPath(self.g, brush, path)
        self.lib.GdipDeleteBrush(brush)
        self.lib.GdipDeletePath(path)

    def panel(self, x: float, y: float, w: float, h: float, r: float, colour: int, alpha: float,
              *, edge: int = 0, edge_alpha: float = 0.0) -> None:
        """A rectangle with round corners."""
        path, d = c_void_p(), 2 * r
        self.lib.GdipCreatePath(0, byref(path))
        for cx, cy, start in (
            (x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)
        ):
            self.lib.GdipAddPathArc(
                path, self._at(cx), self._at(cy), self._len(d), self._len(d),
                c_float(start), c_float(90),
            )
        self.lib.GdipClosePathFigure(path)
        brush = c_void_p()
        self.lib.GdipCreateSolidFill(_argb(colour, alpha), byref(brush))
        self.lib.GdipFillPath(self.g, brush, path)
        self.lib.GdipDeleteBrush(brush)
        if edge_alpha:
            pen = self._pen(edge, edge_alpha, 1.0)
            self.lib.GdipDrawPath(self.g, pen, path)
            self.lib.GdipDeletePen(pen)
        self.lib.GdipDeletePath(path)

    def text(self, words: str, x: float, y: float, size: float, colour: int, alpha: float = 1.0,
             *, family: str = "Segoe UI", align: int = 0) -> None:
        """`y` is the middle of the line. align: 0 starts at x, 1 is centred on x."""
        key = (family, size)
        if key not in self._fonts:
            fam, font = c_void_p(), c_void_p()
            if self.lib.GdipCreateFontFamilyFromName(ctypes.c_wchar_p(family), None, byref(fam)):
                other = "Segoe MDL2 Assets" if "Icons" in family else "Arial"
                self.lib.GdipCreateFontFamilyFromName(ctypes.c_wchar_p(other), None, byref(fam))
            self.lib.GdipCreateFont(fam, self._len(size), 0, 2, byref(font))
            self._fonts[key] = (font, fam)
        if align not in self._formats:
            form = c_void_p()
            self.lib.GdipCreateStringFormat(0x1000, 0, byref(form))  # One line, never wrapped.
            self.lib.GdipSetStringFormatAlign(form, align)
            self.lib.GdipSetStringFormatLineAlign(form, 1)
            self._formats[align] = form
        wide = 700.0
        left = x - wide / 2 if align == 1 else x
        box = _RectF(self._at(left).value, self._at(y - 40).value, self._len(wide).value,
                     self._len(80).value)
        brush = c_void_p()
        self.lib.GdipCreateSolidFill(_argb(colour, alpha), byref(brush))
        self.lib.GdipDrawString(
            self.g, ctypes.c_wchar_p(words), -1, self._fonts[key][0], byref(box),
            self._formats[align], brush,
        )
        self.lib.GdipDeleteBrush(brush)

    def icon(self, name: str, x: float, y: float, size: float, colour: int, alpha: float) -> None:
        self.text(_ICONS[name], x, y, size, colour, alpha, family="Segoe Fluent Icons", align=1)


@dataclass
class Artist:
    """Draws one of the two shapes. Parts that never move are drawn once and copied."""

    big: bool
    scale: float
    canvas: Canvas = field(init=False)
    still: Canvas = field(init=False)
    size: tuple[int, int] = field(init=False)

    def __post_init__(self) -> None:
        w, h = BIG if self.big else SMALL
        self.size = (
            round((w + 2 * MARGIN) * self.scale), round((h + 2 * MARGIN) * self.scale)
        )
        self.canvas = Canvas(*self.size, self.scale)
        self.still = Canvas(*self.size, self.scale)
        (self._big_still if self.big else self._small_still)(self.still)

    @property
    def buttons(self) -> tuple[Button, ...]:
        return BIG_BUTTONS if self.big else SMALL_BUTTONS

    def button_at(self, px: float, py: float) -> str:
        """The button under a point given in window pixels, or ""."""
        x, y = px / self.scale - MARGIN, py / self.scale - MARGIN
        return next(
            (b.name for b in self.buttons if math.hypot(x - b.x, y - b.y) <= b.r + 2), ""
        )

    def close(self) -> None:
        self.canvas.close()
        self.still.close()

    def draw(self, view: View) -> Canvas:
        self.canvas.copy_from(self.still)
        (self._big_moving if self.big else self._small_moving)(self.canvas, view)
        for b in self.buttons:
            self._button(self.canvas, b, view)
        self.canvas.lib.GdipFlush(self.canvas.g, 1)
        return self.canvas

    # --- Small bar ---------------------------------------------------------------------------

    def _small_still(self, c: Canvas) -> None:
        w, h = SMALL
        c.panel(0, 0, w, h, h / 2 - 0.01, 0x06161B, 0.93, edge=0x8FD8D2, edge_alpha=0.34)
        c.line(154, 12, 154, 30, WHITE, 0.22, 1)

    def _small_moving(self, c: Canvas, v: View) -> None:
        x, y = 29, 21
        beat = 1 + 0.35 * v.energy
        c.glow(x, y, 13 * beat, v.colour, 0.35 + 0.35 * v.energy)
        c.ring(x, y, 13, v.colour, 0.55, 1.0)
        c.ring(x, y, 8.5, v.colour, 0.75, 1.1)
        c.disc(x, y, 2.6 + 1.4 * v.energy, v.colour, 1.0)
        bars = _bars(v.levels, 19)
        for i, level in enumerate(bars):
            half = 0.9 + 8.0 * level
            left = 62 + i * 4.0
            c.line(left, y - half, left, y + half, v.colour, 0.95, 1.9, round_ends=True)
        c.text(v.label, 163, y, 13, WHITE, 0.96)

    # --- Big screen --------------------------------------------------------------------------

    def _big_still(self, c: Canvas) -> None:
        w, h = BIG
        c.panel(0, 0, w, h, 16, 0x020A10, 0.985, edge=0x8FD8D2, edge_alpha=0.25)
        c.glow(325, 210, 208, 0x0A4A4C, 0.55)
        for i, letter in enumerate("JARVIS"):
            c.text(letter, 25 + i * 18.2, 29, 14, WHITE, 0.95, align=1)
        x, y = 325, 210
        c.ring(x, y, 119, SOFT, 0.85, 1.0)
        c.ring(x, y, 95, SOFT, 0.9, 1.0)
        for i in range(90):
            a = math.radians(i * 4)
            c.line(x + 78 * math.cos(a), y + 78 * math.sin(a), x + 85 * math.cos(a),
                   y + 85 * math.sin(a), 0x7FE9DC, 0.8, 1.1)
        c.line(93, 200, 93, 218, WHITE, 0.2, 1)
        c.line(556, 200, 556, 218, WHITE, 0.2, 1)
        c.disc(23, 520, 3.6, TEAL, 1.0)
        c.text("Local", 31, 520, 12.5, WHITE, 0.92)

    def _big_moving(self, c: Canvas, v: View) -> None:
        x, y = 325, 210
        turn = v.phase * 16
        # Two thin and three bright arcs turn one way, the dots the other way.
        for start, sweep in ((205, 128), (0, 34)):
            c.arc(x, y, 131, start + turn, sweep, SOFT, 0.6, 1.0)
        for start, sweep in ((-78, 33), (164, 32), (45, 32)):
            for width, alpha in ((13, 0.05), (9, 0.10), (3.8, 1.0)):
                c.arc(x, y, 130, start + turn, sweep, v.colour, alpha, width)
        for angle in (-118, -14, 106):
            a = math.radians(angle - v.phase * 11)
            dx, dy = x + 119 * math.cos(a), y + 119 * math.sin(a)
            c.glow(dx, dy, 8, v.colour, 0.45)
            c.disc(dx, dy, 3, v.colour, 1.0)
        beat = 1 + 0.16 * v.energy
        c.disc(x, y, 54 * beat, 0x0E6A66, 0.32)
        c.ring(x, y, 54 * beat, SOFT, 0.45, 1.0)
        c.disc(x, y, 28 * beat, 0x128A82, 0.26 + 0.2 * v.energy)
        c.ring(x, y, 28 * beat, SOFT, 0.4, 1.0)
        c.glow(x, y, 26 + 20 * v.energy, v.colour, 0.6)
        c.disc(x, y, 8.5 + 3 * v.energy, v.colour, 1.0)

        c.text(v.label, 325, 385, 26, WHITE, 0.98, align=1)
        line = v.cpu_line or (0.0, 0.0)
        step = 55 / max(1, len(line) - 1)
        for i in range(len(line) - 1):
            c.line(28 + i * step, 213 - 14 * line[i], 28 + (i + 1) * step, 213 - 14 * line[i + 1],
                   TEAL, 0.9, 1.2, round_ends=True)
        c.text(f"CPU  {v.cpu:.0f}%", 101, 209, 12.5, WHITE, 0.95)
        full = round(v.ram / 10)
        for i in range(10):
            c.panel(488 + i * 5.9, 205, 4.6, 8, 0.8, TEAL if i < full else 0x24444A, 0.95)
        c.text(f"RAM  {v.ram:.0f}%", 563, 209, 12.5, WHITE, 0.95)

    # --- Buttons -----------------------------------------------------------------------------

    def _button(self, c: Canvas, b: Button, v: View) -> None:
        if b.name == "orb":
            return
        hot = v.hover == b.name
        name, colour = b.name, WHITE
        if name == "mic":
            colour = GREY if v.mic_off else v.colour
            name = "mic_off" if v.mic_off else name
        elif name == "pause" and v.paused:
            name = "play"
        if b.round:
            main = b.name == "mic"
            c.disc(b.x, b.y, b.r, 0x0B3A3E if main else 0x0A1A20, 0.6)
            c.ring(b.x, b.y, b.r, colour if main else WHITE, 0.95 if main else 0.28,
                   1.5 if main else 1.0)
        if hot:
            c.disc(b.x, b.y, b.r, WHITE, 0.12)
        if name == "pause":
            for x in (b.x - 3.2, b.x + 3.2):
                c.line(x, b.y - 6, x, b.y + 6, WHITE, 1.0, 1.9, round_ends=True)
            return
        if name == "mic":
            c.panel(b.x - 4, b.y - 11, 8, 14, 3.9, colour, 1.0)
        c.icon(name, b.x, b.y + b.icon * 0.07, b.icon, colour, 1.0 if hot or b.round else 0.88)


def _bars(levels: tuple[float, ...], count: int) -> list[float]:
    """Newest sound in the middle, older sound towards both ends, like in the picture."""
    half = count // 2
    recent = list(levels[-(half + 1):])
    recent = [0.0] * (half + 1 - len(recent)) + recent
    side = recent[:-1]
    fade = [0.35 + 0.65 * (i + 1) / (half + 1) for i in range(half + 1)]
    shaped = [level * f for level, f in zip([*side, recent[-1]], fade, strict=True)]
    return [*shaped[:-1], shaped[-1], *reversed(shaped[:-1])]
