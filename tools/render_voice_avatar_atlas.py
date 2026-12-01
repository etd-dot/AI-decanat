"""Render the 2D avatar from one actor texture and a fixed office plate.

Run with NumPy, SciPy and Pillow. Pillow is needed only to author the atlas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.interpolate import CubicHermiteSpline, PchipInterpolator
from scipy.ndimage import map_coordinates
from voice_avatar import COLUMNS, FRAME_COUNT, SIZE, STANDING

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "assets/source/voice-avatar"

# The last cutout in poses-v2.png is the single source for the whole body.
ACTOR_BOX = (1024, 512, 1536, 1024)
ACTOR_ANCHOR = np.array((1278, 575))
ACTOR_POSITION = np.array((195, 86))
ACTOR_SCALE = .76
SHOULDER_LIMIT = 177
DESK_LIMIT = 359

# Median traces of five repetitions in Telkom University's CC0 sit-to-stand
# data, normalized to the seated and standing poses. Give the lift and descent
# more screen time than in the source exercise so they read clearly at kiosk size.
MOTION_SECONDS = (2.24, 2.14)
RISE_TIMES = (0, .07, .13, .19, .30, .43, .57, .70, .79, .85, .90, .95, 1)
RISE_LIFT = (0, 0, 0, 0, .082, .343, .633, .844, .945, .968, .977, .993, 1)
RISE_LEAN = (0, .123, .411, .701, .823, .900, .781, .614, .393, .188, .054, 0, 0)
SIT_TIMES = (0, .08, .18, .30, .44, .57, .69, .79, .86, .90, .93, .96, 1)
SIT_DROP = (0, .011, .100, .276, .485, .679, .846, .945, .978, .996, 1, 1, 1)
SIT_LEAN = (0, .123, .404, .724, .970, 1.047, .881, .684, .511, .306, .149, .039, 0)


def actor_layer(sheet):
    crop = sheet.crop(ACTOR_BOX)
    sprite = crop.resize(
        tuple(round(size * ACTOR_SCALE) for size in crop.size),
        Image.Resampling.LANCZOS,
    )
    origin = ACTOR_POSITION - (ACTOR_ANCHOR - ACTOR_BOX[:2]) * ACTOR_SCALE
    layer = Image.new("RGBA", (SIZE, SIZE))
    layer.paste(sprite, tuple(np.rint(origin).astype(int)))
    return layer


def smoothstep(t):
    return t * t * (3 - 2 * t)


class ActorRig:
    def __init__(self, layer):
        self.texture = np.asarray(layer, dtype=np.float32).copy()
        self.texture[:, :, :3] *= self.texture[:, :, 3:] / 255
        self.axes = np.arange(SIZE, dtype=np.float32)
        self.horizontal, self.vertical = np.meshgrid(self.axes, self.axes)
        self.lower_body = smoothstep(np.clip(
            (self.axes - SHOULDER_LIMIT) / (DESK_LIMIT - SHOULDER_LIMIT), 0, 1
        ))

    def render(self, seated, lean):
        # Rotate and move the head and shoulders as a unit around the hips.
        # The slight enlargement approximates leaning towards the fixed camera.
        angle, scale = .028 * lean, 1 + .044 * lean
        cosine, sine = np.cos(angle) / scale, np.sin(angle) / scale
        dx, dy = self.horizontal - ACTOR_POSITION[0], self.vertical - 321
        laid_x = cosine * dx + sine * dy + ACTOR_POSITION[0]
        laid_y = -sine * dx + cosine * dy + 321
        x, y = -6 * seated, 59 * seated + 13 * lean
        target_rows = self.axes + y * (1 - self.lower_body)
        source_y = np.interp(laid_y, target_rows, self.axes, left=-2, right=SIZE + 1)
        bend = np.interp(source_y, self.axes, self.lower_body)
        width = 1 - (.07 * seated + .035 * lean) * bend
        centered = laid_x - ACTOR_POSITION[0]
        elbows = np.clip(centered / 88, -1, 1) * bend * (8 * lean + 4 * seated)
        source_x = (centered - x * (1 - bend) + elbows) / width + ACTOR_POSITION[0]
        layer = np.stack([
            map_coordinates(self.texture[:, :, c], (source_y, source_x),
                            order=1, mode="constant", cval=0)
            for c in range(4)
        ], axis=2)
        layer[:, :, :3] *= 255 / np.maximum(layer[:, :, 3:], 1)
        return Image.fromarray(np.rint(layer).clip(0, 255).astype(np.uint8))


def motion_poses(samples, seated, lean):
    poses = np.column_stack((seated, lean))
    tangents = PchipInterpolator(samples, poses).derivative()(samples)
    # Both the lift and tilt start and end at rest.
    tangents[[0, -1]] = 0
    curve = CubicHermiteSpline(samples, poses, tangents)
    return curve(np.arange(1, STANDING) / STANDING)


def face_axes(corners):
    left, right = np.asarray(corners)
    width = np.linalg.norm(right - left)
    along = (right - left) / width
    down = np.array([-along[1], along[0]])
    return (left + right) / 2, along, down, width


def transfer_expression(standing, face, source_corners, target_corners, width_ratio):
    """Match the mouth line, including roll, before feathering the cheek and jaw."""
    origin, across, down, width = face_axes(target_corners)
    source_origin, source_across, source_down, source_width = face_axes(source_corners)
    row, column = np.indices((SIZE, SIZE), dtype=np.float32)
    x = (column - origin[0]) * across[0] + (row - origin[1]) * across[1]
    y = (column - origin[0]) * down[0] + (row - origin[1]) * down[1]
    # Compress the lips and opening near the mouth line while keeping the surrounding skin aligned.
    compressed = np.interp(y, [-12, -5, -1.6, 0, 1.6, 5, 12],
                           [-12, -5, -3, 0, 3, 5, 12])
    along = source_width / (width * width_ratio)
    depth = source_width / width
    source_x = source_origin[0] + x * along * source_across[0] + compressed * depth * source_down[0]
    source_y = source_origin[1] + x * along * source_across[1] + compressed * depth * source_down[1]
    texture = np.asarray(face, dtype=np.float32)
    patch = np.stack(
        [map_coordinates(texture[:, :, channel], (source_y, source_x), order=1, mode="nearest")
         for channel in range(3)],
        axis=2,
    )
    base = np.asarray(standing.convert("RGB"), dtype=np.float32)
    skin = (np.abs(x) < width * .35) & (y > -8.5) & (y < -5)
    light = np.median(base[skin] - patch[skin], axis=0).clip(-22, 22)
    distance = np.hypot(x / (width * .65), (y - .5) / 8.5)
    alpha = np.clip((1 - distance) / .28, 0, 1)[:, :, None]
    result = base + alpha * ((patch + light) - base)
    return Image.fromarray(np.rint(result).clip(0, 255).astype(np.uint8))


def write_atlas(rising, sitting, expressions, destination, preview, *, durations):
    if len(rising) != STANDING + 1 or len(sitting) != STANDING + 1 or len(expressions) != 4:
        raise ValueError("The rendered atlas disagrees with the animation player")
    timing_path = destination.with_suffix(".json")
    if preview and preview.resolve() in (destination.resolve(), timing_path.resolve()):
        raise ValueError("Save the preview separately from the atlas and its timing file")
    frames = [*rising, *sitting[1:-1], *expressions[1:]]
    for left, right in combinations(expressions, 2):
        frames.extend(Image.blend(left, right, alpha) for alpha in (.25, .5, .75))
    atlas = Image.new("RGB", (COLUMNS * SIZE, ((FRAME_COUNT + COLUMNS - 1) // COLUMNS) * SIZE))
    for index, frame in enumerate(frames):
        atlas.paste(frame, ((index % COLUMNS) * SIZE, (index // COLUMNS) * SIZE))
    atlas.save(destination, optimize=True)
    with destination.open("rb") as atlas_file:
        digest = hashlib.file_digest(atlas_file, "sha256").hexdigest()
    timing_path.write_text(json.dumps({
        "atlas_sha256": digest,
        "rise_seconds": durations[0],
        "sit_seconds": durations[1],
    }, indent=2) + "\n", encoding="utf-8")
    if preview:
        sequence = [*rising, *sitting[1:]]
        delays = ([500] + [round(durations[0] * 1000 / STANDING)] * (STANDING - 1) + [700]
                  + [round(durations[1] * 1000 / STANDING)] * (STANDING - 1) + [450])
        sequence[0].save(preview, save_all=True, append_images=sequence[1:], duration=delays, loop=0)


def render_atlas(destination: Path, preview: Path | None):
    plate = Image.open(ART / "office-v2.png").convert("RGBA")
    foreground_mask = Image.new("L", plate.size)
    ImageDraw.Draw(foreground_mask).polygon(
        [(0, 1048), (688, 1048), (768, 816), (776, 805), (787, 798),
         (1173, 790), (1184, 796), (1120, 1048), (1253, 1048),
         (1253, 1253), (0, 1253)],
        fill=255,
    )
    foreground = plate.copy()
    foreground.putalpha(foreground_mask)
    base = plate.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    foreground = foreground.resize((SIZE, SIZE), Image.Resampling.LANCZOS)

    def composite(character):
        return Image.alpha_composite(Image.alpha_composite(base, character), foreground)

    actor = actor_layer(Image.open(ART / "poses-v2.png").convert("RGBA"))
    rig = ActorRig(actor)
    seated = composite(rig.render(1, 0))
    standing = composite(actor)
    rise_poses = motion_poses(RISE_TIMES, 1 - np.asarray(RISE_LIFT), RISE_LEAN)
    sit_poses = motion_poses(SIT_TIMES, SIT_DROP, SIT_LEAN)
    rising = [seated, *(composite(rig.render(*pose)) for pose in rise_poses), standing]
    sitting = [standing, *(composite(rig.render(*pose)) for pose in sit_poses), seated]

    faces = Image.open(ART / "mouths-v3.png").convert("RGB")
    # Raw lip corners on the same actor texture used for standing and sitting.
    neutral_corners = (np.array([(1268, 604), (1299, 601)]) - ACTOR_ANCHOR
                       ) * ACTOR_SCALE + ACTOR_POSITION
    expression_frames = [standing.convert("RGB")]
    for corners, width_ratio in (
        (((315, 477), (520, 453)), .82),
        (((1043, 481), (1240, 459)), .79),
        (((1782, 471), (1946, 452)), .70),
    ):
        expression_frames.append(transfer_expression(standing, faces, corners, neutral_corners, width_ratio))
    write_atlas(rising, sitting, expression_frames, destination, preview, durations=MOTION_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    render_atlas(args.destination, args.preview)
