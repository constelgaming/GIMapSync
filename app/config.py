"""config.json: app settings, loaded on launch and saved on change."""

import json
import logging
import os

from . import paths

log = logging.getLogger("gimapsync")

DEFAULT_CONFIG = {
    "opacity": 85,                       # minimap opacity, 20-100 %
    "hotkey_mode": "Ctrl+Alt+M",         # toggle full map / minimap
    "hotkey_clickthrough": "Ctrl+Alt+T", # toggle click-through (minimap only)
    "hotkey_follow": "Ctrl+Alt+F",       # toggle map following the tracked position
    "hotkey_tracking": "Ctrl+Alt+K",     # turn the position tracker on/off
    "tracking": True,                    # position tracker on/off
    "follow": True,                      # keep the map centred on the tracked position
    "mini": False,                       # mode on last exit
    "geometry_full": None,               # [x, y, w, h]
    "geometry_mini": None,
    "track_region": None,                # screen area of the in-game minimap
    "track_game_rect": None,             # game window when the area was found
    "game_keys": {                       # key names: letters, LShift, LCtrl, RButton, ...
        "forward": "W", "back": "S", "left": "A", "right": "D",
        "sprint": ["LShift", "RButton"], "walk_toggle": "LCtrl",
    },
    "game_processes": ["GenshinImpact.exe", "YuanShen.exe"],  # inputs count only when in front
}


def load_config():
    config = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if paths.CONFIG_PATH.exists():
        try:
            saved = json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))
            for key, value in saved.items():
                if isinstance(config.get(key), dict) and isinstance(value, dict):
                    config[key].update(value)  # keep defaults for keys missing in the file
                else:
                    config[key] = value
        except (OSError, ValueError):
            log.exception("Could not read %s, using defaults", paths.CONFIG_PATH)
    return config


def save_config(config):
    # Write a temp file, then swap it in: a crash mid-write can't leave a broken
    # config.json (which would reset every setting to its default).
    tmp = paths.CONFIG_PATH.with_name(paths.CONFIG_PATH.name + ".tmp")
    try:
        tmp.write_text(json.dumps(config, indent=2), encoding="utf-8")
        os.replace(tmp, paths.CONFIG_PATH)
    except OSError:
        log.exception("Could not write %s", paths.CONFIG_PATH)
