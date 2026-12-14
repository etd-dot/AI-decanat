"""Animate the 2D sprite atlas on the Tk thread."""

from __future__ import annotations

import hashlib
import json
import math
import time
import tkinter as tk
from itertools import combinations

if __package__:
    from .voice_face import FaceOverlay
else:
    from voice_face import FaceOverlay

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


def motion_settings(atlas_path):
    """Use only the timing and frame indexes generated for the loaded atlas."""
    manifest = atlas_path.with_suffix(".json")
    try:
        settings = json.loads(manifest.read_text(encoding="utf-8"))
        with atlas_path.open("rb") as atlas:
            digest = hashlib.file_digest(atlas, "sha256").hexdigest()
        durations = float(settings["rise_seconds"]), float(settings["sit_seconds"])
        if settings["atlas_sha256"] == digest and all(t > 0 and math.isfinite(t) for t in durations):
            return settings
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return {}


def expression_index(previous, current, progress, frames=EXPRESSION_FRAMES,
                     start=TRANSITIONS_START, pairs=EXPRESSION_PAIRS):
    quarter = round(min(1, progress) * 4)
    if quarter == 0:
        return frames[previous]
    if previous == current or quarter == 4:
        return frames[current]
    first, second = sorted((previous, current))
    if previous == second:
        quarter = 4 - quarter
    pair = pairs.index((first, second))
    return start + pair * 3 + quarter - 1


class VoiceAvatar(tk.Canvas):
    def __init__(self, parent, atlas_path, *, corner_color):
        super().__init__(parent, width=SIZE, height=SIZE, bg=corner_color, highlightthickness=0)
        self.atlas = tk.PhotoImage(master=self, file=str(atlas_path))
        settings = motion_settings(atlas_path)
        self.rise_seconds = float(settings.get("rise_seconds", RISE_SECONDS))
        self.sit_seconds = float(settings.get("sit_seconds", SIT_SECONDS))
        self.rise_frames = RISE_FRAMES
        self.sit_frames = SIT_FRAMES
        self.expressions = EXPRESSION_FRAMES
        self.expression_pairs = EXPRESSION_PAIRS
        self.transitions_start = TRANSITIONS_START
        self.idle_frames = ()
        self.idle_step = .04
        frame_count = FRAME_COUNT
        if "look_frames" in settings:
            look_count = settings["look_frames"]
            idle_count = settings["idle_frames"]
            shape_count = settings.get("mouth_shapes", 4)
            self.idle_step = float(settings["idle_frame_seconds"])
            if (
                not isinstance(look_count, int) or not 2 <= look_count <= 120
                or not isinstance(idle_count, int) or not 0 <= idle_count <= 30
                or not isinstance(shape_count, int) or not 4 <= shape_count <= 9
                or not .02 <= self.idle_step <= .15
            ):
                raise ValueError("Invalid 2D video frame counts or sampling interval")
            self.rise_frames = self.sit_frames = tuple(range(look_count))
            self.expressions = tuple(range(look_count - 1, look_count + shape_count - 1))
            self.expression_pairs = tuple(combinations(range(shape_count), 2))
            self.transitions_start = look_count + shape_count - 1
            idle_start = self.transitions_start + 3 * len(self.expression_pairs)
            frame_count = idle_start + idle_count
            if idle_count:
                self.idle_frames = (0, *range(frame_count - 1, idle_start - 1, -1))
        rows = (frame_count + COLUMNS - 1) // COLUMNS
        if self.atlas.width() != COLUMNS * SIZE or self.atlas.height() != rows * SIZE:
            raise ValueError("Invalid dimensions for the 2D avatar atlas")
        self.picture = tk.PhotoImage(master=self, width=SIZE, height=SIZE)
        self.create_image(0, 0, image=self.picture, anchor="nw")
        self.face = FaceOverlay.load(self, atlas_path, settings.get("face"), SIZE)
        # Mask the four corners without altering or resampling the animation frames.
        radius = 17
        edge = [(0, 0), (0, radius), (2, 8), (6, 4), (11, 1), (radius, 0)]
        for offset_x, offset_y in ((0, 0), (SIZE, 0), (0, SIZE), (SIZE, SIZE)):
            self.create_polygon([
                (abs(offset_x - x), abs(offset_y - y)) for x, y in edge
            ], fill=corner_color, outline="")
        self.position = 0.0
        self.clip = self.rise_frames
        self.motion = None
        self.track = None
        self.playback = None
        self.job = None
        self.shown = None
        self.idle_start = time.monotonic()
        self._show(0)
        if self.idle_frames:
            self._schedule()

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
        if self.face is not None:
            self.face.hide()
        self.position = self._position(now)
        preparation = 0
        if self.motion is None:
            self.clip = self.rise_frames if standing else self.sit_frames
            if standing and not self.position and self.shown in self.idle_frames:
                # Return to the recorded seam before playing the look up, with no cut.
                index = self.idle_frames.index(self.shown)
                lead_in = self.idle_frames[index:0:-1]
                self.clip = lead_in + self.rise_frames
                preparation = len(lead_in) * self.idle_step
        self.stop_speech()
        target = STANDING if standing else 0
        if self.position == target:
            self.motion = None
            on_complete()
            return
        duration = (self.rise_seconds if standing else self.sit_seconds) * abs(target - self.position) / STANDING
        duration += preparation
        self.motion = (self.position, target, now, duration, on_complete)
        self._schedule()

    def prepare_speech(self, turn_id, shapes, step):
        self.track = (turn_id, shapes, step)
        self.playback = None

    def refine_speech(self, turn_id, shapes, step):
        if self.track is None:
            return
        tracked_turn, original, tracked_step = self.track
        if (
            tracked_turn != turn_id or tracked_step != step
            or len(shapes) != len(original) or any(shape >= len(self.expressions) for shape in shapes)
        ):
            return
        elapsed = max(0, time.monotonic() - self.playback) if self.playback is not None else 0
        change_at = min(len(shapes), math.ceil(elapsed / step))
        self.track = (turn_id, original[:change_at] + shapes[change_at:], step)

    def start_speech(self, turn_id, starts_at):
        if self.track is not None and self.track[0] == turn_id:
            self.playback = starts_at
            self._schedule()

    def stop_speech(self):
        self.track = None
        self.playback = None
        if self.motion is None:
            self._show(self._clip_frame())

    def reset(self):
        self.motion = None
        self.position = 0.0
        self.clip = self.rise_frames
        if self.face is not None:
            self.face.set_phase("idle")
        self.stop_speech()
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        self.idle_start = time.monotonic()
        if self.idle_frames:
            self._schedule()

    def set_engagement(self, state):
        if self.face is not None:
            self.face.set_phase(state)
            self._schedule()

    def _schedule(self):
        if self.job is None:
            delay = 12 if self.motion is not None or self.playback is not None else round(self.idle_step * 1000)
            self.job = self.after(delay, self._tick)

    def _clip_frame(self):
        return self.clip[round(self.position * (len(self.clip) - 1) / STANDING)]

    def _tick(self):
        self.job = None
        now = time.monotonic()
        self.position = self._position(now)
        index = self._clip_frame()
        if self.motion is not None:
            _, target, start, duration, completed = self.motion
            if now >= start + duration:
                self.motion = None
                if not target:
                    self.idle_start = now
                completed()
        elif self.playback is not None and self.track is not None and index == self.expressions[0]:
            _, shapes, step = self.track
            elapsed = now - self.playback
            sample = int(elapsed / step)
            if elapsed >= 0 and sample < len(shapes):
                previous = shapes[sample - 1] if sample else 0
                progress = min(1, (elapsed / step - sample) / .96)
                index = expression_index(previous, shapes[sample], progress,
                                         self.expressions, self.transitions_start, self.expression_pairs)
            elif sample >= len(shapes):
                self.stop_speech()
        elif self.idle_frames and not self.position:
            end = len(self.idle_frames) - 1
            phase = int((now - self.idle_start) / self.idle_step) % (2 * end)
            index = self.idle_frames[min(phase, 2 * end - phase)]
        self._show(index)
        animate_face = self.face is not None and self.face.update(
            now, frontal=self.motion is None and self.position == STANDING,
        )
        if self.motion is not None or self.playback is not None or (self.idle_frames and not self.position) or animate_face:
            self._schedule()
