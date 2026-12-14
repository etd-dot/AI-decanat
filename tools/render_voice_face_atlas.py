"""Prepare independent blink and eyebrow frames from the 2D avatar take."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

import mediapipe as mp
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates
from voice_avatar import COLUMNS, SIZE

REGION = (215, 72, 292, 111)
EYES = ((33, 133), (362, 263))
BROWS = ((70, 63, 105, 66, 107), (336, 296, 334, 293, 300))
BLINK_START, BLINK_STEP = 8.92, .04
BLINK_BLEND = (.22, .58, .90, 1, .84, .61, .38, .20, .06)
BROW_BLEND = (0, .04, .16, .33, .54, .74, .90, .98, 1, .96, .84, .66, .43, .22, .06, 0)


def face_points(detector, pixels):
    observed = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=pixels))
    if not observed.face_landmarks:
        raise ValueError("The actor's face could not be located")
    return np.array([(p.x * SIZE, p.y * SIZE) for p in observed.face_landmarks[0]])


def face_axes(points, eye):
    first, last = points[list(eye)]
    width = np.linalg.norm(last - first)
    if width < 7:
        raise ValueError("The eyes are too small for a stable overlay")
    right = (last - first) / width
    down = np.array([-right[1], right[0]])
    return (first + last) / 2, right, down, width


def sample(pixels, x, y):
    return np.stack([
        map_coordinates(channel, (y, x), order=1, mode="nearest")
        for channel in pixels.transpose(2, 0, 1)
    ], axis=2)


def blink_pose(base, pixels, neutral_points, visible_points, columns, rows, strength):
    result = base.copy()
    for eye in EYES:
        target, across, down, width = face_axes(neutral_points, eye)
        source, source_across, source_down, source_width = face_axes(visible_points, eye)
        x = (columns - target[0]) * across[0] + (rows - target[1]) * across[1]
        y = (columns - target[0]) * down[0] + (rows - target[1]) * down[1]
        ratio = source_width / width
        sx = source[0] + ratio * (x * source_across[0] + y * source_down[0])
        sy = source[1] + ratio * (x * source_across[1] + y * source_down[1])
        patch = sample(pixels, sx, sy)
        distance = np.hypot(x / (width * .71), (y - .4) / (width * .49))
        mask = np.clip((1 - distance) / .34, 0, 1)[:, :, None] * strength
        result += mask * (patch - result)
    return result


def brow_offset(points, columns, rows):
    offset = np.zeros_like(columns)
    for brow, lift in zip(BROWS, (.62, .38), strict=True):
        curve = points[list(brow)]
        curve = curve[np.argsort(curve[:, 0])]
        center = (curve[0, 0] + curve[-1, 0]) / 2
        width = curve[-1, 0] - curve[0, 0]
        y = np.interp(columns, curve[:, 0], curve[:, 1])
        # Pin the area beneath each brow so the top of the glasses stays put.
        height = np.where(rows > y, 3.2, 5.4)
        distance = np.hypot((columns - center) / (width * .67), (rows - y) / height)
        local = np.clip((1 - distance) / .6, 0, 1)
        offset += lift * local * local * (3 - 2 * local)
    return offset


def attention_poses(pixels, points, columns, rows):
    offset = brow_offset(points, columns, rows)
    return [sample(pixels, columns, rows + amount * offset) for amount in BROW_BLEND]


def write_face_atlas(atlas, blink, attention, region, step=BLINK_STEP):
    x0, y0, x1, y1 = region
    settings_path = atlas.with_suffix(".json")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    sheet = Image.fromarray(np.rint(np.concatenate([*blink, *attention], axis=1))
                            .clip(0, 255).astype(np.uint8))
    output = atlas.with_name(f"{atlas.stem}-face.png")
    sheet.save(output, optimize=True)
    settings["face"] = {
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "region": [x0, y0, x1 - x0, y1 - y0],
        "blink_frames": len(blink),
        "attention_frames": len(attention),
        "frame_seconds": step,
    }
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8", newline="\n")


def render(video, atlas, model, ffmpeg):
    settings_path = atlas.with_suffix(".json")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    neutral_index = settings["look_frames"] - 1
    left, top = (neutral_index % COLUMNS) * SIZE, (neutral_index // COLUMNS) * SIZE
    with Image.open(atlas) as sheet:
        neutral = np.asarray(sheet.crop((left, top, left + SIZE, top + SIZE)).convert("RGB"))
    result = subprocess.run(
        [
            ffmpeg, "-nostdin", "-v", "error", "-ss", str(BLINK_START), "-i", str(video),
            "-map", "0:v:0", "-an", "-sn", "-frames:v", str(len(BLINK_BLEND)),
            "-vf", f"fps=25,crop=1440:1440:620:0,scale={SIZE}:{SIZE}:flags=lanczos",
            "-threads:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        capture_output=True, check=True, timeout=120,
    )
    blink_source = np.frombuffer(result.stdout, dtype=np.uint8).reshape(len(BLINK_BLEND), SIZE, SIZE, 3)
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model)), num_faces=1,
    )
    x0, y0, x1, y1 = REGION
    rows, columns = np.mgrid[y0:y1, x0:x1].astype(float)
    neutral_pixels = neutral.astype(float)
    base = neutral_pixels[y0:y1, x0:x1, :]
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as detector:
        points = face_points(detector, neutral)
        blink = [
            blink_pose(base, frame.astype(float), points, face_points(detector, frame),
                       columns, rows, weight)
            for frame, weight in zip(blink_source, BLINK_BLEND, strict=True)
        ]
    attention = attention_poses(neutral_pixels, points, columns, rows)
    write_face_atlas(atlas, blink, attention, REGION)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("--landmarker", required=True, type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    render(args.video, args.atlas, args.landmarker, args.ffmpeg)
