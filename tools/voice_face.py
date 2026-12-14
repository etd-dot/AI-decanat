"""Play the avatar's small eye and brow overlays independently of speech."""

from __future__ import annotations

import hashlib
import tkinter as tk
from itertools import cycle

ENGAGED = frozenset({"listening", "transcribing", "thinking", "speaking"})


class FaceOverlay:
    @classmethod
    def load(cls, canvas, atlas_path, config, avatar_size):
        if not config:
            return None
        path = atlas_path.with_name(f"{atlas_path.stem}-face.png")
        try:
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != config["sha256"]:
                return None
            x, y, width, height = config["region"]
            blink, attention = config["blink_frames"], config["attention_frames"]
            step = config["frame_seconds"]
            if not (
                0 <= x < x + width <= avatar_size
                and 0 <= y < y + height <= avatar_size
                and 1 <= blink <= 30 and 0 <= attention <= 30
                and .02 <= step <= .1
            ):
                return None
            sheet = tk.PhotoImage(master=canvas, data=blob, format="png")
            if sheet.width() != width * (blink + attention) or sheet.height() != height:
                return None
        except (OSError, KeyError, TypeError, ValueError, tk.TclError):
            return None
        return cls(canvas, sheet, (x, y, width, height), blink, attention, step)

    def __init__(self, canvas, sheet, region, blink, attention, step):
        self.canvas, self.sheet = canvas, sheet
        x, y, self.width, self.height = region
        self.picture = tk.PhotoImage(master=canvas, width=self.width, height=self.height)
        self.item = canvas.create_image(x, y, image=self.picture, anchor="nw", state="hidden")
        self.blink = (0, blink)
        self.attention = (blink, attention)
        self.step = step
        self.intervals = cycle((3.5, 4.7, 3.9, 5.2))
        self.phase = "idle"
        self.attention_at = None
        self.blink_at = None
        self.clip = None
        self.shown = None

    def set_phase(self, state):
        self.phase = state
        if state not in ENGAGED:
            self.hide()

    def show(self, frame):
        if frame == self.shown:
            return
        self.shown = frame
        if frame is None:
            self.canvas.itemconfigure(self.item, state="hidden")
        else:
            left = frame * self.width
            self.canvas.tk.call(self.picture, "copy", self.sheet,
                                "-from", left, 0, left + self.width, self.height)
            self.canvas.itemconfigure(self.item, state="normal")

    def hide(self):
        self.attention_at = None
        self.blink_at = None
        self.clip = None
        self.show(None)

    def update(self, now, frontal):
        if not frontal or self.phase not in ENGAGED:
            self.hide()
            return False
        if self.blink_at is None:
            self.blink_at = now + 1.28
            self.attention_at = now + .24 if self.attention[1] else None
        if self.clip is not None:
            offset, length, start = self.clip
            frame = int((now - start) / self.step)
            if frame < length:
                self.show(offset + frame)
                return True
            self.clip = None
        if now >= self.blink_at:
            self.clip = (*self.blink, now)
            self.blink_at = now + next(self.intervals)
        elif self.attention_at is not None and now >= self.attention_at:
            self.attention_at = None
            if self.blink_at - now > self.attention[1] * self.step:
                self.clip = (*self.attention, now)
        self.show(self.clip[0] if self.clip else None)
        return True
