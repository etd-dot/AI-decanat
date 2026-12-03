"""Drawing and typography for the native 2D window."""

from __future__ import annotations

import ctypes
import os
import tkinter as tk
from math import exp, hypot
from tkinter import font as tkfont


def load_font(window, directory):
    family = "Manrope"
    if os.name == "nt" and family not in tkfont.families(window):
        add_font = ctypes.windll.gdi32.AddFontResourceExW
        add_font.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        for weight in ("Regular", "Bold"):
            path = directory / f"{family}-{weight}.ttf"
            if path.is_file():
                add_font(str(path.resolve()), 0x10, None)  # Private to this process.
    actual = tkfont.Font(window, family=family).actual("family")
    return family if actual.casefold() == family.casefold() else "Segoe UI"


def dark_titlebar(window):
    if os.name != "nt":
        return

    def apply():
        if window.winfo_viewable():
            frame = ctypes.c_void_p(int(window.wm_frame(), 16))
            set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
            # COLORREF packs the red byte first, unlike a CSS hex color.
            for attribute, value in ((20, 1), (35, 0x0B0B0B), (36, 0xF5F5F5)):
                data = ctypes.c_uint(value)
                set_attribute(frame, attribute, ctypes.byref(data), ctypes.sizeof(data))

    def mapped(event):
        if event.widget is window:
            window.after_idle(apply)

    window.bind("<Map>", mapped, add="+")
    window.after_idle(apply)


def rounded_shape(canvas, left, top, right, bottom, radius, **options):
    return canvas.create_polygon(
        left + radius, top, right - radius, top, right, top, right, top + radius,
        right, bottom - radius, right, bottom, right - radius, bottom,
        left + radius, bottom, left, bottom, left, bottom - radius,
        left, top + radius, left, top,
        smooth=True, splinesteps=16, **options,
    )


class Surface(tk.Frame):
    def __init__(self, parent, *, outside, inside, border, padding, radius=22):
        super().__init__(parent, bg=outside)
        canvas = tk.Canvas(self, bg=outside, highlightthickness=0)
        canvas.place(relwidth=1, relheight=1)
        self.content = tk.Frame(self, bg=inside)
        self.content.pack(fill="both", expand=True, padx=padding, pady=padding)

        def resize(event):
            canvas.delete("card")
            rounded_shape(canvas, 1, 1, event.width - 1, event.height - 1, radius,
                          fill=inside, outline=border, tags="card")

        canvas.bind("<Configure>", resize)


def blend(base, color, amount):
    return tuple(round(start + (end - start) * amount) for start, end in zip(base, color, strict=True))


def rounded_image(window, fill, border, *, outside=None, inset=0, glow=False):
    size, radius = 44, 18
    image = tk.PhotoImage(master=window, width=size, height=size)
    background, border_color, fill_color = (
        tuple(channel // 257 for channel in window.winfo_rgb(color))
        for color in (outside or "#0b0b0b", border, fill)
    )
    center = size / 2
    corner = center - radius
    transparent = []
    for y in range(size):
        row = []
        for x in range(size):
            dx = max(0, abs(x + .5 - center) - corner)
            dy = max(0, abs(y + .5 - center) - corner)
            edge = hypot(dx, dy) - radius + inset
            border_alpha = max(0, min(1, .5 - edge))
            fill_alpha = max(0, min(1, -.5 - edge))
            pixel = background
            if glow:
                light = .53 * exp(-(max(0, edge) / 2.45) ** 2)
                pixel = blend(pixel, (255, 255, 255), light)
            pixel = blend(pixel, border_color, border_alpha)
            pixel = blend(pixel, fill_color, fill_alpha)
            row.append("#%02x%02x%02x" % pixel)
            if outside is None and not border_alpha:
                transparent.append((x, y))
        image.put("{" + " ".join(row) + "}", to=(0, y))
    for x, y in transparent:
        image.transparency_set(x, y, True)
    return image


def button_style(style, window, name, font, *, background, normal, hover, pressed, disabled, focus):
    images = [rounded_image(window, fill, border, outside=background, inset=6) for fill, border, _ in
              (normal, disabled, pressed, focus)]
    images.append(rounded_image(window, hover[0], hover[1], outside=background, inset=6, glow=True))
    element = f"{name}.surface"
    if element not in style.element_names():
        style.element_create(
            element, "image", images[0], ("disabled", images[1]), ("pressed", images[2]),
            ("active", images[4]), ("focus", images[3]), border=18, padding=0, sticky="nsew",
        )
    style.layout(name, [(element, {"sticky": "nsew", "children": [
        ("Button.padding", {"sticky": "nsew", "children": [
            ("Button.label", {"sticky": "nsew"}),
        ]}),
    ]})])
    style.configure(name, background=background, font=font, foreground=normal[2],
                    padding=(17, 12), anchor="center")
    style.map(name, foreground=[("disabled", disabled[2]), ("pressed", pressed[2]),
                                ("active", hover[2]), ("focus", focus[2])])
    return images
