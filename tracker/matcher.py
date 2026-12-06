"""Find the player on the world maps by matching the minimap (SIFT + RANSAC).

All built layers share one FLANN search index, saved to disk so later launches
load it instead of rebuilding it."""

import json
import logging

import cv2
import numpy as np

from .build import built_layers
from .motion import ZOOM_RATIOS

log = logging.getLogger("gimapsync.matcher")

MIN_INLIERS = 8
# Near the current estimate and at exactly the layer's known scale, fewer agreeing
# points are already convincing (e.g. plain cave floors give 5-7).
MIN_INLIERS_KNOWN = 5
KNOWN_SCALE_TOLERANCE = 1.15
LOCAL_RADIUS = 150   # px around the estimate to search when tracking (300 matched no more, 2x slower)
MAX_FEATURES = 400   # strongest minimap features to match (more = slower, not better)
FLANN_PARAMS = {"algorithm": 1, "trees": 4}  # KD-tree
FLANN_CHECKS = 64
# While the minimap is zoomed in (2x underground, 3x indoors) it shows much finer detail
# than the map pictures; matching it shrunk to this size finds more agreeing points
# there (indoor recording: 73% -> 82% of pictures matched). On the normal minimap it
# matches less, so it is only used while zoomed in.
ZOOMED_SHRINK = 0.75

# The images are small: OpenCV's thread pool costs far more CPU than it saves
# (measured 7-11x CPU per frame with 16 threads), so run single-threaded.
cv2.setNumThreads(1)


def minimap_mask(h, w):
    """Round minimap, minus the player arrow in the middle."""
    mask = np.zeros((h, w), np.uint8)
    c, r = (w // 2, h // 2), min(w, h) // 2
    cv2.circle(mask, c, int(r * 0.95), 255, -1)
    cv2.circle(mask, c, int(r * 0.18), 0, -1)
    return mask


class Matcher:
    def __init__(self, track_dir):
        self.metas = built_layers(track_dir)
        if not self.metas:
            raise FileNotFoundError("no map data built")
        self.keys = sorted(self.metas)
        pts, des, slices, start = [], [], {}, 0
        for key in self.keys:
            data = np.load(track_dir / key / "features.npz")
            pts.append(data["pts"])
            des.append(data["des"])
            slices[key] = slice(start, start + len(data["pts"]))
            start += len(data["pts"])
        self.pts = np.concatenate(pts)
        des = np.ascontiguousarray(np.concatenate(des))
        self.slices = slices
        # Coordinate frame of each layer: underground overlays use Teyvat's positions.
        self.frame_of = {k: self.metas[k].get("frame", k) for k in self.keys}
        self.layer_of = np.empty(len(self.pts), dtype=object)
        for key, s in slices.items():
            self.layer_of[s] = key
        # Per frame: point numbers sorted by x, so the nearby search only scans a thin
        # strip instead of every point (Teyvat: 8.7 -> 1.9 ms per match).
        self.by_x = {}
        for f in set(self.frame_of.values()):
            idx = np.concatenate([np.arange(slices[k].start, slices[k].stop) for k in self.keys
                                  if self.frame_of[k] == f])
            idx = idx[np.argsort(self.pts[idx, 0], kind="stable")]
            self.by_x[f] = (idx, self.pts[idx, 0])
        self.sift = cv2.SIFT_create(nfeatures=MAX_FEATURES)
        self.bf = cv2.BFMatcher(cv2.NORM_L2)
        self.index = self._load_index(track_dir, des)
        # The index keeps its own copy of the descriptors. For the nearby search keep
        # an 8-bit copy: SIFT values are whole numbers 0-255, so it is exact and 4x smaller.
        self.des = des.astype(np.uint8)
        del des

    def _load_index(self, track_dir, des):
        sig = {k: [self.metas[k].get("version"), self.slices[k].stop - self.slices[k].start]
               for k in self.keys}
        path, sig_path = track_dir / "index.bin", track_dir / "index.json"
        try:
            if json.loads(sig_path.read_text()) == sig:
                index = cv2.flann_Index()
                if index.load(des, str(path)):
                    log.info("search index loaded (%d features)", len(des))
                    return index
        except (OSError, ValueError, cv2.error):
            pass
        log.info("building search index (%d features)", len(des))
        index = cv2.flann_Index(des, FLANN_PARAMS)
        index.save(str(path))
        sig_path.write_text(json.dumps(sig))
        return index

    def frame(self, layer):
        return self.frame_of.get(layer, layer)

    def locate(self, gray, mask, near=None, scales=None, shrink=1):
        """Match the minimap. near = (frame, x, y) to search only around an estimate
        (in every layer of that frame, e.g. Teyvat surface + underground).
        scales = {frame: known scale}: near the estimate, a match at the known scale
        (or a minimap zoom of it) needs only MIN_INLIERS_KNOWN agreeing points.
        shrink: match the minimap resized by this factor (see ZOOMED_SHRINK).
        Returns (layer, x, y, scale, inliers) in the frame's map pixels, or None."""
        if shrink != 1:
            gray = cv2.resize(gray, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
            mask = cv2.resize(mask, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_NEAREST)
            scales = scales and {k: s / shrink for k, s in scales.items()}
            hit = self.locate(gray, mask, near, scales)
            return hit and (*hit[:3], hit[3] * shrink, hit[4])  # scale per full-size minimap px
        kps, des = self.sift.detectAndCompute(gray, mask)
        if des is None or len(kps) < MIN_INLIERS_KNOWN:
            return None
        scales = scales if near is not None else None
        min_pairs = MIN_INLIERS_KNOWN if scales else MIN_INLIERS
        if near is not None:
            frame, nx, ny = near
            idx, xs = self.by_x.get(frame, (np.empty(0, int), np.empty(0, np.float32)))
            # strip 1 px wider than needed: the exact check below decides (float rounding)
            cand = idx[np.searchsorted(xs, nx - LOCAL_RADIUS - 1):np.searchsorted(xs, nx + LOCAL_RADIUS + 1)]
            p = self.pts[cand]
            # sorted back: same order as a full scan, so matching gives the same result
            sub = np.sort(cand[(np.abs(p[:, 0] - nx) < LOCAL_RADIUS) & (np.abs(p[:, 1] - ny) < LOCAL_RADIUS)])
            if len(sub) < 2:
                return None
            pairs = [(m.queryIdx, sub[m.trainIdx]) for m, n in
                     # stored as uint8, matched as float32: OpenCV's L2 matching is
                     # ~4x slower on uint8; converting this small subset is cheap
                     (p for p in self.bf.knnMatch(des, np.float32(self.des[sub]), k=2) if len(p) == 2)
                     if m.distance < 0.75 * n.distance]
        else:
            idx, dist = self.index.knnSearch(des, 2, params={"checks": FLANN_CHECKS})
            good = dist[:, 0] < 0.5625 * dist[:, 1]  # FLANN gives squared distances (0.75^2)
            pairs = [(q, int(idx[q, 0])) for q in np.flatnonzero(good)]
        best = None
        for layer in {self.layer_of[t] for _, t in pairs}:
            lp = [(q, t) for q, t in pairs if self.layer_of[t] == layer]
            if len(lp) < min_pairs:
                continue
            src = np.float32([kps[q].pt for q, _ in lp])
            dst = self.pts[[t for _, t in lp]]
            M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=5)
            if M is None or inl.sum() < min_pairs:
                continue
            scale = float(np.hypot(M[0, 0], M[1, 0]))
            if not 0.05 < scale < 50:  # degenerate fit (points collapsed), never real
                continue
            if inl.sum() < MIN_INLIERS:  # few points: only at the known scale
                known = (scales or {}).get(self.frame_of[layer])
                if not known or (min(abs(np.log(scale * r / known)) for r in (1, *ZOOM_RATIOS))
                                 > np.log(KNOWN_SCALE_TOLERANCE)):
                    continue
            if best is None or inl.sum() > best[4]:
                h, w = gray.shape
                x, y = M @ np.float32([w / 2, h / 2, 1])
                best = (layer, float(x), float(y), scale, int(inl.sum()))
        return best

    def locate_tracked(self, gray, mask, moves):
        """locate() as the tracker uses it: around the Motion estimate first (at its
        known scales, shrunk when the minimap is zoomed in), then the whole map."""
        near = (moves.layer, *moves.x) if moves.state() != "lost" else None
        hit = self.locate(gray, mask, near, moves.known_scales(), ZOOMED_SHRINK if moves.zoom > 1 else 1)
        if hit is None and near is not None:
            hit = self.locate(gray, mask)  # whole map, all layers
        return hit
