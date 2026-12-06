"""Find the in-game minimap on screen.

The game always draws the minimap in the top-left corner, so only the top-left
quarter of the game window is scanned (of every display if the game window is
not found). The player arrow marks the minimap centre; the radius starts from
the arrow size (both scale with the game's UI) and is refined to the circle
where the minimap edge is strongest."""

import logging

import cv2
import mss
import numpy as np

from . import arrow
from .inputs import game_window_rect

log = logging.getLogger("gimapsync.autofind")

MIN_EDGE_RATIO = 2.0     # rim edge strength vs. typical edge strength around it


def _rim_strength(grad_x, grad_y, cx, cy, radii, angles):
    """Mean signed radial gradient on circles; the minimap edge is consistent all round."""
    out = []
    sin, cos = np.sin(angles), np.cos(angles)
    h, w = grad_x.shape
    for r in radii:
        xs, ys = (cx + r * sin).astype(int), (cy - r * cos).astype(int)
        ok = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        if ok.mean() < 0.6:
            out.append(0.0)
            continue
        radial = grad_x[ys[ok], xs[ok]] * sin[ok] - grad_y[ys[ok], xs[ok]] * cos[ok]
        out.append(abs(float(radial.mean())))
    return np.array(out)


def find_minimap(bgr):
    """(cx, cy, r, score) of the minimap in an image, or None. score = rim strength ratio."""
    h, w = bgr.shape[:2]
    blobs = arrow.cyan_blobs(bgr, 60, 0.01 * h * w)
    candidates = []
    for bx, by, area in blobs:
        scale = arrow.blob_scale(area)
        heading, score = arrow.match(bgr, bx, by, scale)
        if score < arrow.MAX_SCORE:
            candidates.append((score, (bx, by, scale)))
    if not candidates:
        return None
    gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32), (5, 5), 0)
    gx, gy = cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    angles = np.radians(np.arange(0, 360, 2))
    best = None
    for score, (bx, by, scale) in sorted(candidates)[:5]:
        r0 = arrow.TEMPLATE_MINIMAP_RADIUS * scale  # minimap and arrow scale together
        radii = np.arange(int(r0 * 0.75), int(r0 * 1.25) + 1)
        for ox in range(-4, 5, 2):          # the arrow centre is close to, not exactly at,
            for oy in range(-4, 5, 2):      # the minimap centre
                rim = _rim_strength(gx, gy, bx + ox, by + oy, radii, angles)
                if not rim.any():
                    continue
                i = int(np.argmax(rim))
                ratio = rim[i] / (np.median(rim) + 1e-6)
                if best is None or ratio > best[3]:
                    best = (bx + ox, by + oy, float(radii[i]), float(ratio))
    if best is None or best[3] < MIN_EDGE_RATIO:
        return None
    return best


def find_on_screen(processes):
    """(region, game_rect): screen square around the minimap for mss, or (None, rect)."""
    rect = game_window_rect(processes)
    with mss.MSS() as sct:
        if rect:
            areas = [rect]
        else:
            areas = [(m["left"], m["top"], m["width"], m["height"]) for m in sct.monitors[1:]]
        best = None
        for left, top, width, height in areas:
            quarter = {"left": left, "top": top, "width": width // 2, "height": height // 2}
            img = np.ascontiguousarray(np.array(sct.grab(quarter))[..., :3])
            found = find_minimap(img)
            if found and (best is None or found[3] > best[1][3]):
                best = (quarter, found)
    if best is None:
        log.info("minimap not found (game window: %s)", rect)
        return None, rect
    quarter, (cx, cy, r, ratio) = best
    r = int(round(r * arrow.REGION_RADIUS_FACTOR))  # rim -> full map picture
    region = {"left": quarter["left"] + int(round(cx)) - r, "top": quarter["top"] + int(round(cy)) - r,
              "width": 2 * r, "height": 2 * r}
    log.info("minimap found: %s (edge ratio %.1f, game window %s)", region, ratio, rect)
    return region, rect
