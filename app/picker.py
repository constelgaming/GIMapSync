"""Manual fallback for finding the minimap: drag a box on a screenshot."""

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class RegionPicker(QWidget):
    """Full-screen screenshot of one display; drag a box around the in-game
    minimap. Emits done(region dict) on a pick, done(None) on Esc."""
    done = Signal(object)

    def __init__(self, image, monitor, screen_geometry):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.image, self.monitor = image, monitor
        self.start = self.end = None
        self.setGeometry(screen_geometry)
        self.setCursor(Qt.CrossCursor)

    def to_image(self, r):
        """Widget rect -> screenshot pixel rect (handles display scaling)."""
        sx, sy = self.image.width() / self.width(), self.image.height() / self.height()
        return QRect(round(r.x() * sx), round(r.y() * sy),
                     round(r.width() * sx), round(r.height() * sy))

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawImage(self.rect(), self.image)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))
        if self.start and self.end:
            r = QRect(self.start, self.end).normalized()
            p.drawImage(r, self.image, self.to_image(r))  # selection not dimmed
            p.setPen(QPen(QColor("#4af"), 2))
            p.drawRect(r)
        p.setPen(Qt.white)
        p.drawText(20, 30, "Drag a square tightly around the round minimap. Esc to cancel.")

    def mousePressEvent(self, event):
        self.start = self.end = event.position().toPoint()
        self.update()

    def mouseMoveEvent(self, event):
        if self.start:
            self.end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if not self.start:
            return
        r = QRect(self.start, event.position().toPoint()).normalized()
        if r.width() <= 10 or r.height() <= 10:  # stray click: let them drag again
            self.start = self.end = None
            self.update()
            return
        ir = self.to_image(r)
        self.done.emit({"left": self.monitor["left"] + ir.x(),
                        "top": self.monitor["top"] + ir.y(),
                        "width": ir.width(), "height": ir.height()})

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.done.emit(None)
