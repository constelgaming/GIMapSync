"""The settings panel shown beside the map in full map mode."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QFormLayout, QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton, QScrollArea,
    QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from .hotkeys import HOTKEY_CLICKTHROUGH, HOTKEYS
from .keycapture import KeyCapture

# In-game controls the tracker reads (config "game_keys"); sprint has two slots.
GAME_KEYS = [("forward", "Forward"), ("back", "Back"), ("left", "Left"), ("right", "Right"),
             ("sprint", "Sprint"), ("walk_toggle", "Walk / run")]


def build_settings_panel(win):
    """Build the full-map settings panel (in a scroll area). Its widgets are set on
    win under the names MapWindow's handlers use (win.record_btn, win.panel_status, ...)."""
    panel = QWidget(win)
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
    win.panel_opacity = win.make_opacity_slider(panel)
    win.opacity_label = QLabel(panel)
    opacity_row = QHBoxLayout()
    opacity_row.addWidget(QLabel("Minimap opacity", panel))
    opacity_row.addWidget(win.panel_opacity, 1)
    opacity_row.addWidget(win.opacity_label)

    # Minimap selection: Auto / Manual
    win.find_btn = QPushButton("Auto", panel)
    win.find_btn.setToolTip("Find the game's minimap automatically")
    win.find_btn.clicked.connect(win.auto_find)
    win.pick_btn = QPushButton("Manual", panel)
    win.pick_btn.setToolTip("Drag a square around the game's minimap yourself")
    win.pick_btn.clicked.connect(win.begin_region_pick)
    for btn in (win.find_btn, win.pick_btn):
        btn.setFixedWidth(52)
    find_row = QHBoxLayout()
    find_row.addWidget(QLabel("Minimap selection", panel))
    find_row.addStretch()
    find_row.addWidget(win.find_btn)
    find_row.addWidget(win.pick_btn)
    find_help = note("For auto - keep the game's minimap visible. For manual - switch to the "
                     "game within 5 sec, then drag a square around the minimap.")

    # Tracker on/off, status, warning, record
    win.panel_track_btn = QPushButton(panel)
    win.panel_track_btn.clicked.connect(win.toggle_tracking)
    win.tracker_label = QLabel("Tracker: off", panel)
    win.tracker_label.setWordWrap(True)
    tracker_warning = note("With the tracker on, keep the in-game minimap always visible, and "
                           "do not let this window overlap the game's minimap.", "#e8b04a")
    win.record_btn = QPushButton("Start", panel)
    win.record_btn.setToolTip("Record the minimap + movement keys while you play, "
                               "for tuning the tracker offline (recordings/ folder)")
    win.record_btn.clicked.connect(win.toggle_recording)
    win.record_label = QLabel(panel)
    win.record_label.setStyleSheet("color:#f77;")
    win.record_label.setWordWrap(True)

    # Map mode: Center / Drag (same as the minimap header button)
    win.panel_follow_btn = QPushButton(panel)
    win.panel_follow_btn.clicked.connect(win.toggle_follow)
    follow_row = QHBoxLayout()
    follow_row.addWidget(QLabel("Map mode", panel))
    follow_row.addWidget(info(
        "Center: the map keeps your position in the middle and switches to the map you are "
        "in (Enkanomiya, caves, ...).\nDrag: move the map freely; your dot still updates.\n"
        "Same as the Center/Drag button in the minimap header."))
    follow_row.addStretch()
    follow_row.addWidget(win.panel_follow_btn)

    # Game keys
    win.game_key_edits = {}
    keys_form = QFormLayout()
    for action, label in GAME_KEYS:
        names = win.config["game_keys"][action]
        names = names if isinstance(names, list) else [names]
        row = QHBoxLayout()
        edits = []
        for slot in range(2 if action == "sprint" else 1):
            edit = KeyCapture(names[slot] if slot < len(names) else None, slot > 0, panel)
            edit.changed.connect(lambda _name, a=action: win.on_game_key_edited(a))
            row.addWidget(edit)
            edits.append(edit)
        win.game_key_edits[action] = edits
        keys_form.addRow(label, row)
    reset_btn = QPushButton("Reset to default", panel)
    reset_btn.clicked.connect(win.reset_game_keys)
    keys_help = note("Your in-game controls, used by the tracker to guess movement. "
                     "(Esc cancels; Delete clears the second sprint key.)")

    # Shortcuts (hotkeys)
    win.hotkey_edits = {}
    hotkeys_form = QFormLayout()
    for hotkey_id, key, label in HOTKEYS:
        edit = QKeySequenceEdit(QKeySequence(win.config[key]), panel)
        edit.setMaximumSequenceLength(1)
        edit.setClearButtonEnabled(True)
        edit.editingFinished.connect(
            lambda hid=hotkey_id, k=key, e=edit: win.on_hotkey_edited(hid, k, e))
        edit.keySequenceChanged.connect(  # the x button clears without editingFinished
            lambda seq, hid=hotkey_id, k=key, e=edit:
            seq.isEmpty() and win.on_hotkey_edited(hid, k, e))
        win.hotkey_edits[key] = edit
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
    win.panel_status = QLabel(panel)
    win.panel_status.setWordWrap(True)
    win.panel_status.setStyleSheet("color:#f77;")

    # Map data, save
    win.build_btn = QPushButton("Build map data", panel)
    win.build_btn.setEnabled(False)
    win.build_btn.clicked.connect(win.build_map_data)
    win.mapdata_label = QLabel("Map data: checking for updates...", panel)
    win.mapdata_label.setWordWrap(True)
    save_btn = QPushButton("Save config", panel)
    save_btn.clicked.connect(win.on_save_clicked)
    win.saved_label = QLabel(panel)
    win.saved_label.setStyleSheet("color:#7c7;")
    save_row = QHBoxLayout()
    save_row.addWidget(save_btn)
    save_row.addWidget(win.saved_label, 1)

    lay = QVBoxLayout(panel)
    lay.setContentsMargins(12, 12, 12, 12)
    lay.addLayout(section("Record for Debugging", win.record_btn))
    lay.addWidget(win.record_label)
    lay.addSpacing(12)
    lay.addWidget(title)
    lay.addLayout(opacity_row)
    lay.addLayout(find_row)
    lay.addWidget(find_help)
    lay.addSpacing(12)
    lay.addLayout(section("Tracker", win.panel_track_btn))
    lay.addWidget(win.tracker_label)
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
    lay.addWidget(win.panel_status)
    lay.addSpacing(12)
    lay.addWidget(win.build_btn)
    lay.addWidget(win.mapdata_label)
    lay.addSpacing(12)
    lay.addLayout(save_row)
    lay.addStretch()
    win.update_opacity_label()
    scroll = QScrollArea(win)  # scrolls when the window is shorter than the panel
    scroll.setWidget(panel)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setFixedWidth(panel.width() + 10)
    scroll.setStyleSheet("QScrollArea{background:#1e1e24;}")
    return scroll
