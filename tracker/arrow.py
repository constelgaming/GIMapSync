"""Read the player arrow (direction the character faces / moves) from screen pixels.

The arrow is compared against assets/arrow_template.png rotated in 1-degree
steps; colour + shape decide the angle. Headings are degrees clockwise from
north (up)."""

import math
from pathlib import Path

import cv2
import numpy as np

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "assets" / "arrow_template.png"
TEMPLATE_HEADING = 307.9        # direction the arrow in the template points
TEMPLATE_MINIMAP_RADIUS = 126.0  # minimap rim radius (px) in the screenshot the template is from
# The detected rim is the inner edge of the minimap's soft border; the map picture
# reaches ~10 % further (a manually picked area on the real game had radius ~143
# where the rim was found at 130). Auto-found areas use this much of the rim radius.
REGION_RADIUS_FACTOR = 1.07
# Bright saturated cyan: the arrow's core passes, the maps' teal water doesn't.
HUE, MIN_SAT, MIN_VAL = (80, 105), 170, 200
MAX_SCORE = 2500          # mean squared colour difference above this = not the arrow

_template = None          # (bgr, alpha, core area = template pixels passing the colour test)
_rotations = {}           # scale -> (bgrs, alphas, areas) for 360 angles


def _colour_mask(bgr):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 0] >= HUE[0]) & (hsv[..., 0] <= HUE[1])
            & (hsv[..., 1] >= MIN_SAT) & (hsv[..., 2] >= MIN_VAL)).astype(np.uint8)


def _load():
    global _template
    if _template is None:
        t = cv2.imread(str(TEMPLATE_PATH), cv2.IMREAD_UNCHANGED)
        core = int(((t[..., 3] > 200) & (_colour_mask(t[..., :3]) > 0)).sum())
        _template = (t[..., :3], t[..., 3], core)
    return _template


def blob_scale(area):
    """Arrow size relative to the template, from a colour blob's area."""
    return math.sqrt(area / _load()[2])


def _rotated(scale):
    """Template scaled to the arrow size, rotated clockwise by 0..359 degrees."""
    key = round(scale * 20) / 20  # 5 % steps, so small size noise reuses the cache
    if key not in _rotations:
        if len(_rotations) >= 2:  # tracking uses one size; auto-find tries others briefly
            _rotations.pop(next(iter(_rotations)))
        bgr, alpha, _ = _load()
        core = ((alpha > 200) & (_colour_mask(bgr) > 0)).astype(np.uint8) * 255
        bgr = cv2.resize(bgr, None, fx=key, fy=key, interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, None, fx=key, fy=key, interpolation=cv2.INTER_AREA)
        core = cv2.resize(core, None, fx=key, fy=key, interpolation=cv2.INTER_AREA)
        m = cv2.moments(alpha)
        c = (m["m10"] / m["m00"], m["m01"] / m["m00"])
        side = int(math.hypot(*alpha.shape)) + 2
        shift = np.array([side / 2 - c[0], side / 2 - c[1]])
        bgrs, alphas, core_centres = [], [], []
        for angle in range(360):
            M = cv2.getRotationMatrix2D(c, -angle, 1.0)  # negative = clockwise
            M[:, 2] += shift                             # centroid -> canvas centre
            bgrs.append(cv2.warpAffine(bgr, M, (side, side)))
            alphas.append(cv2.warpAffine(alpha, M, (side, side)))
            mc = cv2.moments(cv2.warpAffine(core, M, (side, side)))
            core_centres.append((mc["m10"] / mc["m00"], mc["m01"] / mc["m00"]))
        alphas = np.uint8(alphas)[..., None]  # stored as uint8: 4x less memory than float
        # core_centres: where the bright core's centre is in each rotated canvas; a
        # colour blob's centre is that core centre, so templates are aligned by it.
        _rotations[key] = (np.uint8(bgrs), alphas, alphas.sum(axis=(1, 2, 3), dtype=np.float32) / 255,
                           np.float32(core_centres))
    return _rotations[key]


def cyan_blobs(frame_bgr, min_area, max_area):
    """[(cx, cy, area)] of arrow-coloured blobs."""
    mask = cv2.morphologyEx(_colour_mask(frame_bgr), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, _, stats, cents = cv2.connectedComponentsWithStats(mask)
    return [(cents[i][0], cents[i][1], int(stats[i, 4])) for i in range(1, n)
            if min_area <= stats[i, 4] <= max_area]


def match(frame_bgr, bx, by, scale):
    """(heading, score) of an arrow of this size whose bright core is centred at
    (bx, by) (a colour blob's centre); lower score = more arrow-like."""
    bgrs, alphas, areas, core_centres = _rotated(scale)
    side = bgrs.shape[1]
    h, w = frame_bgr.shape[:2]

    def scores(angles, ox=0, oy=0):
        out = np.full(len(angles), np.inf)
        idx, patches = [], []
        for i, a in enumerate(angles):
            x0 = int(round(bx - core_centres[a, 0])) + ox
            y0 = int(round(by - core_centres[a, 1])) + oy
            if 0 <= x0 and 0 <= y0 and x0 + side <= w and y0 + side <= h:
                idx.append(i)
                patches.append(frame_bgr[y0:y0 + side, x0:x0 + side])
        if idx:
            a = angles[idx]
            diff = (np.float32(bgrs[a]) - np.float32(patches)) ** 2
            out[idx] = (diff * (np.float32(alphas[a]) / 255)).sum(axis=(1, 2, 3)) / areas[a]
        return out

    coarse = np.arange(0, 360, 6)
    best = int(coarse[np.argmin(scores(coarse))])
    fine = np.arange(best - 4, best + 5) % 360
    score, angle = min((s, a) for ox in (-1, 0, 1) for oy in (-1, 0, 1)
                       for s, a in zip(scores(fine, ox, oy), fine))
    return (TEMPLATE_HEADING + int(angle)) % 360, float(score)


def read_arrow(frame_bgr):
    """Heading of the player arrow at the centre of a minimap capture, or None.
    The arrow's size follows from the minimap's size, and it sits at the centre,
    so this works even when the arrow touches similar colours on the map."""
    h, w = frame_bgr.shape[:2]
    r = min(h, w) / 2
    scale = (r / REGION_RADIUS_FACTOR) / TEMPLATE_MINIMAP_RADIUS
    expected = _load()[2] * scale ** 2
    near = [b for b in cyan_blobs(frame_bgr, 0.4 * expected, 2.5 * expected)
            if math.hypot(b[0] - w / 2, b[1] - h / 2) < 0.15 * r]
    if not near:
        return None
    bx, by, _ = min(near, key=lambda b: math.hypot(b[0] - w / 2, b[1] - h / 2))
    heading, score = match(frame_bgr, bx, by, scale)
    return heading if score < MAX_SCORE else None
