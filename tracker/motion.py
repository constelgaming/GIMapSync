"""Mix both tracking layers with a 2-D Kalman filter.

Predict (30/s): move by the key-based speed in the arrow (or mouse) direction;
uncertainty grows, faster while moving. Correct (minimap match): blend in the
match by uncertainty; matches far outside the uncertainty are ignored unless
several agree (teleport, or a different map layer).

Also learns walk/run/sprint speeds and the mouse sensitivity from matches.
Positions are pixels on a layer's stitched map (y grows downward = south);
headings are degrees clockwise from north."""

import json
import math

import numpy as np

SPEED_ZOOM = 13  # map zoom the speeds are in (= tracker.build.BUILD_ZOOM)
DEFAULT_SPEEDS = {"walk": 1.2, "run": 3.0, "sprint": 4.8}  # map px / s at SPEED_ZOOM, replaced by learning
MAX_GUESS_S = 5.0      # dead-reckon this long after the last match, then "lost"
LIVE_S = 0.5           # a match this recent counts as "live"
VISION_SIGMA = 0.3     # px, minimap match noise at 20 inliers
SPEED_SIGMA = 0.25     # fraction of speed: uncertainty of key-based motion per second
MOUSE_SIGMA = 0.6      # same, when the direction comes from the mouse
IDLE_Q = 0.3           # px^2/s: unexplained drift while not moving (platforms, pushes)
GATE = 13.8            # chi^2 (2 dof, 99.9 %): beyond this a match is suspicious...
GATE_MIN_PX = 5        # ...if also this far away
CONFIRM = 3            # suspicious matches that must agree to be accepted
SPEED_WINDOW_S = 1.5   # measure speeds over at least this long
# Each speed is the median of recent measurements (saved between runs), not an average:
# many are off in both directions - slower when climbing, blocked or out of stamina,
# much faster in rare cases (wind currents, falling, speed-up skills and gadgets).
SPEED_SAMPLES = {"walk": 200, "run": 200, "sprint": 50}
SPEED_MIN_SAMPLES = 15  # until then keep the saved/default speed (a few can be all odd)
# Long climbs or glides give many odd measurements in a row; those far from the current
# speed are not counted at all.
SPEED_RANGE = (0.5, 2.0)
# Sprint is mostly short presses (a dash, then ~1 s of sprint), so 1.5 s spans almost
# never happen (9 in 4 h of recordings). It is measured over shorter spans, and only in
# the first SPRINT_MEASURE_S after the key went down (held longer it slows: stamina, swimming).
SPRINT_WINDOW_S = 0.5
SPRINT_MEASURE_S = 1.5
IDLE_AFTER_S = 2.0     # no movement keys this long = idle (scan slowly)
IDLE_LIVE_S = 2.5      # while idle, matches come every 2 s: this old still counts as live
IDLE_MAX_GUESS_S = 10.0  # ...and "lost" only after this (standing still, so little drift)
# The minimap's zoom never changes, so each map matches at one fixed scale
# (map px per minimap px; measured: Teyvat 0.63, Chasm 5.0, Enkanomiya 2.5 - the site
# draws maps at different sizes). Scales are kept per coordinate frame: Teyvat's
# underground/indoor overlays are drawn in Teyvat's pixels, so they share its scale.
# Once a frame's scale is known, matches far from it are wrong matches.
# Real matches are within 3.5% of it (99.9% of 10,700 in recordings); the game's own big
# map, when opened over the minimap's spot, matched at 0.90x and moved the dot to wherever
# that map was scrolled, and minimaps caught mid zoom animation came out at 0.77-0.91x.
SCALE_TOLERANCE = 1.08  # accept 1/1.08x .. 1.08x of the known scale
SCALE_KNOWN_AFTER = 5  # accepted matches before the scale is trusted
# The minimap zooms in 2x underground and 3x indoors (and some towns), so a frame
# also matches at its known scale divided by these zoom ratios
# (seen in recordings: Teyvat and its overlays 0.62 -> 0.31 / 0.21).
# Those clusters are tight, so they get a narrower window.
ZOOM_RATIOS = (2, 3)  # only the ones seen; 3/2 let a false match through
ZOOM_TOLERANCE = 1.1
SPEED_REF = "teyvat"   # speeds are kept in this layer's pixels
MOUSE_K_SAMPLES = 50   # mouse sensitivity = median of this many recent measurements


def angle_diff(a, b):
    return (a - b + 180) % 360 - 180


class Motion:
    def __init__(self, store_path):
        self.store_path = store_path
        self.speeds = dict(DEFAULT_SPEEDS)
        self.learned = {k: False for k in DEFAULT_SPEEDS}
        self.mouse_k = None  # degrees of camera turn per raw mouse count
        self.speed_samples = {k: [] for k in DEFAULT_SPEEDS}  # recent measurements (saved)
        try:
            saved = json.loads(store_path.read_text())
            # speeds learned on maps of another zoom: rescale (1 zoom step = 2x pixels)
            factor = 2 ** (SPEED_ZOOM - saved.get("zoom", 12))
            self.speeds.update({k: v * factor for k, v in saved.get("speeds", {}).items()})
            self.learned.update(saved.get("learned", {}))
            self.mouse_k = saved.get("mouse_k")
            for k, vs in saved.get("speed_samples", {}).items():
                self.speed_samples[k] = [v * factor for v in vs]
            self.scales = {k: tuple(v) for k, v in saved.get("scales", {}).items()}
        except (OSError, ValueError):
            pass
        if not hasattr(self, "scales"):
            self.scales = {}        # layer -> (scale, matches seen)
        self.t = None
        self.layer = None           # coordinate frame of the position (e.g. teyvat)
        self.match_layer = None     # layer of the last accepted match (e.g. teyvat_ug)
        self.zoom = 1               # minimap zoom at the last accepted match (2/3: underground/indoors)
        self.x = None               # position estimate, np.array([x, y])
        self.P = None               # 2x2 covariance
        self.heading = None
        self.heading_src = None     # "arrow" / "mouse"
        self.cam_yaw = None
        self.last_arrow_t = -1e9
        self.dx_acc = 0             # mouse counts since the last arrow reading
        self.last_fix_t = -1e9
        self.last_move_t = -1e9
        self.pending = []           # suspicious matches waiting for agreement
        self.mode_since = ((None, False), 0.0)
        self.anchor = None          # (t, pos, mode, heading) start of a speed measurement
        self.k_window = None        # (t0, heading0, dx_sum) for mouse calibration
        self.k_samples = []         # recent mouse_k measurements
        self.inp = {"focused": False, "offset": None, "mode": None, "mouse_dx": 0}

    def save(self):
        # Temp file, then swap: a crash mid-write must not leave a broken file, which
        # the next start would read as "nothing learned" and then overwrite.
        tmp = self.store_path.with_name(self.store_path.name + ".tmp")
        tmp.write_text(json.dumps(
            {"zoom": SPEED_ZOOM, "speeds": self.speeds, "learned": self.learned,
             "mouse_k": self.mouse_k, "scales": self.scales,
             "speed_samples": {k: [round(v, 3) for v in vs] for k, vs in self.speed_samples.items()}},
            indent=2))
        tmp.replace(self.store_path)

    # -- per-layer scale -----------------------------------------------------------------
    def zoom_ratio(self, layer, scale):
        """1 if scale fits the layer's known scale, the minimap zoom ratio if it fits a
        zoomed-in/out minimap, None if it fits neither (a false match)."""
        known = self.scales.get(layer)
        if scale is None or known is None or known[1] < SCALE_KNOWN_AFTER:
            return 1
        if abs(math.log(scale / known[0])) < math.log(SCALE_TOLERANCE):
            return 1
        for r in ZOOM_RATIOS:
            if abs(math.log(scale * r / known[0])) < math.log(ZOOM_TOLERANCE):
                return r
        return None

    def scale_ok(self, layer, scale):
        if scale is not None and scale <= 0:
            return False
        return self.zoom_ratio(layer, scale) is not None

    def known_scales(self):
        """{layer: scale} for layers whose scale is trusted."""
        return {k: s for k, (s, n) in self.scales.items() if n >= SCALE_KNOWN_AFTER}

    def learn_scale(self, layer, scale):
        if scale is None:
            return
        scale *= self.zoom_ratio(layer, scale) or 1  # learn the base (unzoomed) scale
        s, n = self.scales.get(layer, (scale, 0))
        a = 1 / (n + 1) if n < 20 else 0.05  # average at first, then follow slowly
        self.scales[layer] = (math.exp((1 - a) * math.log(s) + a * math.log(scale)), n + 1)

    def speed_factor(self, frame):
        """Map px of this frame per px of the speed reference layer (Chasm ~8x Teyvat)."""
        ref, here = self.scales.get(SPEED_REF), self.scales.get(frame)
        if frame == SPEED_REF or not ref or not here:
            return 1.0
        return here[0] / ref[0]

    # -- layer 2: inputs ---------------------------------------------------------------
    def predict(self, t, inp, arrow):
        dt = 0.0 if self.t is None else min(t - self.t, 2.5)
        self.t = t
        self.inp = inp
        moving = inp["offset"] is not None
        if moving:
            self.last_move_t = t
        key = (inp["mode"], moving)
        if key != self.mode_since[0]:
            self.mode_since = (key, t)

        self.dx_acc += inp["mouse_dx"]
        if arrow is not None:
            self.heading, self.heading_src = arrow, "arrow"
            self.last_arrow_t = t
            if moving:
                self.cam_yaw = (arrow - inp["offset"]) % 360
            self.learn_mouse(t, inp, arrow, self.dx_acc)
            self.dx_acc = 0
        elif t - self.last_arrow_t > 0.35 and self.cam_yaw is not None and self.mouse_k:
            # arrow not readable: turn the camera by the mouse, move relative to it
            self.cam_yaw = (self.cam_yaw + self.mouse_k * self.dx_acc) % 360
            self.dx_acc = 0
            if moving:
                self.heading, self.heading_src = (self.cam_yaw + inp["offset"]) % 360, "mouse"

        if self.x is None:
            return
        if (moving and self.heading is not None and t - self.last_fix_t < MAX_GUESS_S):
            v = self.speeds[inp["mode"]] * self.speed_factor(self.layer)
            h = math.radians(self.heading)
            self.x = self.x + v * dt * np.array([math.sin(h), -math.cos(h)])
            sigma = SPEED_SIGMA if self.heading_src == "arrow" else MOUSE_SIGMA
            q = (sigma * v) ** 2 * dt + IDLE_Q * dt
        else:
            q = IDLE_Q * dt
        self.P = self.P + q * np.eye(2)

    def learn_mouse(self, t, inp, arrow, dx_new):
        """Camera turn per mouse count, from arrow turns while running straight forward."""
        if inp["offset"] != 0:
            self.k_window = None
            return
        if self.k_window is None:
            self.k_window = (t, arrow, 0)
            return
        t0, h0, dx = self.k_window
        dx += dx_new
        self.k_window = (t0, h0, dx)
        if t - t0 >= 0.5:
            turn = angle_diff(arrow, h0)
            if abs(dx) > 100 and 5 < abs(turn) < 120:
                # single samples are very noisy (the character turns after the camera,
                # some even come out negative): use the median of recent ones
                self.k_samples = (self.k_samples + [turn / dx])[-MOUSE_K_SAMPLES:]
                if self.mouse_k is None or len(self.k_samples) >= 5:
                    self.mouse_k = float(np.median(self.k_samples))
            self.k_window = (t, arrow, 0)

    # -- layer 1: minimap match ------------------------------------------------------------
    def correct(self, t, layer, fix, inliers=20, scale=None, match_layer=None):
        """layer: coordinate frame of fix; match_layer: the layer that matched
        (differs for underground overlays, which use Teyvat's frame)."""
        if fix is None:
            return False
        match_layer = match_layer or layer
        if not self.scale_ok(layer, scale):
            return False  # wrong scale for this layer: a false match
        z = np.array(fix, float)
        R = VISION_SIGMA ** 2 * (20 / max(inliers, 8)) * np.eye(2)
        fresh = self.x is not None and t - self.last_fix_t < MAX_GUESS_S
        if fresh and layer == self.layer:
            y = z - self.x
            S = self.P + R
            d2 = float(y @ np.linalg.solve(S, y))
            if d2 <= GATE or np.hypot(*y) < GATE_MIN_PX:
                K = self.P @ np.linalg.inv(S)
                self.x = self.x + K @ y
                self.P = (np.eye(2) - K) @ self.P
                self._accepted(t, z, scale, match_layer)
                return True
        if fresh:  # far away or another layer: wait until several matches agree
            self.pending = [(l, p) for l, p in self.pending
                            if l == layer and np.hypot(*(p - z)) < 30] + [(layer, z)]
            if len(self.pending) < CONFIRM:
                return False
        # first match, after being lost, or confirmed jump: start over here
        self.layer, self.x, self.P = layer, z, R.copy()
        self.anchor = None
        self._accepted(t, z, scale, match_layer)
        return True

    def _accepted(self, t, z, scale, match_layer):
        self.pending = []
        self.last_fix_t = t
        self.match_layer = match_layer
        self.zoom = self.zoom_ratio(self.layer, scale) or 1
        self.learn_scale(self.layer, scale)
        self.learn_speed(t, z)

    def learn_speed(self, t, fix):
        """Speed per mode from matches >= SPEED_WINDOW_S apart while moving straight
        in one mode (short spans are dominated by matching noise)."""
        a = self.anchor
        (mode, moving), since = self.mode_since
        straight = (a is not None and a[3] is not None and self.heading is not None
                    and abs(angle_diff(self.heading, a[3])) < 20)
        if (not moving or self.heading_src != "arrow" or a is None
                or a[2] != self.mode_since or not straight):
            self.anchor = (t, fix, self.mode_since, self.heading)
            return
        if t - a[0] < (SPRINT_WINDOW_S if mode == "sprint" else SPEED_WINDOW_S):
            return
        v = np.hypot(*(fix - a[1])) / (t - a[0]) / self.speed_factor(self.layer)
        self.anchor = (t, fix, self.mode_since, self.heading)
        if mode == "sprint" and a[0] - since > SPRINT_MEASURE_S:
            return
        if not SPEED_RANGE[0] < v / self.speeds[mode] < SPEED_RANGE[1]:
            return
        recent = self.speed_samples[mode] = (self.speed_samples[mode] + [float(v)])[-SPEED_SAMPLES[mode]:]
        if len(recent) >= SPEED_MIN_SAMPLES:
            self.speeds[mode], self.learned[mode] = float(np.median(recent)), True

    # -- output ---------------------------------------------------------------------
    def idle(self, t):
        """No movement keys for a while: position won't change, scan slowly."""
        return t - self.last_move_t > IDLE_AFTER_S

    def state(self):
        if self.x is None or self.t is None:
            return "lost"
        age = self.t - self.last_fix_t
        live, guess = (IDLE_LIVE_S, IDLE_MAX_GUESS_S) if self.idle(self.t) else (LIVE_S, MAX_GUESS_S)
        return "live" if age < live else ("estimated" if age < guess else "lost")

    def sigma(self):
        """1-sigma position uncertainty in px (largest direction)."""
        return float(math.sqrt(max(np.linalg.eigvalsh(self.P)))) if self.P is not None else 0.0

    def summary(self):
        i = self.inp
        if not i["focused"]:
            return "game not in front"
        move = f"{i['mode']} offset {i['offset']:.0f}" if i["offset"] is not None else "idle"
        head = f"heading {self.heading:.0f} ({self.heading_src})" if self.heading is not None else "heading ?"
        k = f"{self.mouse_k:.4f}" if self.mouse_k else "?"
        sp = " ".join(f"{m}={v:.2f}{'' if self.learned[m] else '?'}" for m, v in self.speeds.items())
        return (f"{move}, {head}, mouse_k={k}, speeds px/s: {sp}, state={self.state()}, "
                f"sigma={self.sigma():.2f}px, layer={self.layer}")
