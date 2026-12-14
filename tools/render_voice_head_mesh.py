"""Rebuild the gaze transition for the edited decan portrait from its atlas."""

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
from render_voice_face_atlas import attention_poses, face_points, write_face_atlas
from scipy.interpolate import RBFInterpolator
from scipy.ndimage import distance_transform_edt
from voice_avatar import COLUMNS, SIZE, motion_settings

HEAD = (176, 0, 340, 221)
FRAMES = 70
LANDMARKS = [10, 1, 6, 61, 291, 17, 0, 205, 425, 152]

# Matching contour points, clockwise from the left temple around the hair and neck.
DOWN_OUTLINE = [
    (208, 65), (218, 48), (233, 36), (252, 27), (273, 28), (291, 36),
    (305, 49), (309, 64), (309, 85), (310, 97), (308, 108), (305, 117),
    (301, 127), (300, 144), (298, 163), (297, 181), (287, 198), (271, 206),
    (252, 201), (236, 191), (223, 179), (223, 168), (218, 149), (211, 135),
    (207, 123), (201, 115), (206, 104), (207, 88),
]
UP_OUTLINE = [
    (217, 54), (224, 39), (239, 28), (257, 23), (277, 26), (294, 34),
    (306, 47), (308, 64), (308, 80), (312, 89), (312, 101), (308, 113),
    (303, 124), (301, 141), (301, 162), (299, 182), (290, 199), (273, 206),
    (253, 201), (238, 191), (230, 178), (227, 162), (223, 143), (218, 129),
    (216, 115), (214, 102), (214, 91), (215, 72),
]
# Rim corners in matching order. In the lowered pose the far eyelid is partly
# hidden by the frame, so independently mapping eyelid/brow landmarks folds it.
DOWN_RIM = [(202, 116), (231, 122), (225, 133), (213, 132),
            (234, 126), (263, 131), (261, 140), (243, 139)]
UP_RIM = [(216, 94), (244, 94), (245, 107), (222, 110),
          (251, 94), (284, 93), (283, 108), (254, 108)]
# The crown and hairline travel together, independent of the face landmarks.
DOWN_HAIR = [(208, 69), (221, 45), (252, 27), (286, 33), (305, 50), (309, 69),
             (221, 78), (248, 84), (270, 80), (287, 72)]
UP_HAIR = [(215, 64), (227, 36), (258, 23), (287, 30), (305, 47), (309, 67),
           (222, 64), (245, 61), (269, 55), (287, 57)]
COLLAR = [(176, 149), (207, 147), (214, 156), (220, 163), (229, 179),
          (242, 194), (256, 200), (274, 200), (287, 190), (296, 172),
          (305, 147), (318, 139), (340, 139)]


def foreground(rgb, outline):
    """Keep the original hair and ear edges inside a narrow hand-marked trimap."""
    x0, y0, _, _ = HEAD
    rough = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillPoly(rough, [np.array(outline, np.int32) - (x0, y0)], 1)
    margin = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    sure_head = cv2.erode(rough, margin) != 0
    near_head = cv2.dilate(rough, margin) != 0
    trimap = np.full(rough.shape, cv2.GC_BGD, np.uint8)
    trimap[near_head] = cv2.GC_PR_BGD
    trimap[rough != 0] = cv2.GC_PR_FGD
    trimap[sure_head] = cv2.GC_FGD
    models = [np.zeros((1, 65), np.float64) for _ in range(2)]
    cv2.grabCut(rgb, trimap, None, *models, 4, cv2.GC_INIT_WITH_MASK)
    return (trimap & 1).astype(np.uint8)


class TriangleGrid:
    """Rasterize a fixed four-pixel triangular mesh at full image resolution."""

    def __init__(self):
        x0, y0, x1, y1 = HEAD
        x_vertices = (x1 - x0 + 2) // 4 + 1
        y_vertices = (y1 - y0 + 2) // 4 + 1
        gy, gx = np.meshgrid(np.linspace(y0, y1 - 1, y_vertices),
                             np.linspace(x0, x1 - 1, x_vertices), indexing="ij")
        self.vertices = np.stack((gx, gy), axis=-1)
        ys, xs = np.meshgrid(np.linspace(0, y_vertices - 1, y1 - y0),
                             np.linspace(0, x_vertices - 1, x1 - x0), indexing="ij")
        self.row = np.minimum(ys.astype(int), y_vertices - 2)
        self.column = np.minimum(xs.astype(int), x_vertices - 2)
        self.dx = (xs - self.column)[..., None]
        self.dy = (ys - self.row)[..., None]
        self.first_triangle = self.dx + self.dy <= 1

    def rasterize(self, vertices):
        row, col = self.row, self.column
        tl, tr = vertices[row, col], vertices[row, col + 1]
        bl, br = vertices[row + 1, col], vertices[row + 1, col + 1]
        first = tl + self.dx * (tr - tl) + self.dy * (bl - tl)
        second = br + (1 - self.dx) * (bl - br) + (1 - self.dy) * (tr - br)
        return np.where(self.first_triangle, first, second).astype(np.float32)


def texture_and_distance(rgb, mask):
    # Continue foreground colours under the antialiased edge. A bilinear tap
    # there should sample skin or hair, never pull in pixels of the café.
    nearest = distance_transform_edt(1 - mask, return_distances=False, return_indices=True)
    rgb = rgb[nearest[0], nearest[1]].astype(np.float32)
    inside = cv2.distanceTransform(mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    outside = cv2.distanceTransform(1 - mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return np.dstack((rgb, inside - outside))


def aligned_map(flow, source_map, first, last, pixels, strength):
    displacement = cv2.GaussianBlur(flow.calc(first, last, None), (0, 0), .8)
    sample_at = pixels - np.clip(displacement, -8, 8) * strength[..., None]
    return cv2.remap(source_map, sample_at, None, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def blend_face(low, high, phase):
    """Blend lighting gradually while taking fine detail mainly from one pose."""
    low_tone = cv2.GaussianBlur(low, (0, 0), 1.4)
    high_tone = cv2.GaussianBlur(high, (0, 0), 1.4)
    tone = low_tone + phase * (high_tone - low_tone)
    texture = phase + 1.15 * phase * (1 - phase)**2
    details = (1 - texture) * (low - low_tone) + texture * (high - high_tone)
    return np.clip(tone + details, 0, 255)


def smoothstep(value):
    t = np.clip(value, 0, 1)
    return t * t * (3 - 2 * t)


def affine_maps(pixels, phase, low, high):
    low, high = np.asarray(low), np.asarray(high)
    target = low + phase * (high - low)
    plane = np.column_stack((target, np.ones(len(target))))
    maps = np.linalg.lstsq(plane, np.column_stack((low, high)), rcond=None)[0]
    samples = np.dstack((pixels, np.ones(pixels.shape[:2], np.float32)))
    return np.split((samples @ maps).astype(np.float32), 2, axis=-1)


def eye_plane(pixels, phase):
    """Keep the glasses, eyes and brows in one smoothly moving affine plane."""
    down, up = affine_maps(pixels, phase, DOWN_RIM, UP_RIM)
    x, y = up[..., 0], up[..., 1]
    fade = np.minimum.reduce(((x - 201) / 13, (297 - x) / 10,
                              (y - 66) / 12, (126 - y) / 13))
    return down, up, smoothstep(fade)[..., None]


def transition(down, up, detector):
    x0, y0, x1, y1 = HEAD
    area = np.s_[y0:y1, x0:x1]
    low, high = (np.ascontiguousarray(img[area]) for img in (down, up))
    low_mask, high_mask = (foreground(rgb, outline) for rgb, outline in
                           ((low, DOWN_OUTLINE), (high, UP_OUTLINE)))
    low_surface = texture_and_distance(low, low_mask)
    high_surface = texture_and_distance(high, high_mask)

    # Assemble one plate from visible pixels in the two poses. Inpaint only the
    # shared occlusion, which remains behind the head for most of the transition.
    low_hidden = cv2.dilate(low_mask, np.ones((3, 3), np.uint8)) != 0
    high_hidden = cv2.dilate(high_mask, np.ones((3, 3), np.uint8)) != 0
    plate = np.where(high_hidden[..., None], low, high)
    plate = cv2.inpaint(plate, (low_hidden & high_hidden).astype(np.uint8), 3, cv2.INPAINT_TELEA)

    left = np.vstack((DOWN_OUTLINE, DOWN_RIM, face_points(detector, down)[LANDMARKS]))
    right = np.vstack((UP_OUTLINE, UP_RIM, face_points(detector, up)[LANDMARKS]))
    horizontal = np.linspace(x0, x1 - 1, 9)
    vertical = np.linspace(y0 + 1, y1 - 2, 9)
    edge = np.array([(x, y) for x in horizontal for y in (y0, y1 - 1)] +
                    [(x, y) for y in vertical for x in (x0, x1 - 1)])
    left, right = np.vstack((left, edge)), np.vstack((right, edge))
    grid = TriangleGrid()
    samples = grid.vertices.reshape(-1, 2)
    flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    flow.setFinestScale(0)
    rows, cols = np.indices(low.shape[:2], dtype=np.float32)
    pixels = np.stack((cols, rows), axis=-1)
    origin = np.array([x0, y0], np.float32)
    world = pixels + origin
    # Pin the base of the neck to the torso and preserve the original lapels.
    collar_x, collar_y = np.asarray(COLLAR).T
    collar_top = np.interp(world[..., 0], collar_x, collar_y)
    collar = smoothstep((world[..., 1] - collar_top) / 10).astype(np.float32)[..., None]
    neck = smoothstep((world[..., 1] - 147) / 56)[..., None]

    def paint(phase):
        target = left + phase * (right - left)
        # Solve the two maps together so each pixel comes from the same
        # corresponding triangle in the two key poses.
        motion = RBFInterpolator(target, np.hstack((left - target, right - target)),
                                 smoothing=.6)(samples).reshape(*grid.vertices.shape[:2], 4)
        low_map, high_map = [
            grid.rasterize(grid.vertices + displacement) - origin
            for displacement in (motion[..., :2], motion[..., 2:])
        ]
        low_eye, high_eye, eye_weight = eye_plane(world, phase)
        low_map += eye_weight * (low_eye - origin - low_map)
        high_map += eye_weight * (high_eye - origin - high_map)
        low_hair, high_hair = affine_maps(world, phase, DOWN_HAIR, UP_HAIR)
        hair = smoothstep((78 - high_hair[..., 1]) / 19)[..., None]
        low_map += hair * (low_hair - origin - low_map) + neck * (pixels - low_map)
        high_map += hair * (high_hair - origin - high_map) + neck * (pixels - high_map)
        low_warp, high_warp = [
            cv2.remap(surface, uv, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            for surface, uv in ((low_surface, low_map), (high_surface, high_map))
        ]
        distance = (1 - phase) * low_warp[..., 3:] + phase * high_warp[..., 3:]
        alpha = np.clip(distance + .5, 0, 1)
        if 0 < phase < 1:
            low_gray, high_gray = [
                cv2.cvtColor(warp[..., :3].astype(np.uint8), cv2.COLOR_RGB2GRAY)
                for warp in (low_warp, high_warp)
            ]
            weight = np.clip((np.minimum(low_warp[..., 3], high_warp[..., 3]) - 4) / 8, 0, 1)
            weight *= 1 - eye_weight[..., 0]
            weight *= (1 - hair[..., 0]) * (1 - neck[..., 0]) * (1 - collar[..., 0])
            low_uv = aligned_map(flow, low_map, low_gray, high_gray, pixels, phase * weight)
            high_uv = aligned_map(flow, high_map, high_gray, low_gray, pixels, (1 - phase) * weight)
            # Compose both coordinate maps before sampling the actual texture.
            low_rgb, high_rgb = [
                cv2.remap(surface[..., :3], uv, None, cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)
                for surface, uv in ((low_surface, low_uv), (high_surface, high_uv))
            ]
            detail = blend_face(low_rgb, high_rgb, phase)
            # The frontal texture supplies intact brows through the middle.
            eye_detail = low_rgb + smoothstep(phase / .65) * (high_rgb - low_rgb)
            detail += eye_weight * (eye_detail - detail)
            # Use one aligned scalp texture through the middle instead of moving two sets
            # of hair strands against each other.
            hair_detail = low_rgb + smoothstep(phase / .48) * (high_rgb - low_rgb)
            detail += hair * (hair_detail - detail)
        else:
            detail = low_warp[..., :3] if phase == 0 else high_warp[..., :3]
        head = plate + alpha * (detail - plate)
        return head + collar * (high - head)

    # Preserve the initial pose with the same fixed garment as the transition.
    seated = down.copy()
    seated[area] = np.rint(low + collar * (high.astype(np.float32) - low)).astype(np.uint8)
    # Fade the small differences on their matte edges before appreciable motion.
    low_edge = seated[area] - paint(0)
    high_edge = high - paint(1)
    yield seated
    for index in range(1, FRAMES - 1):
        t = index / (FRAMES - 1)
        phase = t**3 * (10 + t * (6 * t - 15))
        ramp = min(1, t / .18, (1 - t) / .18)
        edge_weight = 1 - ramp * ramp * (3 - 2 * ramp)
        edge_correction = edge_weight * (low_edge if t < .5 else high_edge)
        frame = up.copy()
        frame[area] = np.clip(np.rint(paint(phase) + edge_correction), 0, 255).astype(np.uint8)
        yield frame
    yield up


def render(source, destination, model_path):
    settings = motion_settings(source)
    look_count = settings["look_frames"]
    mouth_count = settings["mouth_shapes"]
    pair_count = comb(mouth_count, 2)
    # The seated pose is frame zero. The old loop moved the whole portrait in
    # place, so only keep the speech poses and blends from the remainder.
    frame_count = look_count + mouth_count - 1 + 3 * pair_count
    with Image.open(source) as atlas:
        frames = []
        for index in range(frame_count):
            x, y = (index % COLUMNS) * SIZE, (index // COLUMNS) * SIZE
            frames.append(atlas.crop((x, y, x + SIZE, y + SIZE)).convert("RGB"))
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)))
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as detector:
        neutral = np.asarray(frames[look_count - 1])
        head = [Image.fromarray(frame) for frame in transition(np.asarray(frames[0]), neutral, detector)]
        points = face_points(detector, neutral) if settings.get("face") else None

    output = [*head, *frames[look_count:]]
    rows = (len(output) + COLUMNS - 1) // COLUMNS
    new_atlas = Image.new("RGB", (COLUMNS * SIZE, rows * SIZE))
    for index, frame in enumerate(output):
        new_atlas.paste(frame, (index % COLUMNS * SIZE, index // COLUMNS * SIZE))
    new_atlas.save(destination, optimize=True)
    with destination.open("rb") as file:
        settings["atlas_sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    settings.update(look_frames=FRAMES, idle_frames=0, rise_seconds=1.15, sit_seconds=1.84)
    destination.with_suffix(".json").write_text(json.dumps(settings, indent=2) + "\n",
                                                encoding="utf-8", newline="\n")
    if points is not None:
        refresh_attention(source, destination, settings["face"], neutral, points)


def refresh_attention(source, destination, config, neutral, points):
    face_path = source.with_name(f"{source.stem}-face.png")
    if hashlib.sha256(face_path.read_bytes()).hexdigest() != config["sha256"]:
        raise ValueError(f"Unexpected face atlas checksum: {face_path}")
    x, y, width, height = config["region"]
    with Image.open(face_path) as face:
        # Preserve blink frames from the edited actor.
        blink = [np.asarray(face.crop((i * width, 0, (i + 1) * width, height)).convert("RGB"))
                 for i in range(config["blink_frames"])]
    region = (x, y, x + width, y + height)
    rows, cols = np.mgrid[y:y + height, x:x + width].astype(float)
    attention = attention_poses(neutral.astype(float), points, cols, rows)
    write_face_atlas(destination, blink, attention, region, config["frame_seconds"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    if args.destination.suffix.lower() != ".png" or args.source.resolve() == args.destination.resolve():
        parser.error("Provide a separate PNG destination for the atlas")
    render(args.source, args.destination, args.model)
