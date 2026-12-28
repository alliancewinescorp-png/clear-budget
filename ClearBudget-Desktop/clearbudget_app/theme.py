"""
ClearBudget SERA/ClearPDF Display Theme Engine.

Provides the unified SERA & ClearPDF visual signature:
- Pure black window & matching Windows 11 DWM title bar, continuous outer cyan
  border, subtle blended inner card borders, and user-adjustable Display Presets
  (SERA Classic, SERA Ocean Blue, Apple Soft White, Midnight Obsidian, High Contrast).
- Uniform rounded custom controls across the entire app:
  - `RoundedCard`: smooth circular-arc bordered containers (outer & inner).
  - `OvalButton`: smooth SERA pill/oval buttons & navigation tabs.
  - `RoundedEntry`: smooth rounded text boxes (uniform black/white or light-theme fill).
  - `RoundedDropdown`: smooth rounded dropdowns with pure black/white popup list
    (replaces square native ttk.Combobox everywhere).

Imports ZERO networking libraries.
"""

from __future__ import annotations

import ctypes
import math
import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from .i18n import tr

FONT_FAMILIES = [
    "Segoe UI Semilight",
    "Segoe UI",
    "Calibri",
    "Arial",
    "Verdana",
    "Consolas",
    "Georgia",
]

FONT_WEIGHT_MODES = ["Standard", "All Bold", "All Regular"]

DISPLAY_PRESETS: dict[str, dict[str, Any]] = {
    "SERA Classic": {
        "presetName": "SERA Classic",
        "windowBg": "#000000",
        "surfaceBg": "#14181c",
        "surface2Bg": "#1c2023",
        "windowBorder": "#80ffff",
        "textColor": "#e0e3e5",
        "mutedColor": "#aaacae",
        "standardBtnFill": "#000000",
        "buttonBorderColor": "#666b70",
        "primaryBtnFill": "#0ba87c",
        "dangerBtnFill": "#ca0e04",
        "warnColor": "#ffe020",
        "fontFamily": "Segoe UI Semilight",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 16,
        "cardCornerRadius": 14,
    },
    "SERA Ocean Blue": {
        "presetName": "SERA Ocean Blue",
        "windowBg": "#044b7d",
        "surfaceBg": "#0c568a",
        "surface2Bg": "#14669e",
        "windowBorder": "#76a8ce",
        "textColor": "#eef4f8",
        "mutedColor": "#bfd7ea",
        "standardBtnFill": "#063860",
        "buttonBorderColor": "#76a8ce",
        "primaryBtnFill": "#2e7d5b",
        "dangerBtnFill": "#9e3e3e",
        "warnColor": "#f5c400",
        "fontFamily": "Segoe UI",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 16,
        "cardCornerRadius": 14,
    },
    "Midnight Obsidian": {
        "presetName": "Midnight Obsidian",
        "windowBg": "#0b0d10",
        "surfaceBg": "#161b22",
        "surface2Bg": "#212730",
        "windowBorder": "#4f5864",
        "textColor": "#e6ebf0",
        "mutedColor": "#9ca6b2",
        "standardBtnFill": "#0b0d10",
        "buttonBorderColor": "#4f5864",
        "primaryBtnFill": "#2f7cf6",
        "dangerBtnFill": "#a53a40",
        "warnColor": "#eab308",
        "fontFamily": "Segoe UI",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 16,
        "cardCornerRadius": 14,
    },
    "Apple Soft White": {
        "presetName": "Apple Soft White",
        "windowBg": "#f2f3f5",
        "surfaceBg": "#ffffff",
        "surface2Bg": "#e5e8ec",
        "windowBorder": "#0071e3",
        "textColor": "#1c1e22",
        "mutedColor": "#5c6470",
        "standardBtnFill": "#eff0f2",
        "buttonBorderColor": "#b6bbc2",
        "primaryBtnFill": "#0071e3",
        "dangerBtnFill": "#c83e3b",
        "warnColor": "#b86e22",
        "fontFamily": "Segoe UI",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 16,
        "cardCornerRadius": 16,
    },
    "High Contrast": {
        "presetName": "High Contrast",
        "windowBg": "#000000",
        "surfaceBg": "#141414",
        "surface2Bg": "#202020",
        "windowBorder": "#ffffff",
        "textColor": "#ffffff",
        "mutedColor": "#cccccc",
        "standardBtnFill": "#000000",
        "buttonBorderColor": "#ffffff",
        "primaryBtnFill": "#15803d",
        "dangerBtnFill": "#b91c1c",
        "warnColor": "#facc15",
        "fontFamily": "Segoe UI",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 14,
        "cardCornerRadius": 12,
    },
    "Crisp Light": {
        "presetName": "Crisp Light",
        "windowBg": "#f3f6f9",
        "surfaceBg": "#ffffff",
        "surface2Bg": "#e2e8f0",
        "windowBorder": "#0ba87c",
        "textColor": "#0f172a",
        "mutedColor": "#475569",
        "standardBtnFill": "#ffffff",
        "buttonBorderColor": "#64748b",
        "primaryBtnFill": "#0ba87c",
        "dangerBtnFill": "#ca0e04",
        "warnColor": "#d97706",
        "fontFamily": "Segoe UI",
        "baseFontSize": 10,
        "fontWeightMode": "Standard",
        "buttonCornerRadius": 16,
        "cardCornerRadius": 16,
    },
}


def default_display_prefs() -> dict[str, Any]:
    return dict(DISPLAY_PRESETS["SERA Classic"])


def normalize_display_prefs(raw: dict[str, Any] | None) -> dict[str, Any]:
    merged = default_display_prefs()
    if isinstance(raw, dict):
        for key in merged:
            val = raw.get(key)
            if val is not None:
                merged[key] = val
    merged["baseFontSize"] = max(8, min(14, int(merged.get("baseFontSize", 10))))
    merged["buttonCornerRadius"] = max(4, min(20, int(merged.get("buttonCornerRadius", 16))))
    merged["cardCornerRadius"] = max(6, min(24, int(merged.get("cardCornerRadius", 14))))
    if merged.get("fontWeightMode") not in FONT_WEIGHT_MODES:
        merged["fontWeightMode"] = "Standard"
    return merged


def _hex_to_rgb(color_hex: str) -> tuple[int, int, int]:
    h = color_hex.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (0, 0, 0)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return (0, 0, 0)


def _hex_to_colorref(color_hex: str) -> int:
    r, g, b = _hex_to_rgb(color_hex)
    return (b << 16) | (g << 8) | r


def blend_hex(hex1: str, hex2: str, t: float) -> str:
    """Linearly blends two hex colors (t=0 -> hex1, t=1 -> hex2), matching SERA BlendColor."""
    r1, g1, b1 = _hex_to_rgb(hex1)
    r2, g2, b2 = _hex_to_rgb(hex2)
    t = max(0.0, min(1.0, t))
    r = int(round(r1 + (r2 - r1) * t))
    g = int(round(g1 + (g2 - g1) * t))
    b = int(round(b1 + (b2 - b1) * t))
    return f"#{r:02x}{g:02x}{b:02x}"


def _adjust_brightness(color_hex: str, delta: int) -> str:
    r, g, b = _hex_to_rgb(color_hex)
    r = max(0, min(255, r + delta))
    g = max(0, min(255, g + delta))
    b = max(0, min(255, b + delta))
    return f"#{r:02x}{g:02x}{b:02x}"


def _is_light_hex(bg_hex: str) -> bool:
    r, g, b = _hex_to_rgb(bg_hex)
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


def _contrast_text_for(bg_hex: str) -> str:
    return "#0f172a" if _is_light_hex(bg_hex) else "#ffffff"


def control_border_for(prefs: dict[str, Any]) -> str:
    """SERA inner card / control border (42% blend between surface and outer window border)."""
    return blend_hex(prefs["surfaceBg"], prefs["windowBorder"], 0.42)


def input_colors_for(prefs: dict[str, Any]) -> tuple[str, str]:
    """Uniform SERA input box fill & text color (pure black/white on dark themes, crisp on light)."""
    if _is_light_hex(prefs["windowBg"]):
        return ("#ffffff", "#0f172a")
    return ("#000000", "#ffffff")


def make_font(
    prefs: dict[str, Any], delta: int = 0, bold: bool = False
) -> tuple[str, int, str] | tuple[str, int]:
    fam = str(prefs.get("fontFamily", "Segoe UI Semilight"))
    size = max(7, int(prefs.get("baseFontSize", 10)) + delta)
    mode = prefs.get("fontWeightMode", "Standard")
    is_bold = True if mode == "All Bold" else (False if mode == "All Regular" else bold)
    return (fam, size, "bold") if is_bold else (fam, size)


def apply_windows_dwm_chrome(win: tk.Misc, prefs: dict[str, Any]) -> None:
    """
    Applies Windows 11 native DWM rounded corners, continuous colored outer border,
    and title bar color IDENTICAL to the main window background on every window/dialog.
    """
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        if not hwnd:
            hwnd = win.winfo_id()
        dwmapi = ctypes.windll.dwmapi

        is_dark = 0 if _is_light_hex(prefs["windowBg"]) else 1
        dark_val = ctypes.c_int(is_dark)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))

        round_val = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(round_val), ctypes.sizeof(round_val))

        border_ref = ctypes.c_int(_hex_to_colorref(prefs["windowBorder"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_ref), ctypes.sizeof(border_ref))

        caption_ref = ctypes.c_int(_hex_to_colorref(prefs["windowBg"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_ref), ctypes.sizeof(caption_ref))

        text_ref = ctypes.c_int(_hex_to_colorref(prefs["textColor"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_ref), ctypes.sizeof(text_ref))
    except Exception:
        pass


def configure_ttk_styles(root: tk.Tk, prefs: dict[str, Any]) -> None:
    """Applies uniform SERA/ClearPDF styling across Treeviews, Scrollbars, and fallback ttk controls."""
    bg = prefs["windowBg"]
    surface = prefs["surfaceBg"]
    surface2 = prefs["surface2Bg"]
    fg = prefs["textColor"]
    primary = prefs["primaryBtnFill"]
    btn_border = prefs["buttonBorderColor"]

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    base_font = make_font(prefs, 0, False)
    small_bold = make_font(prefs, -1, True)

    style.configure(".", background=bg, foreground=fg, font=base_font)
    style.configure("TFrame", background=bg)
    style.configure("TLabel", background=bg, foreground=fg, font=base_font)

    # Remove clam's built-in square outer border box around Treeviews
    try:
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    except Exception:
        pass

    style.configure(
        "Treeview",
        background=surface,
        foreground=fg,
        fieldbackground=surface,
        bordercolor=surface,
        lightcolor=surface,
        darkcolor=surface,
        rowheight=max(26, int(prefs["baseFontSize"]) * 3 - 2),
        borderwidth=0,
        relief="flat",
        font=base_font,
    )
    style.configure(
        "Treeview.Heading",
        background=surface2,
        foreground=fg,
        bordercolor=surface2,
        lightcolor=surface2,
        darkcolor=surface2,
        borderwidth=0,
        font=small_bold,
        relief="flat",
        padding=(6, 5),
    )
    style.map(
        "Treeview",
        background=[("selected", primary)],
        foreground=[("selected", _contrast_text_for(primary))],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", _adjust_brightness(surface2, 12))],
    )

    style.configure(
        "Vertical.TScrollbar",
        background=surface2,
        troughcolor=surface,
        bordercolor=surface,
        arrowcolor=fg,
        darkcolor=surface2,
        lightcolor=surface2,
        gripcount=0,
        relief="flat",
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", btn_border), ("pressed", primary)],
    )

    # Fallback black/white Combobox styling (all ClearBudget dropdowns use RoundedDropdown)
    style.configure(
        "TCombobox",
        fieldbackground="#000000",
        background="#000000",
        foreground="#ffffff",
        arrowcolor="#ffffff",
        bordercolor=btn_border,
        selectbackground=primary,
        selectforeground="#ffffff",
        font=base_font,
    )
    root.option_add("*TCombobox*Listbox.background", "#000000")
    root.option_add("*TCombobox*Listbox.foreground", "#ffffff")
    root.option_add("*TCombobox*Listbox.selectBackground", primary)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", base_font)


def _rounded_rect_points(
    x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 10
) -> list[float]:
    """Generate exact circular-arc polygon vertices for a smooth rounded rectangle."""
    r = max(2.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts: list[float] = []
    corners = (
        (x2 - r, y1 + r, -90.0, 0.0),
        (x2 - r, y2 - r, 0.0, 90.0),
        (x1 + r, y2 - r, 90.0, 180.0),
        (x1 + r, y1 + r, 180.0, 270.0),
    )
    for cx, cy, start_deg, end_deg in corners:
        for i in range(steps + 1):
            ang = math.radians(start_deg + (end_deg - start_deg) * (i / steps))
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


class OvalButton(tk.Canvas):
    """
    Smooth SERA/ClearPDF Oval Pill Button rendered cleanly on a native Tk Canvas.
    Supports standard, primary, danger, proof, tab, and tab_active roles.
    """

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Any,
        prefs: dict[str, Any],
        role: str = "standard",  # standard | primary | danger | proof | tab | tab_active
        small: bool = False,
        parent_bg: str | None = None,
        min_width: int | None = None,
    ) -> None:
        text = tr(text)
        self._text = text
        self._command = command
        self._role = role
        self._small = small
        self._prefs = prefs
        self._hovered = False
        self._pressed = False
        try:
            resolved_bg = parent_bg or parent.cget("bg")
        except Exception:
            resolved_bg = prefs["surfaceBg"]
        self._parent_bg = resolved_bg

        self._font = make_font(prefs, -1 if small else 0, bold=True)
        pad_x = 14 if small else 18
        h = (28 if small else 34) + max(0, (int(prefs.get("baseFontSize", 10)) - 10) * 2)
        char_px = max(7.2, int(prefs.get("baseFontSize", 10)) * 0.78)
        base_min = min_width if min_width is not None else (64 if small else 84)
        w = max(base_min, int(len(text) * char_px) + pad_x * 2)

        super().__init__(
            parent,
            width=w,
            height=h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._btn_w = w
        self._btn_h = h
        self._draw()

        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _on_configure(self, event: Any) -> None:
        if event.width > 20 and event.height > 14:
            if event.width != self._btn_w or event.height != self._btn_h:
                self._btn_w = event.width
                self._btn_h = event.height
                self._draw()

    def set_role(self, role: str) -> None:
        if self._role != role:
            self._role = role
            self._draw()

    def set_text(self, text: str) -> None:
        text = tr(text)
        if self._text != text:
            self._text = text
            self._draw()

    def _palette(self) -> tuple[str, str, str]:
        p = self._prefs
        if self._role == "primary":
            fill = p["primaryBtnFill"]
            fg = _contrast_text_for(fill)
            border = fill
        elif self._role == "danger":
            fill = p["dangerBtnFill"]
            fg = "#ffffff"
            border = fill
        elif self._role == "proof":
            fill = "#052e16" if not _is_light_hex(p["windowBg"]) else "#dcfce7"
            fg = "#34d399" if not _is_light_hex(p["windowBg"]) else "#065f46"
            border = p["primaryBtnFill"]
        elif self._role == "tab_active":
            fill = p["primaryBtnFill"]
            fg = _contrast_text_for(fill)
            border = p["windowBorder"]
        elif self._role == "tab":
            fill = p["standardBtnFill"]
            fg = p["mutedColor"]
            border = p["buttonBorderColor"]
        else:
            fill = p["standardBtnFill"]
            fg = _contrast_text_for(fill)
            border = p["buttonBorderColor"]

        if self._pressed:
            fill = _adjust_brightness(fill, -18)
        elif self._hovered:
            fill = _adjust_brightness(fill, 24 if not _is_light_hex(fill) else -14)
            if self._role in ("tab", "standard"):
                fg = p["textColor"]
                border = p["windowBorder"]
        return fill, fg, border

    def _draw(self) -> None:
        self.delete("all")
        fill, fg, border = self._palette()
        r = float(min(int(self._prefs.get("buttonCornerRadius", 16)), self._btn_h // 2))
        pts = _rounded_rect_points(1.5, 1.5, self._btn_w - 1.5, self._btn_h - 1.5, r, steps=12)
        self.create_polygon(pts, smooth=False, fill=fill, outline=border, width=1.4)
        self.create_text(
            self._btn_w / 2.0,
            self._btn_h / 2.0,
            text=self._text,
            fill=fg,
            font=self._font,
        )

    def _on_enter(self, _e: Any) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e: Any) -> None:
        self._hovered = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e: Any) -> None:
        self._pressed = True
        self._draw()

    def _on_release(self, _e: Any) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if was_pressed and callable(self._command):
            self._command()


class RoundedCard(tk.Frame):
    """
    Smooth circular-arc rounded-corner frame with continuous outer border.
    Draws the rounded border on a background Canvas while keeping standard
    pack/grid auto-sizing on `self.body`.
    """

    def __init__(
        self,
        parent: tk.Misc,
        prefs: dict[str, Any],
        bg: str | None = None,
        border_color: str | None = None,
        radius: int | None = None,
        parent_bg: str | None = None,
        border_width: float = 1.4,
    ) -> None:
        self._card_bg = bg or prefs["surfaceBg"]
        self._border_color = border_color or control_border_for(prefs)
        self._radius = int(radius if radius is not None else prefs.get("cardCornerRadius", 14))
        self._border_width = border_width
        try:
            resolved_parent_bg = parent_bg or parent.cget("bg")
        except Exception:
            resolved_parent_bg = prefs["windowBg"]
        self._parent_bg = resolved_parent_bg

        super().__init__(parent, bg=self._parent_bg, bd=0, highlightthickness=0)

        self._canvas = tk.Canvas(self, bg=self._parent_bg, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)

        inset = max(5, int(math.ceil(self._radius * 0.34)) + 2)
        self.body = tk.Frame(self, bg=self._card_bg, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=inset, pady=inset)

        self.bind("<Configure>", self._redraw)

    def update_style(
        self,
        bg: str | None = None,
        border_color: str | None = None,
        radius: int | None = None,
        parent_bg: str | None = None,
    ) -> None:
        if bg is not None:
            self._card_bg = bg
            self.body.configure(bg=bg)
        if border_color is not None:
            self._border_color = border_color
        if radius is not None:
            self._radius = int(radius)
            inset = max(5, int(math.ceil(self._radius * 0.34)) + 2)
            self.body.pack_configure(padx=inset, pady=inset)
        if parent_bg is not None:
            self._parent_bg = parent_bg
            self.configure(bg=parent_bg)
            self._canvas.configure(bg=parent_bg)
        self._redraw()

    def _redraw(self, _event: Any = None) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 6 or h < 6:
            return
        self._canvas.delete("all")
        x1, y1, x2, y2 = 1.2, 1.2, w - 1.2, h - 1.2
        r = float(max(2, min(self._radius, (w - 4) // 2, (h - 4) // 2)))
        pts = _rounded_rect_points(x1, y1, x2, y2, r, steps=10)
        self._canvas.create_polygon(
            pts,
            smooth=False,
            fill=self._card_bg,
            outline=self._border_color,
            width=self._border_width,
        )
        tk.Misc.lower(self._canvas)


class RoundedEntry(tk.Frame):
    """
    Uniform SERA/ClearPDF rounded text box.
    Pure black fill + white text (or crisp white on light themes) inside a smooth
    rounded border that highlights with `windowBorder` on focus.
    """

    def __init__(
        self,
        parent: tk.Misc,
        prefs: dict[str, Any],
        textvariable: tk.StringVar | None = None,
        width: int = 18,
        show: str = "",
        parent_bg: str | None = None,
        bold: bool = False,
    ) -> None:
        self._prefs = prefs
        self._fill, self._fg = input_colors_for(prefs)
        self._border_idle = prefs["buttonBorderColor"]
        self._border_focus = prefs["windowBorder"]
        self._focused = False
        self._radius = min(12, max(6, int(prefs.get("cardCornerRadius", 14)) - 2))
        try:
            resolved_bg = parent_bg or parent.cget("bg")
        except Exception:
            resolved_bg = prefs["surfaceBg"]
        self._parent_bg = resolved_bg

        super().__init__(parent, bg=self._parent_bg, bd=0, highlightthickness=0)

        self._canvas = tk.Canvas(self, bg=self._parent_bg, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)

        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            width=width,
            show=show,
            bg=self._fill,
            fg=self._fg,
            insertbackground=self._fg,
            selectbackground=prefs["primaryBtnFill"],
            selectforeground=_contrast_text_for(prefs["primaryBtnFill"]),
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=make_font(prefs, 0, bold=bold),
        )
        self.entry.pack(fill="both", expand=True, padx=10, pady=6)

        self.bind("<Configure>", self._redraw)
        self.bind("<Button-1>", self._activate_entry)
        self._canvas.bind("<Button-1>", self._activate_entry)
        self.entry.bind("<Button-1>", self._activate_entry, add="+")
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)

    def _activate_entry(self, _e: Any = None) -> None:
        try:
            self.entry.focus_force()
        except Exception:
            try:
                self.entry.focus_set()
            except Exception:
                pass

    def _on_focus_in(self, _e: Any) -> None:
        self._focused = True
        self._redraw()

    def _on_focus_out(self, _e: Any) -> None:
        self._focused = False
        self._redraw()

    def _redraw(self, _e: Any = None) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 6 or h < 6:
            return
        self._canvas.delete("all")
        r = float(min(self._radius, (h - 3) / 2.0, (w - 3) / 2.0))
        pts = _rounded_rect_points(1.2, 1.2, w - 1.2, h - 1.2, r, steps=10)
        outline = self._border_focus if self._focused else self._border_idle
        self._canvas.create_polygon(
            pts, smooth=False, fill=self._fill, outline=outline, width=1.4
        )
        tk.Misc.lower(self._canvas)

    def get(self) -> str:
        return self.entry.get()

    def delete(self, first: Any, last: Any = None) -> None:
        self.entry.delete(first, last)

    def insert(self, index: Any, string: str) -> None:
        self.entry.insert(index, string)

    def focus_set(self) -> None:
        self.entry.focus_set()

    def select_range(self, start: Any, end: Any) -> None:
        self.entry.select_range(start, end)

    def bind_entry(self, sequence: str, func: Callable[..., Any]) -> str:
        return self.entry.bind(sequence, func)


class RoundedDropdown(tk.Canvas):
    """
    Uniform SERA/ClearPDF rounded dropdown selector.
    Pure black background + white font (both closed pill AND rounded popup menu),
    matching RoundedEntry and OvalButton shapes seamlessly.
    """

    def __init__(
        self,
        parent: tk.Misc,
        prefs: dict[str, Any],
        textvariable: tk.StringVar,
        values: list[str] | tuple[str, ...] = (),
        width: int = 18,
        on_select: Callable[[str], Any] | None = None,
        parent_bg: str | None = None,
    ) -> None:
        self._prefs = prefs
        self._var = textvariable
        self._values = list(values)
        self._on_select = on_select
        self._hovered = False
        self._popup: tk.Toplevel | None = None
        self._radius = min(12, max(6, int(prefs.get("cardCornerRadius", 14)) - 2))
        try:
            resolved_bg = parent_bg or parent.cget("bg")
        except Exception:
            resolved_bg = prefs["surfaceBg"]
        self._parent_bg = resolved_bg

        self._font = make_font(prefs, 0, bold=False)
        char_px = max(7.5, int(prefs.get("baseFontSize", 10)) * 0.8)
        self._drop_w = max(84, int(width * char_px) + 34)
        self._drop_h = 30 + max(0, (int(prefs.get("baseFontSize", 10)) - 10) * 2)

        super().__init__(
            parent,
            width=self._drop_w,
            height=self._drop_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._var.trace_add("write", lambda *_: self._draw())
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._toggle_popup)
        self._draw()

    def set_values(self, values: list[str] | tuple[str, ...]) -> None:
        self._close_popup()
        self._values = list(values)
        self._draw()

    def get(self) -> str:
        return self._var.get()

    def _on_configure(self, event: Any) -> None:
        if event.width > 20 and event.height > 12:
            self._drop_w = event.width
            self._drop_h = event.height
            self._draw()

    def _on_enter(self, _e: Any) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e: Any) -> None:
        self._hovered = False
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = max(self._drop_w, 40), max(self._drop_h, 24)
        r = float(min(self._radius, (h - 3) / 2.0, (w - 3) / 2.0))
        border = (
            self._prefs["windowBorder"]
            if (self._hovered or self._popup is not None)
            else self._prefs["buttonBorderColor"]
        )
        # Pure black background & crisp white text for dropdowns (user signature!)
        pts = _rounded_rect_points(1.2, 1.2, w - 1.2, h - 1.2, r, steps=10)
        self.create_polygon(pts, smooth=False, fill="#000000", outline=border, width=1.4)

        val = str(self._var.get())
        max_chars = max(4, int((w - 34) / max(6.8, int(self._prefs.get("baseFontSize", 10)) * 0.72)))
        shown = val if len(val) <= max_chars else (val[: max_chars - 1] + "…")
        self.create_text(
            11,
            h / 2.0,
            text=shown,
            fill="#ffffff",
            font=self._font,
            anchor="w",
        )
        self.create_text(
            w - 13,
            h / 2.0,
            text="▾",
            fill="#ffffff",
            font=make_font(self._prefs, 0, bold=True),
            anchor="center",
        )

    def _close_popup(self, _event: Any = None, restore_focus: bool = False) -> None:
        if self._popup is not None:
            try:
                self._popup.destroy()
            except Exception:
                pass
            self._popup = None
            self._draw()
            if restore_focus:
                try:
                    owner = self.winfo_toplevel()
                    if owner.winfo_exists():
                        owner.lift()
                        owner.focus_force()
                except Exception:
                    pass

    def _toggle_popup(self, _event: Any = None) -> None:
        if self._popup is not None:
            self._close_popup()
            return
        if not self._values:
            return

        pop = tk.Toplevel(self)
        pop.overrideredirect(True)
        pop.configure(bg="#000000")
        pop.transient(self.winfo_toplevel())
        self._popup = pop
        self._draw()

        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 2
        vis_rows = min(12, len(self._values))
        row_h = max(28, int(self._prefs.get("baseFontSize", 10)) * 2 + 10)
        pop_h = vis_rows * row_h + 26
        pop_w = max(self.winfo_width(), self._drop_w, 150)

        # Keep popup inside screen bounds
        scr_h = self.winfo_screenheight()
        if y + pop_h > scr_h - 32:
            y = max(8, self.winfo_rooty() - pop_h - 2)
        pop.geometry(f"{pop_w}x{pop_h}+{x}+{y}")

        card = RoundedCard(
            pop,
            self._prefs,
            bg="#000000",
            border_color=self._prefs["windowBorder"],
            radius=min(12, int(self._prefs.get("cardCornerRadius", 14))),
            parent_bg="#000000",
        )
        card.pack(fill="both", expand=True)

        lb = tk.Listbox(
            card.body,
            bg="#000000",
            fg="#ffffff",
            selectbackground=self._prefs["primaryBtnFill"],
            selectforeground=_contrast_text_for(self._prefs["primaryBtnFill"]),
            activestyle="none",
            highlightthickness=0,
            bd=0,
            height=vis_rows,
            font=self._font,
        )
        for item in self._values:
            lb.insert(tk.END, item)
        try:
            cur_idx = self._values.index(self._var.get())
            lb.selection_set(cur_idx)
            lb.see(cur_idx)
        except ValueError:
            pass

        if len(self._values) > vis_rows:
            sb = ttk.Scrollbar(card.body, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
        else:
            lb.pack(fill="both", expand=True)

        def pick_item(_e: Any = None) -> None:
            sel = lb.curselection()
            if sel:
                chosen = self._values[int(sel[0])]
                self._var.set(chosen)
                self._close_popup(restore_focus=True)
                if callable(self._on_select):
                    self._on_select(chosen)

        def on_motion(e: Any) -> None:
            idx = lb.nearest(e.y)
            lb.selection_clear(0, tk.END)
            lb.selection_set(idx)

        lb.bind("<Motion>", on_motion)
        lb.bind("<ButtonRelease-1>", pick_item)
        lb.bind("<Return>", pick_item)
        pop.bind("<Escape>", lambda _e: self._close_popup(restore_focus=True))
        pop.bind("<FocusOut>", lambda _e: self._close_popup(restore_focus=False))
        pop.lift()
        lb.focus_set()


def create_rounded_card(
    parent: tk.Misc,
    prefs: dict[str, Any],
    bg: str | None = None,
    border_color: str | None = None,
    radius: int | None = None,
) -> RoundedCard:
    """Creates a smooth rounded-corner bordered card matching SERA/ClearPDF."""
    return RoundedCard(parent, prefs, bg=bg, border_color=border_color, radius=radius)


def center_window_on_parent(
    win: tk.Toplevel, parent: tk.Misc, width: int, height: int
) -> None:
    """Centers a popup dialog cleanly over its parent window (clamped on screen)."""
    try:
        parent.update_idletasks()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        if pw > 100 and ph > 100:
            x = px + (pw - width) // 2
            y = py + (ph - height) // 2
        else:
            x = (sw - width) // 2
            y = (sh - height) // 2
        x = max(24, min(sw - width - 24, x))
        y = max(24, min(sh - height - 48, y))
        win.geometry(f"{width}x{height}+{x}+{y}")
    except Exception:
        win.geometry(f"{width}x{height}")


def sera_message_box(
    parent: tk.Misc,
    prefs: dict[str, Any],
    title: str,
    message: str,
    kind: str = "info",  # info | warning | error | question
    buttons: str = "ok",  # ok | yesno
) -> bool:
    """
    NoAnchors / SERA custom rounded popup message box — replaces standard white
    Windows messageboxes with our uniform pure-black/rounded-cyan-border signature.
    """
    bg = prefs["windowBg"]
    surface = prefs["surfaceBg"]
    border = prefs["windowBorder"]
    fg = prefs["textColor"]
    primary = prefs["primaryBtnFill"]
    warn = prefs["warnColor"]
    danger = prefs["dangerBtnFill"]

    lines = max(2, sum(max(1, len(ln) // 56 + 1) for ln in message.splitlines()))
    w = 480
    h = max(190, min(460, 128 + lines * 22))

    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=bg)
    win.resizable(False, False)
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    center_window_on_parent(win, parent.winfo_toplevel(), w, h)
    apply_windows_dwm_chrome(win, prefs)

    result = {"value": False}

    outer = RoundedCard(win, prefs, bg=surface, border_color=border, parent_bg=bg)
    outer.pack(fill="both", expand=True, padx=6, pady=6)
    body = tk.Frame(outer.body, bg=surface)
    body.pack(fill="both", expand=True, padx=14, pady=12)

    icon_map = {
        "info": ("i", border),
        "question": ("?", border),
        "warning": ("!", warn),
        "error": ("×", danger),
    }
    icon_ch, icon_col = icon_map.get(kind, ("i", border))

    top = tk.Frame(body, bg=surface)
    top.pack(fill="both", expand=True)
    tk.Label(
        top,
        text=icon_ch,
        bg=surface,
        fg=icon_col,
        font=make_font(prefs, 12, bold=True),
        width=2,
    ).pack(side="left", anchor="n", padx=(0, 10))
    tk.Label(
        top,
        text=message,
        bg=surface,
        fg=fg,
        font=make_font(prefs, 0, False),
        justify="left",
        wraplength=w - 110,
        anchor="nw",
    ).pack(side="left", fill="both", expand=True)

    btn_row = tk.Frame(body, bg=surface)
    btn_row.pack(fill="x", pady=(14, 0))

    def finish(val: bool) -> None:
        result["value"] = val
        try:
            win.destroy()
        except Exception:
            pass

    if buttons == "yesno":
        OvalButton(btn_row, "No", lambda: finish(False), prefs, role="standard", small=True).pack(
            side="right", padx=(8, 0)
        )
        OvalButton(
            btn_row,
            "Yes",
            lambda: finish(True),
            prefs,
            role="danger" if kind == "warning" else "primary",
            small=True,
        ).pack(side="right")
    else:
        OvalButton(btn_row, "OK", lambda: finish(True), prefs, role="primary", small=True).pack(
            side="right"
        )

    win.bind("<Return>", lambda _e: finish(True))
    win.bind("<Escape>", lambda _e: finish(False))
    win.protocol("WM_DELETE_WINDOW", lambda: finish(False))
    win.lift()
    win.focus_force()
    parent.wait_window(win)
    return result["value"]


def sera_input_box(
    parent: tk.Misc,
    prefs: dict[str, Any],
    title: str,
    prompt: str,
    initial: str = "",
    show: str = "",
) -> str | None:
    """NoAnchors / SERA custom rounded input dialog centered on parent."""
    bg = prefs["windowBg"]
    surface = prefs["surfaceBg"]
    border = prefs["windowBorder"]
    fg = prefs["textColor"]

    w, h = 450, 210
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=bg)
    win.resizable(False, False)
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    center_window_on_parent(win, parent.winfo_toplevel(), w, h)
    apply_windows_dwm_chrome(win, prefs)

    result: dict[str, str | None] = {"value": None}
    outer = RoundedCard(win, prefs, bg=surface, border_color=border, parent_bg=bg)
    outer.pack(fill="both", expand=True, padx=6, pady=6)
    body = tk.Frame(outer.body, bg=surface)
    body.pack(fill="both", expand=True, padx=14, pady=12)

    tk.Label(
        body,
        text=prompt,
        bg=surface,
        fg=fg,
        font=make_font(prefs, 0, False),
        justify="left",
        wraplength=w - 60,
    ).pack(anchor="w", pady=(0, 10))

    val_var = tk.StringVar(value=initial)
    ent = RoundedEntry(body, prefs, textvariable=val_var, width=32, show=show)
    ent.pack(fill="x", pady=(0, 14))

    def on_ok(_e: Any = None) -> None:
        result["value"] = val_var.get()
        win.destroy()

    def on_cancel(_e: Any = None) -> None:
        result["value"] = None
        win.destroy()

    btns = tk.Frame(body, bg=surface)
    btns.pack(fill="x")
    OvalButton(btns, "Cancel", on_cancel, prefs, role="standard", small=True).pack(side="left")
    OvalButton(btns, "OK", on_ok, prefs, role="primary", small=True).pack(side="right")

    ent.bind_entry("<Return>", on_ok)
    win.bind("<Escape>", on_cancel)
    win.protocol("WM_DELETE_WINDOW", on_cancel)
    ent.focus_set()
    if initial:
        ent.select_range(0, tk.END)
    win.lift()
    win.focus_force()
    parent.wait_window(win)
    return result["value"]


def sera_float_box(
    parent: tk.Misc,
    prefs: dict[str, Any],
    title: str,
    prompt: str,
    initial: float = 0.0,
    min_value: float = 0.0,
) -> float | None:
    """NoAnchors / SERA custom rounded numeric input dialog (accepts 0 and 0.00 cleanly)."""
    raw = sera_input_box(parent, prefs, title, prompt, initial=f"{initial:.2f}")
    if raw is None:
        return None
    cleaned = raw.replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip()
    if cleaned == "" and min_value <= 0.0:
        return 0.0
    try:
        val = float(cleaned)
        if val < min_value:
            raise ValueError
        return val
    except ValueError:
        sera_message_box(
            parent,
            prefs,
            "Invalid Number",
            f"Please enter a valid number at least {min_value:.2f}.",
            kind="error",
        )
        return None


def get_windows_work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """Returns the usable monitor work area (x, y, width, height) excluding the taskbar."""
    if sys.platform == "win32":
        try:
            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = _RECT()
            # SPI_GETWORKAREA = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                w = int(rect.right - rect.left)
                h = int(rect.bottom - rect.top)
                if w > 400 and h > 300:
                    return (int(rect.left), int(rect.top), w, h)
        except Exception:
            pass
    try:
        return (0, 0, int(root.winfo_screenwidth()), int(root.winfo_screenheight()) - 48)
    except Exception:
        return (0, 0, 1440, 860)


def snap_external_foreground_window(
    own_root: tk.Misc, x: int, y: int, width: int, height: int
) -> bool:
    """
    If the newly launched preferred browser window is in the foreground (and is NOT
    ClearBudget itself), snaps it cleanly to (x, y, width, height) side-by-side.
    """
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        own_hwnd = user32.GetParent(own_root.winfo_id()) or own_root.winfo_id()
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd or fg_hwnd == own_hwnd:
            return False
        # Restore if maximized (SW_RESTORE = 9) before snapping side-by-side
        if user32.IsZoomed(fg_hwnd):
            user32.ShowWindow(fg_hwnd, 9)
        user32.MoveWindow(fg_hwnd, int(x), int(y), int(width), int(height), True)
        return True
    except Exception:
        return False
