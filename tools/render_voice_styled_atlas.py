"""Transfer the recorded gaze and speech poses to two edited portrait keyframes."""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from PIL import Image
from render_voice_face_atlas import (
    EYES,
    REGION,
    attention_poses,
    face_axes,
    face_points,
    sample,
    write_face_atlas,
)
from render_voice_gaze_atlas import (
    FPS,
    IDLE_START,
    LOOK_START,
    decode,
    mouth_pose,
    write_gaze_atlas,
)
from scipy.interpolate import RBFInterpolator
from voice_avatar import SIZE

HEAD = (170, 2, 343, 229)
LANDMARKS = [10, 21, 54, 103, 67, 109, 338, 297, 332, 284, 251,
             127, 356, 234, 454, 172, 397, 136, 365, 152,
             33, 133, 362, 263, 168, 1, 61, 291, 17, 0]
EYE_LIDS = ((159, 145), (386, 374))
BLINK_STRENGTH = (.08, .30, .67, .97, .87, .59, .31, .12, .03)


def image_pixels(path):
    with Image.open(path) as image:
        return np.array(image.convert("RGB").resize((SIZE, SIZE), Image.Resampling.LANCZOS))


def control_points(points):
    forehead = points[10]
    crown = forehead + .35 * (forehead - points[152])
    return np.vstack((points[LANDMARKS], crown))


def warp_head(image, source, target, fixed, grid):
    x0, y0, x1, y1 = HEAD
    columns, rows, coarse = grid
    controls = np.vstack((target, fixed))
    offsets = np.vstack((source - target, np.zeros_like(fixed)))
    interpolate = RBFInterpolator(controls, offsets, smoothing=2.2)
    flow = interpolate(coarse.reshape(-1, 2)).reshape(coarse.shape).astype(np.float32)
    flow = cv2.resize(flow, (x1 - x0, y1 - y0), interpolation=cv2.INTER_CUBIC)
    return cv2.remap(image, columns + flow[:, :, 0], rows + flow[:, :, 1],
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def blend_poses(low, high, amount, flow_model, face_mask):
    """Align the glasses and hair textures before blending the keyframes."""
    first = cv2.cvtColor(low, cv2.COLOR_RGB2GRAY)
    last = cv2.cvtColor(high, cv2.COLOR_RGB2GRAY)
    rows, columns = np.indices(first.shape, dtype=np.float32)
    forward = flow_model.calc(first, last, None)
    backward = flow_model.calc(last, first, None)
    fraction = np.float32(amount)
    remaining = np.float32(1 - amount)
    aligned_low = cv2.remap(low, columns - fraction * forward[:, :, 0],
                            rows - fraction * forward[:, :, 1],
                            cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    aligned_high = cv2.remap(high, columns - remaining * backward[:, :, 0],
                             rows - remaining * backward[:, :, 1],
                             cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mixed = cv2.addWeighted(aligned_low, 1 - amount, aligned_high, amount, 0)
    # Keep one silhouette around the hair and ears. Blending both outside the
    # registered face can leave a second profile against the empty background.
    silhouette = (low if amount < .5 else high).astype(float)
    return np.rint(silhouette + face_mask * (mixed - silhouette)).astype(np.uint8)


def restyle_motion(frames, up, down, detector):
    lead = round((LOOK_START - IDLE_START) * FPS)
    up_points = control_points(face_points(detector, up))
    down_points = control_points(face_points(detector, down))
    up_source = control_points(face_points(detector, np.asarray(frames[-1])))
    down_source = control_points(face_points(detector, np.asarray(frames[lead])))

    x0, y0, x1, y1 = HEAD
    edge_x, edge_y = (x0, (x0 + x1) / 2, x1 - 1), (y0, (y0 + y1) / 2, y1 - 1)
    fixed = np.array([(x, y) for i, x in enumerate(edge_x) for j, y in enumerate(edge_y)
                      if i != 1 or j != 1])
    rows, columns = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    yy, xx = np.mgrid[y0:y1-1:58j, x0:x1-1:44j]
    grid = (columns, rows, np.dstack((xx, yy)))
    horizontal = np.minimum((columns - 175) / 20, (339 - columns) / 21)
    vertical = np.minimum((rows - 3) / 14, (220 - rows) / 26)
    opacity = np.clip(np.minimum(horizontal, vertical), 0, 1)[:, :, None]
    opacity = opacity * opacity * (3 - 2 * opacity)
    flow_model = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)

    result = []
    for index, frame in enumerate(frames):
        source = control_points(face_points(detector, np.asarray(frame)))
        amount = np.clip((IDLE_START + index / FPS - 6.10) / .55, 0, 1)
        amount = amount * amount * (3 - 2 * amount)
        target = source + (down_points - down_source) * (1 - amount) + (up_points - up_source) * amount
        if amount <= 0:
            patch = warp_head(down, down_points, target, fixed, grid)
        elif amount >= 1:
            patch = warp_head(up, up_points, target, fixed, grid)
        else:
            low = warp_head(down, down_points, target, fixed, grid)
            high = warp_head(up, up_points, target, fixed, grid)
            left = target[LANDMARKS.index(234), 0]
            right = target[LANDMARKS.index(454), 0]
            top = target[0, 1]
            bottom = target[LANDMARKS.index(152), 1]
            face_distance = np.hypot(
                (columns - (left + right) / 2) / ((right - left) * .49),
                (rows - (top + bottom) / 2) / ((bottom - top) * .56),
            )
            face_mask = np.clip((1 - face_distance) / .32, 0, 1)[:, :, None]
            patch = blend_poses(low, high, amount, flow_model, face_mask)
        composed = up.copy()
        original = up[y0:y1, x0:x1].astype(float)
        composed[y0:y1, x0:x1] = np.rint(original + opacity * (patch - original)).astype(np.uint8)
        result.append(Image.fromarray(composed))
    result[-1] = Image.fromarray(up)
    return result[:lead], result[lead:]


def eyelid_pose(neutral, points, columns, rows, amount):
    base = neutral[REGION[1]:REGION[3], REGION[0]:REGION[2]].copy()
    for eye, lids in zip(EYES, EYE_LIDS, strict=True):
        center, across, down, width = face_axes(points, eye)
        x = (columns - center[0]) * across[0] + (rows - center[1]) * across[1]
        y = (columns - center[0]) * down[0] + (rows - center[1]) * down[1]
        upper, lower = (points[list(lids)] - center) @ down
        if upper >= lower:
            continue
        seam = upper + .85 * (lower - upper)
        edge = np.maximum(0, 1 - (x / (width * .53)) ** 2) ** .8
        vertical = np.clip(1 - np.abs(y - seam) / 7.2, 0, 1)
        offset = np.where(y < seam, upper - seam, lower - seam)
        sy = y + offset * amount * edge * vertical
        source_x = center[0] + x * across[0] + sy * down[0]
        source_y = center[1] + x * across[1] + sy * down[1]
        patch = sample(neutral, source_x, source_y)
        distance = np.hypot(x / (width * .64), (y - seam + 1) / 7.8)
        mask = np.clip((1 - distance) / .27, 0, 1)[:, :, None]
        base += mask * (patch - base)
    return base


def render(video, look_up, look_down, model, atlas, ffmpeg):
    frames = decode(video, ffmpeg)
    up, down = image_pixels(look_up), image_pixels(look_down)
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model)), num_faces=1,
    )
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as detector:
        idle, look = restyle_motion(frames, up, down, detector)
        points = face_points(detector, up)

    neutral = look[-1]
    corners = points[[61, 291]]
    mouth = [neutral]
    for opening, width in ((2.5, 1), (5.2, 1.02), (4.2, .72), (3.7, .99), (3, .86)):
        mouth.append(mouth_pose(neutral, opening, width, corners=corners))
    write_gaze_atlas(look, idle, mouth, atlas)

    x0, y0, x1, y1 = REGION
    rows, columns = np.mgrid[y0:y1, x0:x1].astype(float)
    pixels = up.astype(float)
    blink = [eyelid_pose(pixels, points, columns, rows, amount) for amount in BLINK_STRENGTH]
    attention = attention_poses(pixels, points, columns, rows)
    write_face_atlas(atlas, blink, attention, REGION)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("look_up", type=Path)
    parser.add_argument("look_down", type=Path)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("--landmarker", required=True, type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if args.atlas.suffix.lower() != ".png" or args.atlas.resolve() in {
        args.video.resolve(), args.look_up.resolve(), args.look_down.resolve(), args.landmarker.resolve(),
    }:
        parser.error("Provide a separate PNG destination for the atlas")
    render(args.video, args.look_up, args.look_down, args.landmarker, args.atlas, args.ffmpeg)
