"""The GIMapSync window: full map mode (site + settings panel) and minimap mode
(map only, frameless, always on top, opacity, click-through)."""

import logging
from datetime import datetime

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFormLayout, QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton, QScrollArea,
    QSlider, QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from . import paths, tracking, webmap
from .config import DEFAULT_CONFIG, load_config, save_config
from .hotkeys import HOTKEY_CLICKTHROUGH, HOTKEY_FOLLOW, HOTKEY_MODE, HOTKEY_TRACKING, HOTKEYS
from .keycapture import KeyCapture
from .picker import RegionPicker

log = logging.getLogger("gimapsync")

EDGE = 6  # px of border used to resize the frameless minimap
# In-game controls the tracker reads (config "game_keys"); sprint has two slots.
GAME_KEYS = [("forward", "Forward"), ("back", "Back"), ("left", "Left"), ("right", "Right"),
             ("sprint", "Sprint"), ("walk_toggle", "Walk / run")]


class MapWindow(QWidget):
    def __init__(self, hotkeys, raw_mouse=None):
        super().__init__()
        self.config = load_config()
        self.mini = bool(self.config["mini"])
        self.click_through = False  # never start locked in click-through
        self.hotkeys = hotkeys
        self.raw_mouse = raw_mouse
        self.tracker_thread = None
        self.track_text = ""
        self.last_position = None
        self.switching_to = None  # map layer we navigated the page to
        self.todo = []            # map layers to build / update
        self.record_path = None   # current recording file, None = not recording
        # Save window position/size 1 s after a move or resize ends (not only on close,
        # so a crash or shutdown doesn't lose it).
        self.geometry_timer = QTimer(self)
        self.geometry_timer.setSingleShot(True)
        self.geometry_timer.setInterval(1000)
        self.geometry_timer.timeout.connect(self.save_geometry)

        self.profile = webmap.make_profile(self)
        self.view = QWebEngineView(self)
        self.view.setPage(webmap.MapPage(self.profile, self.view))
        self.view.loadFinished.connect(self.on_load_finished)
        self.view.renderProcessTerminated.connect(
            lambda status, code: log.error("Web page process ended: %s (code %s)", status, code))
        self.view.load(QUrl(webmap.URL + "/"))

        # Header. Row 1: drag handle (minimap), opacity, track on/off, center/drag,
        # mode switch, close. Row 2 (minimap only): REC | coordinates | other status.
        self.bar = QWidget(self)
        self.bar.setStyleSheet(
            "QWidget{background:#1e1e24; color:#ddd;} QPushButton{padding:2px 8px;}"
        )
        self.handle = QLabel(" ⠿ GIMapSync", self.bar)
        self.handle.setCursor(Qt.SizeAllCursor)
        self.handle.installEventFilter(self)
        self.info = QLabel(self.bar)  # row 2; also a drag handle
        self.info.setCursor(Qt.SizeAllCursor)
        self.info.installEventFilter(self)
        self.bar_opacity = self.make_opacity_slider(self.bar)
        self.bar_opacity.setMinimumWidth(50)  # shrinks first when the minimap is narrow
        self.bar_opacity.setMaximumWidth(90)
        self.track_btn = QPushButton(self.bar)   # minimap: tracking on/off
        self.track_btn.clicked.connect(self.toggle_tracking)
        self.follow_btn = QPushButton(self.bar)  # minimap: auto-center <-> drag
        self.follow_btn.clicked.connect(self.toggle_follow)
        self.mode_btn = QPushButton(self.bar)
        self.mode_btn.clicked.connect(self.toggle_mode)
        self.close_btn = QPushButton("✕", self.bar)
        self.close_btn.setFixedWidth(26)
        self.close_btn.clicked.connect(self.close)

        row1 = QHBoxLayout()
        row1.setContentsMargins(4, 0, 2, 0)
        row1.addWidget(self.handle)
        row1.addStretch()
        row1.addWidget(self.bar_opacity)
        row1.addWidget(self.track_btn)
        row1.addWidget(self.follow_btn)
        row1.addWidget(self.mode_btn)
        row1.addWidget(self.close_btn)
        bl = QVBoxLayout(self.bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addLayout(row1)
        self.info.setContentsMargins(6, 0, 4, 2)
        bl.addWidget(self.info)

        self.panel = self.build_settings_panel()

        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.view, 1)
        body.addWidget(self.panel)

        self.root = QVBoxLayout(self)
        self.root.setSpacing(0)
        self.root.addWidget(self.bar)
        self.root.addLayout(body, 1)

        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("MapWindow{background:#1e1e24;}")
        self.setWindowTitle("GIMapSync")

        for hotkey_id, key, _label in HOTKEYS:
            error = self.hotkeys.register(hotkey_id, self.config[key], self.hotkey_action(hotkey_id))
            if error:
                log.warning("Hotkey %s: %s", key, error)
                self.panel_status.setText(error)

        self.apply_mode(restore_geometry=True)
        self.start_tracker()
        self.check_map_updates()

    # ---- settings panel (full mode) -----------------------------------------
    def make_opacity_slider(self, parent):
        slider = QSlider(Qt.Horizontal, parent)
        slider.setRange(20, 100)
        slider.setToolTip("Minimap opacity")
        slider.setValue(int(self.config["opacity"]))
        slider.valueChanged.connect(self.on_opacity)
        return slider

    def build_settings_panel(self):
        panel = QWidget(self)
        panel.setFixedWidth(260)
        panel.setAttribute(Qt.WA_StyledBackground, True)
        panel.setStyleSheet(
            "QWidget{background:#1e1e24; color:#ddd;}"
            "QKeySequenceEdit, QLineEdit{background:#2b2b33; border:1px solid #444; padding:2px;}"
            "QToolButton{border:1px solid #666; border-radius:8px; color:#aaa; font-weight:bold;}"
        )

        def note(text, color="#999"):
            label = QLabel(text, panel)
            label.setWordWrap(True)
            label.setStyleSheet(f"color:{color};")
            return label

        def info(text):
            """Small (i) button: shows a short explanation on hover or click."""
            btn = QToolButton(panel)
            btn.setText("i")
            btn.setFixedSize(16, 16)
            btn.setToolTip(text)
            btn.clicked.connect(lambda: QToolTip.showText(btn.mapToGlobal(QPoint(0, 16)), text, btn))
            return btn

        def section(text, *right):
            row = QHBoxLayout()
            row.addWidget(QLabel(f"<b>{text}</b>", panel))
            row.addStretch()
            for widget in right:
                row.addWidget(widget)
            return row

        title = QLabel("<b>App settings</b>", panel)

        # Minimap opacity
        self.panel_opacity = self.make_opacity_slider(panel)
        self.opacity_label = QLabel(panel)
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(QLabel("Minimap opacity", panel))
        opacity_row.addWidget(self.panel_opacity, 1)
        opacity_row.addWidget(self.opacity_label)

        # Minimap selection: Auto / Manual
        self.find_btn = QPushButton("Auto", panel)
        self.find_btn.setToolTip("Find the game's minimap automatically")
        self.find_btn.clicked.connect(self.auto_find)
        self.pick_btn = QPushButton("Manual", panel)
        self.pick_btn.setToolTip("Drag a square around the game's minimap yourself")
        self.pick_btn.clicked.connect(self.begin_region_pick)
        for btn in (self.find_btn, self.pick_btn):
            btn.setFixedWidth(52)
        find_row = QHBoxLayout()
        find_row.addWidget(QLabel("Minimap selection", panel))
        find_row.addStretch()
        find_row.addWidget(self.find_btn)
        find_row.addWidget(self.pick_btn)
        find_help = note("For auto - keep the game's minimap visible. For manual - switch to the "
                         "game within 5 sec, then drag a square around the minimap.")

        # Tracker on/off, status, warning, record
        self.panel_track_btn = QPushButton(panel)
        self.panel_track_btn.clicked.connect(self.toggle_tracking)
        self.tracker_label = QLabel("Tracker: off", panel)
        self.tracker_label.setWordWrap(True)
        tracker_warning = note("With the tracker on, keep the in-game minimap always visible, and "
                               "do not let this window overlap the game's minimap.", "#e8b04a")
        self.record_btn = QPushButton("Start", panel)
        self.record_btn.setToolTip("Record the minimap + movement keys while you play, "
                                   "for tuning the tracker offline (recordings/ folder)")
        self.record_btn.clicked.connect(self.toggle_recording)
        self.record_label = QLabel(panel)
        self.record_label.setStyleSheet("color:#f77;")
        self.record_label.setWordWrap(True)

        # Map mode: Center / Drag (same as the minimap header button)
        self.panel_follow_btn = QPushButton(panel)
        self.panel_follow_btn.clicked.connect(self.toggle_follow)
        follow_row = QHBoxLayout()
        follow_row.addWidget(QLabel("Map mode", panel))
        follow_row.addWidget(info(
            "Center: the map keeps your position in the middle and switches to the map you are "
            "in (Enkanomiya, caves, ...).\nDrag: move the map freely; your dot still updates.\n"
            "Same as the Center/Drag button in the minimap header."))
        follow_row.addStretch()
        follow_row.addWidget(self.panel_follow_btn)

        # Game keys
        self.game_key_edits = {}
        keys_form = QFormLayout()
        for action, label in GAME_KEYS:
            names = self.config["game_keys"][action]
            names = names if isinstance(names, list) else [names]
            row = QHBoxLayout()
            edits = []
            for slot in range(2 if action == "sprint" else 1):
                edit = KeyCapture(names[slot] if slot < len(names) else None, slot > 0, panel)
                edit.changed.connect(lambda _name, a=action: self.on_game_key_edited(a))
                row.addWidget(edit)
                edits.append(edit)
            self.game_key_edits[action] = edits
            keys_form.addRow(label, row)
        reset_btn = QPushButton("Reset to default", panel)
        reset_btn.clicked.connect(self.reset_game_keys)
        keys_help = note("Your in-game controls, used by the tracker to guess movement. "
                         "(Esc cancels; Delete clears the second sprint key.)")

        # Shortcuts (hotkeys)
        self.hotkey_edits = {}
        hotkeys_form = QFormLayout()
        for hotkey_id, key, label in HOTKEYS:
            edit = QKeySequenceEdit(QKeySequence(self.config[key]), panel)
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            edit.editingFinished.connect(
                lambda hid=hotkey_id, k=key, e=edit: self.on_hotkey_edited(hid, k, e))
            edit.keySequenceChanged.connect(  # the x button clears without editingFinished
                lambda seq, hid=hotkey_id, k=key, e=edit:
                seq.isEmpty() and self.on_hotkey_edited(hid, k, e))
            self.hotkey_edits[key] = edit
            name = QWidget(panel)
            name_row = QHBoxLayout(name)
            name_row.setContentsMargins(0, 0, 0, 0)
            name_row.addWidget(QLabel(label, name))
            if hotkey_id == HOTKEY_CLICKTHROUGH:
                name_row.addWidget(info(
                    "In minimap mode, mouse clicks go through the map window to the game, so the "
                    "map never blocks the game. Press the hotkey again to use the map. "
                    "Only works in minimap mode."))
            hotkeys_form.addRow(name, edit)
        hotkeys_help = note("Click a hotkey box and press the new combination.\n"
                            "Pass-through Clicks only works in minimap mode.")
        self.panel_status = QLabel(panel)
        self.panel_status.setWordWrap(True)
        self.panel_status.setStyleSheet("color:#f77;")

        # Map data, save
        self.build_btn = QPushButton("Build map data", panel)
        self.build_btn.setEnabled(False)
        self.build_btn.clicked.connect(self.build_map_data)
        self.mapdata_label = QLabel("Map data: checking for updates...", panel)
        self.mapdata_label.setWordWrap(True)
        save_btn = QPushButton("Save config", panel)
        save_btn.clicked.connect(self.on_save_clicked)
        self.saved_label = QLabel(panel)
        self.saved_label.setStyleSheet("color:#7c7;")
        save_row = QHBoxLayout()
        save_row.addWidget(save_btn)
        save_row.addWidget(self.saved_label, 1)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.addLayout(section("Record for Debugging", self.record_btn))
        lay.addWidget(self.record_label)
        lay.addSpacing(12)
        lay.addWidget(title)
        lay.addLayout(opacity_row)
        lay.addLayout(find_row)
        lay.addWidget(find_help)
        lay.addSpacing(12)
        lay.addLayout(section("Tracker", self.panel_track_btn))
        lay.addWidget(self.tracker_label)
        lay.addWidget(tracker_warning)
        lay.addLayout(follow_row)
        lay.addSpacing(12)
        lay.addLayout(section("Game keys", reset_btn))
        lay.addLayout(keys_form)
        lay.addWidget(keys_help)
        lay.addSpacing(12)
        lay.addLayout(section("Shortcuts"))
        lay.addLayout(hotkeys_form)
        lay.addWidget(hotkeys_help)
        lay.addWidget(self.panel_status)
        lay.addSpacing(12)
        lay.addWidget(self.build_btn)
        lay.addWidget(self.mapdata_label)
        lay.addSpacing(12)
        lay.addLayout(save_row)
        lay.addStretch()
        self.update_opacity_label()
        scroll = QScrollArea(self)  # scrolls when the window is shorter than the panel
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(panel.width() + 10)
        scroll.setStyleSheet("QScrollArea{background:#1e1e24;}")
        return scroll

    def on_game_key_edited(self, action):
        edits = self.game_key_edits[action]
        names = list(dict.fromkeys(e.name for e in edits if e.name))  # no key twice
        for slot, edit in enumerate(edits):
            edit.set_name(names[slot] if slot < len(names) else None)
        self.config["game_keys"][action] = names if action == "sprint" else names[0]
        save_config(self.config)
        log.info("Game key %s set to %s", action, self.config["game_keys"][action])
        if self.tracker_thread:
            self.tracker_thread.keys_changed = True

    def reset_game_keys(self):
        for action, _label in GAME_KEYS:
            names = DEFAULT_CONFIG["game_keys"][action]
            names = names if isinstance(names, list) else [names]
            for slot, edit in enumerate(self.game_key_edits[action]):
                edit.set_name(names[slot] if slot < len(names) else None)
            self.on_game_key_edited(action)

    def on_hotkey_edited(self, hotkey_id, key, edit):
        text = edit.keySequence().toString()
        if text == self.config[key]:
            return
        error = self.hotkeys.register(hotkey_id, text, self.hotkey_action(hotkey_id))
        if error:
            self.panel_status.setText(error)
            log.warning("Hotkey %s: %s", key, error)
            # Put the previous hotkey back.
            self.hotkeys.register(hotkey_id, self.config[key], self.hotkey_action(hotkey_id))
            edit.setKeySequence(QKeySequence(self.config[key]))
            return
        self.panel_status.clear()
        self.config[key] = text
        save_config(self.config)
        log.info("Hotkey %s set to %r", key, text)

    def on_save_clicked(self):
        self.remember_geometry()
        save_config(self.config)
        self.saved_label.setText(f"Saved {datetime.now():%H:%M:%S}")
        log.info("Config saved from settings panel")

    def hotkey_action(self, hotkey_id):
        return {HOTKEY_MODE: self.toggle_mode,
                HOTKEY_CLICKTHROUGH: self.toggle_click_through,
                HOTKEY_FOLLOW: self.toggle_follow,
                HOTKEY_TRACKING: self.toggle_tracking}[hotkey_id]

    def toggle_follow(self):
        self.set_follow(not self.config["follow"])

    def set_follow(self, on):
        self.config["follow"] = on
        save_config(self.config)
        log.info("Follow: %s", on)
        self.view.page().runJavaScript(f"window.__gimSetFollow && __gimSetFollow({str(on).lower()})")
        self.update_handle()

    # ---- tracker ----------------------------------------------------------------
    def toggle_tracking(self):
        self.set_tracking(not self.config["tracking"])

    def set_tracking(self, on):
        """Off stops the tracker thread, raw mouse input and the page's dot loop,
        so tracking costs nothing while off."""
        self.config["tracking"] = on
        save_config(self.config)
        log.info("Tracking: %s", "on" if on else "off")
        if on:
            self.start_tracker()
        else:
            self.stop_recording()
            self.stop_tracker()
            if self.raw_mouse:
                self.raw_mouse.unregister()
            self.last_position = None
            self.view.page().runJavaScript("window.__gimClearPlayer && __gimClearPlayer()")
            self.on_track_status("off")

    def start_tracker(self, force_find=False):
        self.stop_tracker()
        if tracking.TRACKER_ERROR:
            self.on_track_status(tracking.TRACKER_ERROR)
            log.warning(tracking.TRACKER_ERROR)
            return
        if not self.config["tracking"]:
            if self.raw_mouse:
                self.raw_mouse.unregister()
            self.on_track_status("off")
            return
        if self.raw_mouse:
            self.raw_mouse.register_again()
        self.tracker_thread = tracking.TrackerThread(self.config, self.raw_mouse, force_find,
                                                     self.record_path)
        self.tracker_thread.record_info.connect(self.on_record_info)
        self.tracker_thread.status.connect(self.on_track_status)
        self.tracker_thread.position.connect(self.on_track_position)
        self.tracker_thread.region_found.connect(self.on_region_found)
        self.on_track_status("looking for the minimap" if force_find else "starting")
        self.tracker_thread.start()

    def stop_tracker(self):
        if self.tracker_thread:
            self.tracker_thread.running = False
            self.tracker_thread.wait(5000)
            self.tracker_thread = None

    def toggle_recording(self):
        if self.record_path:
            self.stop_recording()
            return
        if tracking.TRACKER_ERROR:
            return
        self.record_path = paths.RECORD_DIR / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.gimrec"
        log.info("Recording requested: %s", self.record_path)
        if not self.config["tracking"]:
            self.set_tracking(True)  # recording needs the tracker running
        elif self.tracker_thread:
            self.tracker_thread.record_path = self.record_path
        else:
            self.start_tracker()
        self.record_btn.setText("Stop")
        self.record_label.setText("● waiting for the game")
        self.update_handle()

    def stop_recording(self):
        if not self.record_path:
            return
        if self.tracker_thread:
            self.tracker_thread.record_path = None
        log.info("Recording stopped by user: %s", self.record_path)
        self.record_label.setText(f"Saved {self.record_path.name}")
        self.record_path = None
        self.record_btn.setText("Start")
        self.update_handle()

    def on_record_info(self, seconds, size):
        if self.record_path:
            self.record_label.setText(f"● {int(seconds) // 60:02d}:{int(seconds) % 60:02d} · "
                                      f"{size / 2**20:.1f} MB")

    def auto_find(self):
        if not self.config["tracking"]:
            self.config["tracking"] = True  # asking to find the minimap = wants tracking
            save_config(self.config)
        self.start_tracker(force_find=True)

    def on_region_found(self, region, game_rect):
        self.config["track_region"] = region
        self.config["track_game_rect"] = list(game_rect) if game_rect else None
        save_config(self.config)
        self.on_track_status("minimap found")

    def on_track_status(self, text):
        self.track_text = text
        self.tracker_label.setText(f"Tracker: {text}")
        self.update_handle()

    def on_track_position(self, pos):
        """Move the player marker; switch the site to the player's map layer when following."""
        if not self.config["tracking"]:
            return  # a last update queued just before tracking was turned off
        self.last_position = pos
        if pos is None:
            js = "window.__gimSetPlayer && __gimSetPlayer(null, null, null, 'lost', null, 0)"
        else:
            u, v, zoom, state, folder, sigma, layer = pos
            js = (f"window.__gimSetPlayer && __gimSetPlayer({u}, {v}, {zoom}, '{state}', "
                  f"'{folder}', {sigma})")
            self.maybe_switch_layer(layer, state)
        self.view.page().runJavaScript(js)

    def maybe_switch_layer(self, layer_key, state):
        if not self.config["follow"] or state != "live":
            return
        shown = tracking.layers.layer_for_path(self.view.url().path())
        if shown and shown.key == layer_key:
            self.switching_to = None
            return
        if self.switching_to == layer_key:
            return  # already loading it
        target = tracking.layers.BY_KEY[layer_key]
        log.info("Switching map to %s", target.name)
        self.switching_to = layer_key
        self.view.load(QUrl(webmap.URL + target.path))

    def begin_region_pick(self):
        if tracking.TRACKER_ERROR:
            return
        self.pick_btn.setEnabled(False)
        self.countdown = 5
        self.tick_countdown()

    def tick_countdown(self):
        if self.countdown > 0:
            self.pick_btn.setText(f"{self.countdown}s")
            self.countdown -= 1
            QTimer.singleShot(1000, self.tick_countdown)
            return
        self.pick_btn.setText("Manual")
        self.pick_btn.setEnabled(True)
        # One picker per display. Qt keeps each screen's top-left at its real
        # pixel position, so match screens to mss monitors by that.
        screens = {(s.geometry().x(), s.geometry().y()): s for s in QGuiApplication.screens()}
        self.pickers = []
        with tracking.mss.MSS() as sct:
            for monitor in sct.monitors[1:]:
                screen = screens.get((monitor["left"], monitor["top"]))
                if screen is None:
                    log.warning("No Qt screen for monitor %s", monitor)
                    continue
                shot = sct.grab(monitor)
                image = QImage(shot.bgra, shot.width, shot.height, QImage.Format_RGB32).copy()
                picker = RegionPicker(image, monitor, screen.geometry())
                picker.done.connect(self.on_region_picked)
                picker.show()
                self.pickers.append(picker)
        log.info("Region picker shown on %d display(s)", len(self.pickers))
        if not self.pickers:
            self.on_track_status("could not open the picker, see log")

    def on_region_picked(self, region):
        for picker in self.pickers:
            picker.close()
        self.pickers = []
        if region is None:
            return
        # The minimap is round: keep a square centred on the drag (a non-square or
        # off-centre area cuts the circle and confuses the arrow size).
        side = max(region["width"], region["height"])
        region = {"left": region["left"] + (region["width"] - side) // 2,
                  "top": region["top"] + (region["height"] - side) // 2,
                  "width": side, "height": side}
        log.info("Minimap area selected: %s", region)
        self.config["track_region"] = region
        self.config["tracking"] = True
        self.config["track_game_rect"] = None  # manual pick: don't auto-replace it on launch
        rect = tracking.game_window_rect(self.config["game_processes"])
        if rect:
            self.config["track_game_rect"] = list(rect)
        save_config(self.config)
        self.start_tracker()

    # ---- map data (tracker reference maps) --------------------------------------
    def check_map_updates(self):
        if tracking.TRACKER_ERROR:
            self.mapdata_label.setText("Map data: tracker unavailable")
            return
        self.update_thread = tracking.UpdateCheckThread()
        self.update_thread.result.connect(self.on_update_result)
        self.update_thread.start()

    def on_update_result(self, todo, error):
        self.todo = todo
        if error:
            self.mapdata_label.setText("Map data: update check failed (offline?)")
        elif not todo:
            self.mapdata_label.setText("Map data: up to date")
        else:
            names = ", ".join(f"{tracking.layers.BY_KEY[k].name} ({reason})" for k, _, reason in todo)
            self.mapdata_label.setText(f"Map data to build: {names}")
        self.build_btn.setEnabled(bool(todo))

    def build_map_data(self):
        self.build_btn.setEnabled(False)
        self.stop_tracker()
        self.build_thread = tracking.BuildThread(self.todo)
        self.build_thread.progress.connect(lambda text: self.mapdata_label.setText(f"Building: {text}"))
        self.build_thread.finished_all.connect(self.on_build_done)
        self.build_thread.start()

    def on_build_done(self, errors):
        self.mapdata_label.setText("Map data: build failed: " + "; ".join(errors) if errors
                                   else "Map data: up to date")
        self.start_tracker()
        self.check_map_updates()

    # ---- modes -----------------------------------------------------------------
    def apply_mode(self, restore_geometry):
        mini = self.mini
        flags = Qt.Window
        if mini:
            flags |= Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            if self.click_through:
                flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.root.setContentsMargins(*([EDGE] * 4 if mini else [0] * 4))
        self.handle.setVisible(mini)
        self.info.setVisible(mini)
        self.bar.setFixedHeight(46 if mini else 26)
        self.bar_opacity.setVisible(mini)
        self.close_btn.setVisible(mini)
        self.follow_btn.setVisible(mini)
        self.track_btn.setVisible(mini)
        self.panel.setVisible(not mini)
        self.mode_btn.setText("Full map" if mini else "Minimap")
        self.update_handle()
        self.setWindowOpacity(self.config["opacity"] / 100 if mini else 1.0)

        if restore_geometry:
            geom = self.config["geometry_mini" if mini else "geometry_full"]
            if geom:
                self.setGeometry(*geom)
            else:
                self.resize(360, 360) if mini else self.resize(1280, 800)
        self.show()
        self.apply_page_mode()

    def update_handle(self):
        # Row 2, left to right: REC | coordinates (or tracker state) | other (map, click-through)
        parts = []
        if self.record_path:
            parts.append("<span style='color:#f55'>● REC</span>")
        coords, _, other = self.track_text.partition(" · ")  # "x, y (est.) · map name"
        if coords:
            parts.append(coords)
        if other:
            parts.append(other)
        if self.mini and self.click_through:
            parts.append("pass-through")
        self.info.setText(" · ".join(parts))
        on = self.config["tracking"]
        self.track_btn.setText("Track On" if on else "Track Off")
        track_key = self.config["hotkey_tracking"]
        self.track_btn.setToolTip(f"Tracking on: click (or {track_key}) to turn off (saves CPU)" if on
                                  else f"Tracking off: click (or {track_key}) to turn on")
        self.panel_track_btn.setText("Turn off" if on else "Turn on")
        self.panel_track_btn.setToolTip(self.track_btn.toolTip())
        hotkey = self.config["hotkey_follow"]
        if self.config["follow"]:
            self.follow_btn.setText("Center")
            self.follow_btn.setToolTip(f"Auto-center on you. Click (or {hotkey}) for drag mode.")
        else:
            self.follow_btn.setText("Drag")
            self.follow_btn.setToolTip(f"Drag mode: move the map freely. Click (or {hotkey}) to re-center.")
        self.panel_follow_btn.setText(self.follow_btn.text())
        self.panel_follow_btn.setToolTip(self.follow_btn.toolTip())

    def apply_page_mode(self):
        js = "true" if self.mini else "false"
        follow = "true" if self.config["follow"] else "false"
        self.view.page().runJavaScript(
            f"document.documentElement.classList.toggle('gim-mini', {js});"
            "window.dispatchEvent(new Event('resize'));"
            f"window.__gimSetFollow && __gimSetFollow({follow});"
        )

    def on_load_finished(self, ok):
        log.info("Page load %s: %s", "finished" if ok else "FAILED", self.view.url().path())
        self.apply_page_mode()
        if self.last_position is not None:  # the new page doesn't know the player yet
            self.on_track_position(self.last_position)

    def show_from_other_launch(self):
        """Another GIMapSync launch asked us to come to the front."""
        log.info("Second launch: showing the running window")
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def save_geometry(self):
        if self.isVisible() and not self.isMinimized() and not self.isMaximized():
            self.remember_geometry()
            save_config(self.config)

    def moveEvent(self, event):
        self.geometry_timer.start()
        super().moveEvent(event)

    def resizeEvent(self, event):
        self.geometry_timer.start()
        super().resizeEvent(event)

    def changeEvent(self, event):
        """Minimized: freeze the website (no scripts, no rendering); the tracker keeps
        running and the map catches up when the window comes back."""
        if event.type() == QEvent.WindowStateChange:
            page = self.view.page()
            if self.isMinimized():
                page.setVisible(False)
                page.setLifecycleState(QWebEnginePage.LifecycleState.Frozen)
            elif page.lifecycleState() != QWebEnginePage.LifecycleState.Active:
                page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
                page.setVisible(True)
                if self.last_position is not None:
                    self.on_track_position(self.last_position)
            log.info("Window %s, page %s", "minimized" if self.isMinimized() else "restored",
                     page.lifecycleState().name)
        super().changeEvent(event)

    def toggle_mode(self):
        self.remember_geometry()
        self.mini = not self.mini
        self.config["mini"] = self.mini
        save_config(self.config)
        log.info("Mode: %s", "minimap" if self.mini else "full")
        self.apply_mode(restore_geometry=True)

    def toggle_click_through(self):
        if not self.mini:
            log.info("Click-through hotkey ignored in full mode")
            return
        self.click_through = not self.click_through
        log.info("Click-through: %s", self.click_through)
        self.apply_mode(restore_geometry=False)

    def on_opacity(self, value):
        for slider in (self.bar_opacity, getattr(self, "panel_opacity", None)):
            if slider is not None and slider.value() != value:
                slider.setValue(value)
        self.config["opacity"] = value
        save_config(self.config)
        self.update_opacity_label()
        if self.mini:
            self.setWindowOpacity(value / 100)

    def update_opacity_label(self):
        if hasattr(self, "opacity_label"):
            self.opacity_label.setText(f"{self.config['opacity']}%")

    def remember_geometry(self):
        g = self.geometry()
        self.config["geometry_mini" if self.mini else "geometry_full"] = \
            [g.x(), g.y(), g.width(), g.height()]

    def closeEvent(self, event):
        self.remember_geometry()
        save_config(self.config)
        self.hotkeys.unregister_all()
        self.stop_tracker()
        log.info("GIMapSync closing")
        super().closeEvent(event)

    # ---- frameless move / resize (minimap only) --------------------------------
    def edges_at(self, pos: QPoint):
        if not self.mini:
            return Qt.Edges()
        r = self.rect()
        e = Qt.Edges()
        if pos.x() <= EDGE:
            e |= Qt.LeftEdge
        if pos.x() >= r.width() - EDGE:
            e |= Qt.RightEdge
        if pos.y() <= EDGE:
            e |= Qt.TopEdge
        if pos.y() >= r.height() - EDGE:
            e |= Qt.BottomEdge
        return e

    def mouseMoveEvent(self, event):
        e = self.edges_at(event.position().toPoint())
        if e in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif e in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif e & (Qt.LeftEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif e & (Qt.TopEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.mini:
            return
        e = self.edges_at(event.position().toPoint())
        if e:
            self.windowHandle().startSystemResize(e)

    def eventFilter(self, obj, event):
        # Drag the minimap window by its header text (row 1 handle or row 2 status).
        if obj in (self.handle, self.info) and event.type() == event.Type.MouseButtonPress \
                and event.button() == Qt.LeftButton:
            self.windowHandle().startSystemMove()
            return True
        return super().eventFilter(obj, event)
