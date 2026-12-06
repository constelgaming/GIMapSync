"""Record a play session for offline tracker tuning, and replay it.

A recording (recordings/<date>_<time>.gimrec) holds, for every tracker tick while
the game is in front: time, movement inputs (keys, mouse turn), the arrow heading
read live, and what the tracker answered; on minimap-match ticks also the minimap
picture (JPEG, ~5 per second). Nothing else from the screen or keyboard is saved.

File format: "GIMREC1\\n", then records of
    <u32 header length><u32 jpeg length><header JSON><jpeg bytes>
appended as they happen, so a crash only loses the last, partial record."""

import json
import math
import struct
from collections import Counter

MAGIC = b"GIMREC1\n"
JPEG_QUALITY = 80


class Recorder:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        self.path = path
        self.f = open(path, "ab")
        if new:
            self.f.write(MAGIC)
        self.bytes = path.stat().st_size if not new else len(MAGIC)

    def write(self, header, jpeg=None):
        h = json.dumps(header, separators=(",", ":")).encode()
        data = jpeg or b""
        self.f.write(struct.pack("<II", len(h), len(data)) + h + data)
        self.bytes += 8 + len(h) + len(data)

    def close(self):
        self.f.close()


def read_records(path):
    """Yield (header dict, jpeg bytes or None); stops quietly at a cut-off last record."""
    with open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path} is not a GIMapSync recording")
        while True:
            head = f.read(8)
            if len(head) < 8:
                return
            hl, jl = struct.unpack("<II", head)
            h, j = f.read(hl), f.read(jl)
            if len(h) < hl or len(j) < jl:
                return
            yield json.loads(h), (j or None)


def replay(path, track_dir, store_path, out=print):
    """Run the tracker again on a recording and print what it did vs. what it did live.
    The learned motion values are loaded from store_path but not saved."""
    import cv2
    import numpy as np

    from .arrow import read_arrow
    from .matcher import ZOOMED_SHRINK, Matcher, minimap_mask
    from .motion import Motion

    matcher = Matcher(track_dir)
    moves = Motion(store_path)
    moves.save = lambda: None  # replay must not change the learned values
    mask_for, mask = None, None
    ticks = frames = hits = live_hits = arrows = live_arrows = ignored = 0
    arrow_diffs, scales, inliers, layers, jumps, predict_errs, states = [], [], [], Counter(), 0, [], Counter()
    focused_s, last_t, last_fix = 0.0, None, None
    for rec, jpeg in read_records(path):
        if rec.get("type") == "start":
            out(f"session start: area {rec['region']}, game window {rec.get('game_rect')}")
            continue
        ticks += 1
        t = rec["t"]
        if last_t is not None and t - last_t < 1:
            focused_s += t - last_t
        last_t = t
        inp = rec["inp"]
        arrow = rec.get("arrow")
        live_arrows += arrow is not None
        bgr = None
        if jpeg:
            frames += 1
            bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            replay_arrow = read_arrow(bgr)
            if replay_arrow is not None:
                arrows += 1
                if arrow is not None:
                    arrow_diffs.append(abs((replay_arrow - arrow + 180) % 360 - 180))
                arrow = replay_arrow
        moves.predict(t, inp, arrow)
        if bgr is None:
            states[moves.state()] += 1
            continue
        live_hits += rec.get("hit") is not None
        size = (bgr.shape[1], bgr.shape[0])
        if mask_for != size:
            mask_for, mask = size, minimap_mask(size[1], size[0])
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        near = (moves.layer, *moves.x) if moves.state() != "lost" else None
        hit = matcher.locate(gray, mask, near, moves.known_scales(), ZOOMED_SHRINK if moves.zoom > 1 else 1)
        if hit is None and near is not None:
            hit = matcher.locate(gray, mask)
        if hit:
            layer, x, y, scale, n = hit
            frame = matcher.frame(layer)
            est = (moves.layer, *moves.x) if moves.x is not None and moves.state() != "lost" else None
            if moves.correct(t, frame, (x, y), n, scale, layer):
                hits += 1
                scales.append(scale)
                inliers.append(n)
                layers[layer] += 1
                if est and est[0] == frame:
                    predict_errs.append(math.hypot(x - est[1], y - est[2]))
                if last_fix and last_fix[0] == frame and math.hypot(x - last_fix[1], y - last_fix[2]) > 30:
                    jumps += 1
                last_fix = (frame, x, y)
            else:
                ignored += 1
        states[moves.state()] += 1

    def pct(a, b):
        return f"{100 * a / b:.0f}%" if b else "-"

    def med(v):
        return f"{float(np.median(v)):.2f}" if v else "-"

    out(f"\nrecorded: {ticks} ticks, {frames} minimap pictures, ~{focused_s / 60:.1f} min with the game in front")
    out(f"matches used: replay {hits}/{frames} ({pct(hits, frames)}), live {live_hits}/{frames} "
        f"({pct(live_hits, frames)}); ignored by the scale/jump checks: {ignored}")
    out(f"maps matched: {dict(layers) or '-'}")
    out("learned scales: " + ", ".join(f"{k} {s:.2f} ({n})" for k, (s, n) in moves.scales.items()))
    out(f"minimap scale (map px per minimap px): median {med(scales)}, "
        f"range {min(scales):.2f}-{max(scales):.2f}" if scales else "minimap scale: -")
    out(f"inliers per match: median {med(inliers)}")
    out(f"arrow read on pictures: {pct(arrows, frames)}; differs from live by median {med(arrow_diffs)} deg")
    out(f"estimate vs. next match (dead-reckoning error): median {med(predict_errs)} px, "
        f"90th pct {float(np.percentile(predict_errs, 90)):.2f} px" if predict_errs else
        "estimate vs. next match: -")
    out(f"jumps > 30 px between matches: {jumps}")
    total = sum(states.values())
    out("time in state: " + ", ".join(f"{s} {pct(n, total)}" for s, n in states.most_common()))
    out("learned speeds after replay: " + ", ".join(f"{k}={v:.2f}" for k, v in moves.speeds.items())
        + f", mouse_k={moves.mouse_k}")
