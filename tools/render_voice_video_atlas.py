"""Prepare local 2D avatar frames from one fixed-camera video take."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from render_voice_avatar_atlas import transfer_expression, write_atlas
from voice_avatar import SIZE, STANDING

FRAME_BYTES = SIZE * SIZE * 3
MAX_SEAM_DIFFERENCE = 9


def decode_frames(ffmpeg, source, start, *, count=1, duration=None):
    filters = [
        f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=increase",
        f"crop={SIZE}:{SIZE}",
    ]
    if duration is not None:
        rate = (count - 1) / duration
        filters.insert(0, f"fps={rate:.10f}:start_time=0:round=near")
    result = subprocess.run(
        [
            ffmpeg, "-nostdin", "-v", "error", "-ss", f"{start:.6f}", "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-vf", ",".join(filters), "-frames:v", str(count),
            "-threads:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        capture_output=True,
        check=False,
        timeout=120,
    )
    if result.returncode:
        raise ValueError(f"FFmpeg could not decode the take: {result.stderr.decode(errors='replace').strip()}")
    if len(result.stdout) != count * FRAME_BYTES:
        raise ValueError(f"The take ends before the requested frame range at {start:g} seconds")
    pixels = np.frombuffer(result.stdout, dtype=np.uint8).reshape(count, SIZE, SIZE, 3)
    return [Image.fromarray(frame) for frame in pixels]


def mouth_corners(value):
    points = np.asarray(value, dtype=float)
    if (points.shape != (2, 2) or not np.isfinite(points).all()
            or np.min(points) < 10 or np.max(points) >= SIZE - 10
            or not 8 <= math.dist(*points) <= 80 or points[0, 0] >= points[1, 0]):
        raise ValueError("Mark left and right lip corners in the cropped square frame")
    return points


def seam_difference(first, second):
    # Exclude the outer background so lighting changes cannot hide a moving head.
    region = (SIZE // 4, SIZE // 12, 3 * SIZE // 4, 5 * SIZE // 6)
    before = np.asarray(first.crop(region), dtype=np.int16)
    after = np.asarray(second.crop(region), dtype=np.int16)
    return float(np.abs(before - after).mean())


def align_rest_poses(sitting, standing, seated, seconds):
    for label, recorded, shared in (("standing", sitting[0], standing), ("seated", sitting[-1], seated)):
        if seam_difference(recorded, shared) > MAX_SEAM_DIFFERENCE:
            raise ValueError(f"The {label} poses do not match. Choose frames where the actor is still in the same pose.")
    # Blend only the brief resting parts around the two seams.
    steps = min(8, max(2, round(.12 * STANDING / seconds)))
    for index in range(steps):
        x = index / steps
        weight = x * x * (3 - 2 * x)
        sitting[index] = Image.blend(standing, sitting[index], weight)
        sitting[-1 - index] = Image.blend(seated, sitting[-1 - index], weight)


def render_video_atlas(source, marks, destination, preview=None, ffmpeg="ffmpeg"):
    source = source.resolve(strict=True)
    if destination.suffix.lower() != ".png":
        raise ValueError("Save the sprite atlas as a PNG file")
    if source in (destination.resolve(), destination.with_suffix(".json").resolve()) or (
            preview and preview.resolve() == source):
        raise ValueError("Input and output files must have different paths")
    rise_start, rise_end = map(float, marks["rise"])
    sit_start, sit_end = map(float, marks["sit"])
    if not (all(math.isfinite(t) for t in (rise_start, rise_end, sit_start, sit_end))
            and 0 <= rise_start < rise_end < sit_start < sit_end):
        raise ValueError("Expected rise and sit time ranges in order in the same take")
    neutral = mouth_corners(marks["mouth"]["neutral"])
    variations = []
    for shape in ("small", "open", "round"):
        sample = marks["mouth"][shape]
        at = float(sample["time"])
        if not rise_end < at < sit_start:
            raise ValueError(f"The {shape} mouth frame must come from the standing part of the take")
        variations.append((at, mouth_corners(sample["corners"])))

    durations = rise_end - rise_start, sit_end - sit_start
    rising = decode_frames(ffmpeg, source, rise_start, count=STANDING + 1, duration=durations[0])
    sitting = decode_frames(ffmpeg, source, sit_start, count=STANDING + 1, duration=durations[1])
    seated, standing = rising[0], rising[-1]
    align_rest_poses(sitting, standing, seated, durations[1])
    expressions = [standing]
    for at, corners in variations:
        face, = decode_frames(ffmpeg, source, at)
        expressions.append(transfer_expression(standing, face, corners, neutral, 1))

    write_atlas(rising, sitting, expressions, destination, preview, durations=durations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("marks", type=Path, help="JSON with the two motion ranges and standing lip frames")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    try:
        if args.marks.resolve() in (args.destination.resolve(), args.destination.with_suffix(".json").resolve()):
            raise ValueError("Save the atlas and its timing file separately from the source marks")
        marks = json.loads(args.marks.read_text(encoding="utf-8-sig"))
        render_video_atlas(args.source, marks, args.destination, args.preview, args.ffmpeg)
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"{error}\n")
