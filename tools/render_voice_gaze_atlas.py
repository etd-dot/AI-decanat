"""Prepare the 2D gaze and mouth atlas from the supplied decan.mp4 take."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image
from render_voice_avatar_atlas import face_axes
from scipy.ndimage import map_coordinates
from voice_avatar import COLUMNS, SIZE

FPS = 25
IDLE_START = 5.32
LOOK_START = 5.84
LOOK_END = 7.20
CROP = "1440:1440:620:0"
MOUTH_CORNERS = ((236.5, 137.5), (265, 137))


def decode(source, ffmpeg):
    count = round((LOOK_END - IDLE_START) * FPS) + 1
    result = subprocess.run(
        [
            ffmpeg, "-nostdin", "-v", "error", "-ss", str(IDLE_START), "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-frames:v", str(count),
            "-vf", f"fps={FPS},crop={CROP},scale={SIZE}:{SIZE}:flags=lanczos",
            "-threads:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=120,
    )
    pixels = np.frombuffer(result.stdout, dtype=np.uint8).reshape(count, SIZE, SIZE, 3)
    return [Image.fromarray(frame) for frame in pixels]


def mouth_pose(neutral, opening, width_ratio, *, corners=MOUTH_CORNERS):
    """Separate the captured lips while keeping the surrounding face anchored."""
    origin, across, down, width = face_axes(corners)
    rows, columns = np.indices((SIZE, SIZE), dtype=np.float32)
    x = (columns - origin[0]) * across[0] + (rows - origin[1]) * across[1]
    y = (columns - origin[0]) * down[0] + (rows - origin[1]) * down[1]

    radius = width * .44 * width_ratio
    profile = np.maximum(0, 1 - (x / radius) ** 2) ** .68
    upper = -.38 * opening * profile
    lower = .62 * opening * profile
    vertical_falloff = np.clip(1 - np.abs(y) / 13, 0, 1)
    offset = np.where(y < (upper + lower) / 2, -upper, -lower)
    sy = y + offset * vertical_falloff
    horizontal_falloff = np.clip(1 - np.abs(x) / (width * .80), 0, 1) * vertical_falloff
    sx = x * (1 + (1 / width_ratio - 1) * horizontal_falloff)

    source_x = origin[0] + sx * across[0] + sy * down[0]
    source_y = origin[1] + sx * across[1] + sy * down[1]
    base = np.asarray(neutral, dtype=np.float32)
    warped = np.stack([
        map_coordinates(channel, (source_y, source_x), order=1, mode="nearest")
        for channel in base.transpose(2, 0, 1)
    ], axis=2)
    aperture = np.clip(y - upper + .5, 0, 1) * np.clip(lower - y + .5, 0, 1)
    aperture *= profile > .04
    depth = np.clip((y - upper) / (opening + .01), 0, 1)
    interior = np.array([39, 21, 21]) + depth[:, :, None] * np.array([36, 16, 15])
    result = warped + aperture[:, :, None] * (interior - warped)
    return Image.fromarray(np.rint(result).clip(0, 255).astype(np.uint8))


def write_gaze_atlas(look, idle, expressions, destination):
    transitions = [
        Image.blend(left, right, amount)
        for left, right in combinations(expressions, 2)
        for amount in (.25, .5, .75)
    ]
    frames = [*look, *expressions[1:], *transitions, *idle]
    atlas = Image.new("RGB", (COLUMNS * SIZE, ((len(frames) + COLUMNS - 1) // COLUMNS) * SIZE))
    for index, frame in enumerate(frames):
        atlas.paste(frame, ((index % COLUMNS) * SIZE, (index // COLUMNS) * SIZE))
    atlas.save(destination, optimize=True)
    with destination.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    destination.with_suffix(".json").write_text(json.dumps({
        "atlas_sha256": digest,
        "rise_seconds": round(LOOK_END - LOOK_START, 3),
        "sit_seconds": round(LOOK_END - LOOK_START, 3),
        "look_frames": len(look),
        "idle_frames": len(idle),
        "idle_frame_seconds": 1 / FPS,
        "mouth_shapes": len(expressions),
    }, indent=2) + "\n", encoding="utf-8", newline="\n")


def render(source, destination, ffmpeg):
    idle_count = round((LOOK_START - IDLE_START) * FPS)
    source_frames = decode(source, ffmpeg)
    idle, look = source_frames[:idle_count], source_frames[idle_count:]
    neutral = look[-1]
    expressions = (
        neutral, mouth_pose(neutral, 2.8, 1), mouth_pose(neutral, 5.8, 1.02),
        mouth_pose(neutral, 4.7, .72), mouth_pose(neutral, 4.1, .99),
        mouth_pose(neutral, 3.4, .86),
    )
    write_gaze_atlas(look, idle, expressions, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if args.destination.suffix.lower() != ".png" or args.source.resolve() == args.destination.resolve():
        parser.error("Provide a separate PNG destination for the atlas")
    render(args.source, args.destination, args.ffmpeg)
