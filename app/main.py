"""Start GIMapSync: logging, single instance, hotkeys, raw mouse, window."""

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from . import gpu, paths, single_instance, tracking
from .hotkeys import HotkeyManager
from .logs import setup_logging
from .window import MapWindow

log = logging.getLogger("gimapsync")


def main():
    setup_logging()
    try:
        gpu.choose_adapter()  # before Qt starts
        app = QApplication(sys.argv)
        if single_instance.already_running():
            log.info("GIMapSync is already running")
            if not single_instance.ask_running_to_show():
                QMessageBox.information(None, "GIMapSync", "GIMapSync is already running.")
            return 0
        paths.DATA_DIR.mkdir(exist_ok=True)
        if not tracking.TRACKER_ERROR and tracking.build.migrate_old_layout(paths.TRACK_DIR):
            log.info("Moved tracker map data into data/track/teyvat")

        hotkeys = HotkeyManager()
        app.installNativeEventFilter(hotkeys)
        raw_mouse = None
        if not tracking.TRACKER_ERROR:
            raw_mouse = tracking.RawMouse()
            app.installNativeEventFilter(raw_mouse)
            mouse_sink = QWidget()  # hidden window that receives raw mouse input all run
            if not raw_mouse.register(int(mouse_sink.winId())):
                raw_mouse = None
        window = MapWindow(hotkeys, raw_mouse)
        server = single_instance.listen(window.show_from_other_launch)  # noqa: F841 (keep alive)
        code = app.exec()
        log.info("Exited with code %s", code)
        return code
    except Exception:
        log.critical("Fatal error", exc_info=True)
        raise
