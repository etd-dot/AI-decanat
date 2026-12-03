"""Animate the 2D sprite atlas on the Tk thread."""

from __future__ import annotations

import hashlib
import json
import math
import time
import tkinter as tk
from itertools import combinations

SIZE = 418
COLUMNS = 8
STANDING = 96
RISE_FRAMES = tuple(range(STANDING + 1))
SIT_FRAMES = (0, *range(2 * STANDING - 1, STANDING, -1), STANDING)
EXPRESSION_PAIRS = tuple(combinations(range(4), 2))
EXPRESSION_FRAMES = (STANDING, *range(2 * STANDING, 2 * STANDING + 3))
TRANSITIONS_START = 2 * STANDING + 3
FRAME_COUNT = TRANSITIONS_START + 3 * len(EXPRESSION_PAIRS)
RISE_SECONDS = 2.48
SIT_SECONDS = 2.38


def motion_durations(atlas_path):
    """Read the timing generated for this atlas, with defaults for older atlases."""
    manifest = atlas_path.with_suffix(".json")
    try:
        settings = json.loads(manifest.read_text(encoding="utf-8"))
        with atlas_path.open("rb") as atlas:
            digest = hashlib.file_digest(atlas, "sha256").hexdigest()
        durations = float(settings["rise_seconds"]), float(settings["sit_seconds"])
        if settings["atlas_sha256"] == digest and all(t > 0 and math.isfinite(t) for t in durations):
            return durations
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return RISE_SECONDS, SIT_SECONDS


def expression_index(previous, current, progress):
    quarter = round(min(1, progress) * 4)
    if quarter == 0:
        return EXPRESSION_FRAMES[previous]
    if previous == current or quarter == 4:
        return EXPRESSION_FRAMES[current]
    first, second = sorted((previous, current))
    if previous == second:
        quarter = 4 - quarter
    pair = EXPRESSION_PAIRS.index((first, second))
    return TRANSITIONS_START + pair * 3 + quarter - 1


class VoiceAvatar(tk.Canvas):
    def __init__(self, parent, atlas_path, *, corner_color):
        super().__init__(parent, width=SIZE, height=SIZE, bg=corner_color, highlightthickness=0)
        self.atlas = tk.PhotoImage(master=self, file=str(atlas_path))
        rows = (FRAME_COUNT + COLUMNS - 1) // COLUMNS
        if self.atlas.width() != COLUMNS * SIZE or self.atlas.height() != rows * SIZE:
            raise ValueError("Invalid dimensions for the 2D avatar atlas")
        self.picture = tk.PhotoImage(master=self, width=SIZE, height=SIZE)
        self.create_image(0, 0, image=self.picture, anchor="nw")
        # Mask the four corners without altering or resampling the animation frames.
        radius = 17
        edge = [(0, 0), (0, radius), (2, 8), (6, 4), (11, 1), (radius, 0)]
        for offset_x, offset_y in ((0, 0), (SIZE, 0), (0, SIZE), (SIZE, SIZE)):
            self.create_polygon([
                (abs(offset_x - x), abs(offset_y - y)) for x, y in edge
            ], fill=corner_color, outline="")
        self.rise_seconds, self.sit_seconds = motion_durations(atlas_path)
        self.position = 0.0
        self.clip = RISE_FRAMES
        self.motion = None
        self.track = None
        self.playback = None
        self.job = None
        self.shown = None
        self._show(0)

    def _show(self, index):
        if index != self.shown:
            x, y = (index % COLUMNS) * SIZE, (index // COLUMNS) * SIZE
            self.tk.call(self.picture, "copy", self.atlas, "-from", x, y, x + SIZE, y + SIZE)
            self.shown = index

    def _position(self, now):
        if self.motion is None:
            return self.position
        origin, target, start, duration, _ = self.motion
        fraction = min(1, (now - start) / duration)
        # The rendered clips already contain the easing and timing of each pose.
        return origin + (target - origin) * fraction

    def move(self, standing, on_complete):
        now = time.monotonic()
        self.position = self._position(now)
        if self.motion is None:
            self.clip = RISE_FRAMES if standing else SIT_FRAMES
        self.stop_speech()
        target = STANDING if standing else 0
        if self.position == target:
            self.motion = None
            on_complete()
            return
        duration = (self.rise_seconds if standing else self.sit_seconds) * abs(target - self.position) / STANDING
        self.motion = (self.position, target, now, duration, on_complete)
        self._schedule()

    def prepare_speech(self, turn_id, shapes, step):
        self.track = (turn_id, shapes, step)
        self.playback = None

    def start_speech(self, turn_id, starts_at):
        if self.track is not None and self.track[0] == turn_id:
            self.playback = starts_at
            self._schedule()

    def stop_speech(self):
        self.track = None
        self.playback = None
        if self.motion is None:
            self._show(self.clip[round(self.position)])

    def reset(self):
        self.motion = None
        self.position = 0.0
        self.clip = RISE_FRAMES
        self.stop_speech()
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None

    def _schedule(self):
        if self.job is None:
            self.job = self.after(12, self._tick)

    def _tick(self):
        self.job = None
        now = time.monotonic()
        self.position = self._position(now)
        index = self.clip[round(self.position)]
        if self.motion is not None:
            _, target, start, duration, completed = self.motion
            if now >= start + duration:
                self.motion = None
                completed()
        elif self.playback is not None and self.track is not None and index == STANDING:
            _, shapes, step = self.track
            elapsed = now - self.playback
            sample = int(elapsed / step)
            if elapsed >= 0 and sample < len(shapes):
                previous = shapes[sample - 1] if sample else 0
                progress = min(1, (elapsed / step - sample) / .96)
                index = expression_index(previous, shapes[sample], progress)
            elif sample >= len(shapes):
                self.stop_speech()
        self._show(index)
        if self.motion is not None or self.playback is not None:
            self._schedule()
