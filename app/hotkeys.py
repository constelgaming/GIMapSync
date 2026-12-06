"""Global hotkeys (Win32 RegisterHotKey); work while the game is focused."""

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, Qt
from PySide6.QtGui import QKeySequence

log = logging.getLogger("gimapsync")

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
user32 = ctypes.windll.user32

HOTKEY_MODE, HOTKEY_CLICKTHROUGH, HOTKEY_FOLLOW, HOTKEY_TRACKING = 1, 2, 3, 4
HOTKEYS = (  # id, config key, label in settings panel
    (HOTKEY_MODE, "hotkey_mode", "Switch Map Mode"),
    (HOTKEY_CLICKTHROUGH, "hotkey_clickthrough", "Pass-through Clicks"),
    (HOTKEY_FOLLOW, "hotkey_follow", "Center/Drag"),
    (HOTKEY_TRACKING, "hotkey_tracking", "Tracking On/Off"),
)


def to_win32(text):
    """'Ctrl+Alt+M' -> (modifiers, virtual key), or None if unsupported."""
    seq = QKeySequence(text)
    if seq.count() != 1:
        return None
    combo = seq[0]
    key, qmods = combo.key(), combo.keyboardModifiers()
    mods = MOD_NOREPEAT
    if qmods & Qt.ControlModifier:
        mods |= MOD_CONTROL
    if qmods & Qt.AltModifier:
        mods |= MOD_ALT
    if qmods & Qt.ShiftModifier:
        mods |= MOD_SHIFT
    if qmods & Qt.MetaModifier:
        mods |= MOD_WIN
    k = key.value if hasattr(key, "value") else int(key)
    if Qt.Key_A.value <= k <= Qt.Key_Z.value or Qt.Key_0.value <= k <= Qt.Key_9.value:
        vk = k  # same codes as Windows VK for letters and digits
    elif Qt.Key_F1.value <= k <= Qt.Key_F24.value:
        vk = 0x70 + (k - Qt.Key_F1.value)
    else:
        return None
    return mods, vk


class HotkeyManager(QAbstractNativeEventFilter):
    """Registers thread-level hotkeys so they survive window re-creation."""

    def __init__(self):
        super().__init__()
        self.callbacks = {}  # id -> callable

    def register(self, hotkey_id, text, callback):
        """Returns an error string, or None on success."""
        user32.UnregisterHotKey(None, hotkey_id)
        self.callbacks.pop(hotkey_id, None)
        if not text:
            return None  # hotkey cleared on purpose
        parsed = to_win32(text)
        if parsed is None:
            return f"'{text}' is not supported (use modifiers + A-Z, 0-9 or F1-F24)"
        if not user32.RegisterHotKey(None, hotkey_id, *parsed):
            return f"'{text}' is already used by another program"
        self.callbacks[hotkey_id] = callback
        log.info("Registered hotkey %d: %s", hotkey_id, text)
        return None

    def unregister_all(self):
        for hotkey_id in list(self.callbacks):
            user32.UnregisterHotKey(None, hotkey_id)
        self.callbacks.clear()

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.callbacks:
                self.callbacks[msg.wParam]()
                return True, 0
        return False, 0
