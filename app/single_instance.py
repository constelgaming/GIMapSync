"""Only one GIMapSync at a time.

A named mutex says whether GIMapSync already runs (cheap and race-free). A second
launch then asks the running one, over a local socket, to show its window and
exits; the running one listens for that."""

import ctypes
import logging

from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("gimapsync")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.restype = ctypes.c_void_p

NAME = "GIMapSync-single-instance"
ERROR_ALREADY_EXISTS, ERROR_ACCESS_DENIED = 183, 5


def already_running():
    """True if another GIMapSync holds the mutex. Our own handle stays open until exit."""
    global _mutex
    _mutex = kernel32.CreateMutexW(None, False, "Local\\" + NAME)
    # access denied = the mutex exists but belongs to an admin instance
    return ctypes.get_last_error() in (ERROR_ALREADY_EXISTS, ERROR_ACCESS_DENIED)


_mutex = None


def ask_running_to_show():
    """Ask the running GIMapSync to come to the front. False if it can't be reached."""
    sock = QLocalSocket()
    sock.connectToServer(NAME)
    if not sock.waitForConnected(1000):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def listen(on_show):
    """Call on_show() whenever another launch asks this instance to show itself."""
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.WorldAccessOption)  # reachable from non-admin launches
    QLocalServer.removeServer(NAME)  # stale pipe after a crash
    if not server.listen(NAME):
        log.warning("single-instance server: %s", server.errorString())

    def accept():
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            conn.readyRead.connect(lambda c=conn: (c.readAll(), on_show()))
            conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(accept)
    return server
