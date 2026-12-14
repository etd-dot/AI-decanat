"""Match the skin tone through the edited portrait's tilt and add fine grain."""

from __future__ import annotations

import argparse
import hashlib
import json
from math import comb
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from PIL import Image
from render_voice_face_atlas import brow_offset, face_points
from render_voice_head_mesh import eye_plane
from scipy.ndimage import gaussian_filter1d
from voice_avatar import COLUMNS, SIZE, motion_settings

AREA = (176, 38, 324, 196)
# Corresponding skin samples on the forehead and the lit and shaded cheeks.
LOW_SKIN = np.array([(241, 96), (279, 145), (220, 147)])
HIGH_SKIN = np.array([(247, 70), (286, 123), (226, 123)])


def skin_samples(lab, points):
    return np.array([np.median(lab[y-3:y+4, x-4:x+5].reshape(-1, 3), axis=0)
                     for x, y in np.rint(points).astype(int)])


def motion_phase(count):
    t = np.linspace(0, 1, count)
    return t**3 * (10 + t * (6 * t - 15))


def grade_transition(frames, phase):
    left, top, right, bottom = AREA
    points = LOW_SKIN + phase[:, None, None] * (HIGH_SKIN - LOW_SKIN) - (left, top)
    colors = [cv2.cvtColor(np.asarray(frame.crop(AREA), dtype=np.float32) / 255, cv2.COLOR_RGB2LAB)
              for frame in frames]
    samples = np.array([skin_samples(lab, where) for lab, where in zip(colors, points, strict=True)])
    smooth = gaussian_filter1d(samples, 2, axis=0, mode="nearest")
    # Match the frontal palette while retaining a substantial part of the change in light.
    correction = (smooth[-1] - smooth) * (0.32, 0.82, 0.82)
    rows, cols = np.indices((bottom - top, right - left), dtype=np.float32)
    grid = np.stack((cols, rows), axis=-1)

    for frame, lab, where, change, p in zip(
        frames[:-1], colors[:-1], points[:-1], correction[:-1], phase[:-1], strict=True,
    ):
        distances = np.sum((grid[:, :, None, :] - where)**2, axis=-1)
        weights = np.exp(-distances / (2 * 18**2))
        local = (weights @ change) / weights.sum(axis=-1, keepdims=True)
        center = np.array([249 + 7 * p, 126 - 21 * p]) - (left, top)
        radius = np.linalg.norm((grid - center) / (46, 60), axis=-1)
        skin = np.clip((1 - radius) / .31, 0, 1)
        skin *= np.clip((lab[..., 0] - 25) / 17, 0, 1)
        skin *= np.clip((lab[..., 1] + lab[..., 2] - 12) / 13, 0, 1)
        grade = cv2.cvtColor((lab + skin[..., None] * local).astype(np.float32), cv2.COLOR_LAB2RGB)
        pixels = np.where(skin[..., None] > 0, np.rint(grade * 255), np.asarray(frame.crop(AREA)))
        frame.paste(Image.fromarray(pixels.astype(np.uint8)), AREA[:2])


def forehead_grid(region):
    x, y, width, height = region
    rows, cols = np.indices((height, width), dtype=np.float32)
    grid = np.stack((cols, rows), axis=-1)
    return grid, grid + (x, y)


def move_brows(image, grid, frontal, points, phase):
    lift = np.clip((phase - .3) / .7, 0, 1)
    lift = 1.4 * lift * lift * (3 - 2 * lift)
    if lift == 0:
        return image
    uv = grid.copy()
    uv[..., 1] += lift * brow_offset(points, frontal[..., 0], frontal[..., 1])
    pixels = cv2.remap(np.asarray(image), uv, None, cv2.INTER_CUBIC,
                       borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(pixels)


def add_grain(image, grain):
    pixels = np.asarray(image, dtype=np.int16)
    return Image.fromarray(np.clip(pixels + grain[..., None], 0, 255).astype(np.uint8))


def write_finish(source, destination, model_path):
    settings = motion_settings(source)
    look = settings["look_frames"]
    mouth = settings["mouth_shapes"]
    count = look + mouth - 1 + 3 * comb(mouth, 2) + settings["idle_frames"]
    with Image.open(source) as atlas:
        frames = []
        for i in range(count):
            x, y = (i % COLUMNS) * SIZE, (i // COLUMNS) * SIZE
            frames.append(atlas.crop((x, y, x + SIZE, y + SIZE)).convert("RGB"))
        output = Image.new("RGB", atlas.size)

    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)))
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as detector:
        points = face_points(detector, np.asarray(frames[look - 1]))
    phase = motion_phase(look)
    grade_transition(frames[:look], phase)
    left, top, right, bottom = AREA
    grid, coordinates = forehead_grid((left, top, right - left, bottom - top))
    for i, frame in enumerate(frames):
        p = phase[i] if i < look else 1
        if p > .3:
            _, frontal, _ = eye_plane(coordinates, p)
            frame.paste(move_brows(frame.crop(AREA), grid, frontal, points, p), (left, top))
    # The grain is identical at each screen coordinate throughout the take.
    grain = np.rint(np.random.default_rng(42).normal(0, 1.4, (SIZE, SIZE))).clip(-4, 4)
    grain = grain.astype(np.int16)
    for i, frame in enumerate(frames):
        output.paste(add_grain(frame, grain), ((i % COLUMNS) * SIZE, (i // COLUMNS) * SIZE))

    face = settings.get("face")
    if face:
        overlay_path = source.with_name(f"{source.stem}-face.png")
        if hashlib.sha256(overlay_path.read_bytes()).hexdigest() != face["sha256"]:
            raise ValueError(f"Unexpected face atlas checksum: {overlay_path}")
        x, y, width, height = face["region"]
        with Image.open(overlay_path) as overlay:
            patch_grain = grain[y:y+height, x:x+width]
            blink = face["blink_frames"]
            output_overlay = Image.new("RGB", (width * blink, height))
            grid, frontal = forehead_grid((x, y, width, height))
            for i in range(blink):
                patch = overlay.crop((i * width, 0, (i + 1) * width, height)).convert("RGB")
                output_overlay.paste(add_grain(move_brows(patch, grid, frontal, points, 1),
                                              patch_grain), (i * width, 0))
        overlay_destination = destination.with_name(f"{destination.stem}-face.png")
        output_overlay.save(overlay_destination, optimize=True)
        face["attention_frames"] = 0
        face["sha256"] = hashlib.sha256(overlay_destination.read_bytes()).hexdigest()

    output.save(destination, optimize=True)
    with destination.open("rb") as file:
        settings["atlas_sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    destination.with_suffix(".json").write_text(json.dumps(settings, indent=2) + "\n",
                                                encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    if args.destination.suffix.lower() != ".png" or args.source.resolve() == args.destination.resolve():
        parser.error("Provide a separate PNG destination for the finished portrait")
    write_finish(args.source, args.destination, args.model)
