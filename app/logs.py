"""Logging to logs/<timestamp>.log, with crash capture and old-log cleanup."""

import ctypes
import faulthandler
import logging
import sys
from datetime import datetime

from PySide6.QtCore import qInstallMessageHandler

from . import paths

log = logging.getLogger("gimapsync")

KEEP_LOGS = 20  # newest log files always kept
CRASH_MARKERS = ("CRITICAL", "Fatal Python error", "Tracker crashed")  # older logs with these are kept too


def setup_logging():
    """Log uncaught exceptions, Qt warnings and hard crashes (faulthandler)."""
    paths.LOG_DIR.mkdir(exist_ok=True)
    path = paths.LOG_DIR / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.log"
    logging.basicConfig(
        filename=path, encoding="utf-8", level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    crash_file = open(path, "a", encoding="utf-8")  # kept open for the whole run
    faulthandler.enable(crash_file)

    def excepthook(exc_type, exc, tb):
        log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))
    sys.excepthook = excepthook

    def qt_messages(mode, context, message):
        if context.category == "js":
            return  # the website's own console output (mostly ad scripts)
        log.warning("Qt: %s", message)
    qInstallMessageHandler(qt_messages)

    log.info("GIMapSync starting (Python %s, admin=%s)", sys.version.split()[0],
             bool(ctypes.windll.shell32.IsUserAnAdmin()))
    cleanup_logs(path)


def cleanup_logs(current):
    """The tracker writes ~5 lines/s, so logs pile up. Keep the newest KEEP_LOGS
    and any older log that recorded a crash; delete the rest."""
    logs = sorted(paths.LOG_DIR.glob("*.log"), reverse=True)  # names are timestamps
    removed = 0
    for old in logs[KEEP_LOGS:]:
        if old == current:
            continue
        try:
            text = old.read_text(encoding="utf-8", errors="replace")
            if any(marker in text for marker in CRASH_MARKERS):
                continue
            old.unlink()
            removed += 1
        except OSError:
            pass
    if removed:
        log.info("Deleted %d old log file(s)", removed)
