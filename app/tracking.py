"""Background work for the tracker: the tracking loop, the map update check and
map data builds. Each runs in its own QThread and reports through signals."""

import logging
import time

from PySide6.QtCore import QThread, Signal

from . import paths

log = logging.getLogger("gimapsync")

try:  # the tracker is optional; the map works without it
    import cv2
    import mss
    import numpy as np

    from tracker import arrow, autofind, build, layers
    from tracker.inputs import GameInput, RawMouse, game_window_rect  # noqa: F401 (RawMouse used by main)
    from tracker.matcher import Matcher, minimap_mask
    from tracker.motion import Motion
    from tracker.recording import JPEG_QUALITY, Recorder
    TRACKER_ERROR = None
except ImportError as e:
    TRACKER_ERROR = f"Tracker unavailable: {e}. Run: pip install -r requirements.txt"

TICK_HZ = 30          # layer 2 (inputs + dead reckoning) rate
ARROW_EVERY = 3       # read the minimap arrow every 3rd tick (10 Hz)
VISION_EVERY = 6      # minimap match every 6th tick (5 Hz)
EMIT_EVERY = 2        # send the position to the map at most every 2nd tick (15 Hz)
IDLE_SCAN_S = 2.0     # while idle (no movement keys), capture + match only every 2 s (0.5 fps)
GAME_CHECK_S = 5.0    # look for game window size/position changes this often
REFIND_AFTER_S = 10.0 # game in front but no arrow this long: look for the minimap again


class TrackerThread(QThread):
    """Layer 1: minimap match + arrow direction from screen captures.
    Layer 2: dead reckoning from game keys / mouse. Mixed by tracker.motion."""
    status = Signal(str)
    position = Signal(object)            # (u, v, zoom, state, folder, sigma, layer) or None
    region_found = Signal(object, object)  # minimap screen area, game window rect
    record_info = Signal(float, int)       # seconds recorded (game in front), file size

    def __init__(self, config, raw_mouse, force_find=False, record_path=None):
        super().__init__()
        self.config = config
        self.raw_mouse = raw_mouse
        self.force_find = force_find
        self.region = config["track_region"]
        self.game_rect = tuple(config["track_game_rect"]) if config["track_game_rect"] else None
        self.running = True
        self.keys_changed = False  # set by the window after game keys are edited
        self.record_path = record_path  # set/cleared by the window; the loop opens/closes the file

    def run(self):
        try:
            self.track()
        except FileNotFoundError:
            log.warning("Tracker: no map data", exc_info=True)
            self.status.emit("no map data: click 'Build map data'")
        except Exception:
            log.exception("Tracker crashed")
            self.status.emit("error, see log")

    def find_minimap(self, reason):
        log.info("Looking for the minimap (%s)", reason)
        region, rect = autofind.find_on_screen(self.config["game_processes"])
        if region:
            self.region, self.game_rect = region, rect
            self.region_found.emit(region, rect)
        elif self.region is None:
            self.status.emit("minimap not found: open the game, or select manually")
        return region is not None

    def track(self):
        matcher = Matcher(paths.TRACK_DIR)
        moves = Motion(paths.MOTION_PATH)
        game = GameInput(self.config["game_keys"], self.config["game_processes"], self.raw_mouse)
        procs = self.config["game_processes"]
        rect = game_window_rect(procs)
        if self.force_find or self.region is None or (rect and rect != self.game_rect):
            self.find_minimap("manual" if self.force_find else
                              "no area yet" if self.region is None else "game window changed")
        log.info("Tracker started on %s, layers: %s", self.region, ", ".join(matcher.keys))

        tick = 0
        now = time.perf_counter()
        last_scan = last_summary = last_game_check = last_emit_t = last_find = 0.0
        last_save, last_arrow_seen = now, now
        last_emit = None
        mask_for = mask = None
        self.recorder, self.rec_seconds, self.rec_last_t, self.rec_info_t = None, 0.0, None, 0.0
        with mss.MSS() as sct:
            while self.running:
                t0 = time.perf_counter()
                self.update_recorder(moves)
                if self.keys_changed:
                    self.keys_changed = False
                    game.set_keys(self.config["game_keys"])
                    log.info("Game keys changed: %s", self.config["game_keys"])
                inp = game.poll()
                idle = inp["offset"] is None and moves.idle(t0)
                arrow_heading, hit, vision = None, None, False
                # Capture only when this tick reads the arrow or matches (10x/s moving,
                # every IDLE_SCAN_S idle); key polling runs every tick regardless.
                if idle:
                    scan = t0 - last_scan >= IDLE_SCAN_S
                else:
                    scan = tick % ARROW_EVERY == 0 or tick % VISION_EVERY == 0
                    if not scan:
                        tick += 1
                if self.region and scan:
                    try:
                        frame = np.array(sct.grab(self.region))
                    except mss.exception.ScreenShotError:  # lock screen, UAC prompt
                        frame = None
                    if frame is not None:
                        last_scan = t0
                        bgr = np.ascontiguousarray(frame[..., :3])
                        if idle or tick % ARROW_EVERY == 0:
                            arrow_heading = arrow.read_arrow(bgr)
                            if arrow_heading is not None:
                                last_arrow_seen = t0
                        vision = idle or tick % VISION_EVERY == 0
                        if vision:
                            if mask_for != (self.region["width"], self.region["height"]):
                                mask_for = (self.region["width"], self.region["height"])
                                mask = minimap_mask(mask_for[1], mask_for[0])
                            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                            hit = matcher.locate_tracked(gray, mask, moves)
                        tick += 1
                moves.predict(t0, inp, arrow_heading)

                if vision:
                    ms = (time.perf_counter() - t0) * 1000
                    if hit:
                        layer, x, y, scale, inliers = hit
                        used = moves.correct(t0, matcher.frame(layer), (x, y), inliers, scale, layer)
                        log.info("track %s x=%.1f y=%.1f scale=%.2f inliers=%d %.0fms%s%s",
                                 layer, x, y, scale, inliers, ms, " idle" if idle else "",
                                 "" if used else " (ignored)")
                    else:
                        log.info("track lost %.0fms%s", ms, " idle" if idle else "")
                    state = moves.state()
                    if state == "lost":
                        self.status.emit("lost")
                    else:
                        x, y = moves.x
                        where = moves.match_layer or moves.layer
                        self.status.emit(f"{x:.0f}, {y:.0f}" + (" (est.)" if state == "estimated" else "")
                                         + ("" if where == "teyvat" else f" · {layers.BY_KEY[where].name}"))

                self.record_tick(t0, inp, bgr if vision else None, arrow_heading, hit, moves, matcher)

                if t0 - last_emit_t >= EMIT_EVERY / TICK_HZ:
                    out = self.position_out(moves, matcher)
                    if out != last_emit or t0 - last_emit_t >= 1.0:
                        self.position.emit(out)
                        last_emit, last_emit_t = out, t0

                if t0 - last_game_check >= GAME_CHECK_S:
                    last_game_check = t0
                    rect = game_window_rect(procs)
                    if rect and rect != self.game_rect:
                        last_find = t0
                        self.find_minimap("game window changed")
                if (inp["focused"] and not idle and t0 - last_arrow_seen > REFIND_AFTER_S
                        and t0 - last_find > REFIND_AFTER_S):
                    last_find = t0
                    self.find_minimap("no arrow at the minimap area")
                if inp["focused"] and t0 - last_summary >= 1:
                    log.info("motion: %s", moves.summary())
                    last_summary = t0
                if t0 - last_save >= 30:
                    moves.save()
                    last_save = t0
                self.msleep(max(0, int(1000 / TICK_HZ - (time.perf_counter() - t0) * 1000)))
        if self.recorder:
            self.recorder.close()
            log.info("Recording closed: %s (%d bytes)", self.recorder.path, self.recorder.bytes)
        moves.save()
        log.info("Tracker stopped")

    # ---- session recording (Record button) -----------------------------------------
    def update_recorder(self, moves):
        """Open, switch or close the recording file to match self.record_path (set by the window)."""
        if self.record_path and (self.recorder is None or self.recorder.path != self.record_path):
            if self.recorder:
                self.recorder.close()
            self.recorder = Recorder(self.record_path)
            self.recorder.write({"type": "start", "region": self.region, "game_rect": self.game_rect,
                                 "keys": self.config["game_keys"], "speeds": moves.speeds,
                                 "mouse_k": moves.mouse_k})
            log.info("Recording to %s", self.record_path)
        elif not self.record_path and self.recorder:
            self.recorder.close()
            log.info("Recording stopped: %s (%.0f s, %d bytes)", self.recorder.path,
                     self.rec_seconds, self.recorder.bytes)
            self.recorder, self.rec_seconds = None, 0.0

    def record_tick(self, t0, inp, bgr, arrow_heading, hit, moves, matcher):
        """Write this tick (bgr = minimap picture on match ticks, else None) and report progress."""
        if self.recorder and inp["focused"]:  # only while the game is in front
            jpeg = None
            if bgr is not None:
                jpeg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])[1].tobytes()
            self.recorder.write({"t": round(t0, 4), "inp": inp, "arrow": arrow_heading,
                                 "hit": list(hit) if hit else None,
                                 "out": self.position_out(moves, matcher)}, jpeg)
            if self.rec_last_t is not None and t0 - self.rec_last_t < 1:
                self.rec_seconds += t0 - self.rec_last_t
            self.rec_last_t = t0
        else:
            self.rec_last_t = None
        if self.recorder and t0 - self.rec_info_t >= 1:
            self.record_info.emit(self.rec_seconds, self.recorder.bytes)
            self.rec_info_t = t0

    @staticmethod
    def position_out(moves, matcher):
        if moves.x is None:
            return None
        meta = matcher.metas[moves.layer]
        top_row = meta["tile_y0"] + meta["height"] // build.TILE  # tile y above the map
        x, y = moves.x
        return (round(meta["tile_x0"] + x / build.TILE, 5), round(top_row - y / build.TILE, 5),
                meta["zoom"], moves.state(), meta["folder"], round(moves.sigma(), 2), moves.layer)


class UpdateCheckThread(QThread):
    """On launch: compare built map data with the tile versions the site uses."""
    result = Signal(object, str)  # [(layer key, version, reason)], error text

    def run(self):
        try:
            versions = layers.fetch_versions()
            todo = build.needs_build(paths.TRACK_DIR, versions)
            log.info("Map update check: site %s; to build: %s", versions, todo or "nothing")
            self.result.emit(todo, "")
        except Exception as e:
            log.warning("Map update check failed: %s", e)
            self.result.emit([], str(e))


class BuildThread(QThread):
    """Download and prepare map data for the given layers."""
    progress = Signal(str)
    finished_all = Signal(list)  # errors

    def __init__(self, todo):
        super().__init__()
        self.todo = todo

    def run(self):
        errors = []
        for key, version, _reason in self.todo:
            try:
                build.build_any(paths.TRACK_DIR, key, version, progress=self.progress.emit)
            except Exception as e:
                log.exception("Building %s failed", key)
                errors.append(f"{layers.BY_KEY[key].name}: {e}")
        self.finished_all.emit(errors)
