"""Game input for dead reckoning: movement keys (GetAsyncKeyState) and raw mouse
movement, counted only while the game window is in front. No hooks."""

import ctypes
import logging
import math
import threading
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

log = logging.getLogger("gimapsync.inputs")
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

VK_NAMES = {
    "LShift": 0xA0, "RShift": 0xA1, "LCtrl": 0xA2, "RCtrl": 0xA3, "LAlt": 0xA4, "RAlt": 0xA5,
    "Space": 0x20, "Tab": 0x09, "LButton": 0x01, "RButton": 0x02, "MButton": 0x04,
    "XButton1": 0x05, "XButton2": 0x06,
    "CapsLock": 0x14, "Enter": 0x0D, "Backspace": 0x08, "Insert": 0x2D, "Delete": 0x2E,
    "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22,
    "Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA,
    "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    **{f"F{i}": 0x6F + i for i in range(1, 25)},
    **{f"Num{i}": 0x60 + i for i in range(10)},
}
VK_TO_NAME = {code: name for name, code in VK_NAMES.items()}


def vk(name):
    if name in VK_NAMES:
        return VK_NAMES[name]
    if len(name) == 1 and name.upper().isalnum():
        return ord(name.upper())
    raise ValueError(f"unknown key name {name!r}")


def key_name(code):
    """Name for a Windows virtual-key code (as used in config.json), or None."""
    if 0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A:
        return chr(code)
    return VK_TO_NAME.get(code)


_exe_cache = {}  # hwnd -> exe name (hwnds of live windows don't change process)


def window_exe(hwnd):
    """File name of the process owning a window, e.g. 'GenshinImpact.exe'."""
    if hwnd in _exe_cache:
        return _exe_cache[hwnd]
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            name = buf.value.rsplit("\\", 1)[-1]
        kernel32.CloseHandle(handle)
    if len(_exe_cache) > 256:
        _exe_cache.clear()
    _exe_cache[hwnd] = name
    return name


def foreground_exe():
    return window_exe(user32.GetForegroundWindow())


def game_window_rect(processes):
    """Screen rect (left, top, width, height) of the game's client area, or None."""
    wanted = {p.lower() for p in processes}
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and window_exe(hwnd).lower() in wanted:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            pt = wintypes.POINT(0, 0)
            user32.ClientToScreen(hwnd, ctypes.byref(pt))
            if rc.right > 200 and rc.bottom > 200:
                found.append((pt.x, pt.y, rc.right, rc.bottom))
        return True

    user32.EnumWindows(each, 0)
    return max(found, key=lambda r: r[2] * r[3]) if found else None


class RawMouse(QAbstractNativeEventFilter):
    """Relative mouse movement from Windows raw input (works while the game has
    focus and the cursor is locked). Install on the QApplication, then register()
    with a window handle that lives for the whole run."""

    WM_INPUT = 0x00FF

    class RAWINPUTHEADER(ctypes.Structure):
        _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                    ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]

    class RAWMOUSE(ctypes.Structure):
        _fields_ = [("usFlags", wintypes.USHORT), ("ulButtons", wintypes.ULONG),
                    ("ulRawButtons", wintypes.ULONG), ("lLastX", wintypes.LONG),
                    ("lLastY", wintypes.LONG), ("ulExtraInformation", wintypes.ULONG)]

    class RAWINPUT(ctypes.Structure):
        pass

    RAWINPUT._fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]

    class RAWINPUTDEVICE(ctypes.Structure):
        _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                    ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.dx = 0
        self.buf = self.RAWINPUT()

    def register(self, hwnd):
        self.hwnd = hwnd
        dev = self.RAWINPUTDEVICE(0x01, 0x02, 0x00000100, hwnd)  # mouse, RIDEV_INPUTSINK
        if not user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev)):
            log.warning("RegisterRawInputDevices failed (%s)", ctypes.GetLastError())
            return False
        self.registered = True
        return True

    def register_again(self):
        if not getattr(self, "registered", False):
            self.register(self.hwnd)

    def unregister(self):
        """Stop receiving mouse input (no work per mouse move while tracking is off)."""
        dev = self.RAWINPUTDEVICE(0x01, 0x02, 0x00000001, None)  # RIDEV_REMOVE
        user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev))
        self.registered = False
        self.take_dx()

    def take_dx(self):
        with self.lock:
            dx, self.dx = self.dx, 0
        return dx

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_INPUT:
                size = wintypes.UINT(ctypes.sizeof(self.buf))
                got = user32.GetRawInputData(
                    ctypes.c_void_p(msg.lParam), 0x10000003, ctypes.byref(self.buf),
                    ctypes.byref(size), ctypes.sizeof(self.RAWINPUTHEADER))
                if got != 0xFFFFFFFF and self.buf.header.dwType == 0 \
                        and not self.buf.mouse.usFlags & 1:  # mouse, relative move
                    with self.lock:
                        self.dx += self.buf.mouse.lLastX
        return False, 0


class GameInput:
    """Polls the movement keys; everything reads as idle unless the game is in front."""

    def __init__(self, keys, processes, raw_mouse):
        self.set_keys(keys)
        self.processes = {p.lower() for p in processes}
        self.raw_mouse = raw_mouse
        self.walk = False  # walk/run toggle state (game starts in run)
        self.walk_was_down = False

    def set_keys(self, keys):
        self.vk = {k: [vk(n) for n in (v if isinstance(v, list) else [v])] for k, v in keys.items()}

    def down(self, action):
        return any(user32.GetAsyncKeyState(code) & 0x8000 for code in self.vk[action])

    def poll(self):
        dx = self.raw_mouse.take_dx() if self.raw_mouse else 0
        if foreground_exe().lower() not in self.processes:
            return {"focused": False, "offset": None, "mode": None, "mouse_dx": 0}
        walk_down = self.down("walk_toggle")
        if walk_down and not self.walk_was_down:
            self.walk = not self.walk
        self.walk_was_down = walk_down
        fwd = self.down("forward") - self.down("back")
        side = self.down("right") - self.down("left")
        offset = math.degrees(math.atan2(side, fwd)) % 360 if (fwd or side) else None
        mode = "sprint" if self.down("sprint") else ("walk" if self.walk else "run")
        keys = [a for a in ("forward", "back", "left", "right", "sprint") if self.down(a)]
        return {"focused": True, "offset": offset, "mode": mode, "mouse_dx": dx, "keys": keys}
