"""A button that records one game key: click it, then press a key or click it with a
mouse button. Esc cancels; Delete / Backspace clears an optional slot."""

import ctypes

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QPushButton

from tracker.inputs import key_name

user32 = ctypes.windll.user32
# Qt reports Shift/Ctrl/Alt without the side: ask Windows which one is down.
SIDES = {0x10: (0xA0, 0xA1), 0x11: (0xA2, 0xA3), 0x12: (0xA4, 0xA5)}
MOUSE = {Qt.LeftButton: "LButton", Qt.RightButton: "RButton", Qt.MiddleButton: "MButton",
         Qt.BackButton: "XButton1", Qt.ForwardButton: "XButton2"}


class KeyCapture(QPushButton):
    changed = Signal(object)  # new key name, or None when cleared

    def __init__(self, name, optional, parent):
        super().__init__(parent)
        self.name = name
        self.optional = optional
        self.capturing = False
        self.setToolTip("Click, then press the key, or click here with the mouse button. "
                        "Esc cancels." + (" Delete clears." if optional else ""))
        self.clicked.connect(self.start)
        self.show_name()

    def show_name(self):
        self.setText(self.name or "(none)")

    def set_name(self, name):
        self.name = name
        self.show_name()

    def start(self):
        self.capturing = True
        self.setText("press key / mouse btn…")
        self.grabKeyboard()

    def finish(self, name=None, cancel=False):
        self.capturing = False
        self.releaseKeyboard()
        if not cancel and name != self.name:
            self.name = name
            self.changed.emit(name)
        self.show_name()

    def keyPressEvent(self, event):
        if not self.capturing:
            return super().keyPressEvent(event)
        if event.isAutoRepeat():
            return
        if event.key() == Qt.Key_Escape:
            return self.finish(cancel=True)
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.optional:
            return self.finish(None)
        code = event.nativeVirtualKey()
        for side in SIDES.get(code, ()):
            if user32.GetAsyncKeyState(side) & 0x8000:
                code = side
                break
        name = key_name(code)
        if name:
            self.finish(name)
        else:
            self.setText("not supported, try another")

    def mousePressEvent(self, event):
        if not self.capturing:
            return super().mousePressEvent(event)
        if event.button() in MOUSE:
            self.finish(MOUSE[event.button()])

    def focusOutEvent(self, event):
        if self.capturing:
            self.finish(cancel=True)
        super().focusOutEvent(event)
