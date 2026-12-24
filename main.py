"""Entry point for Skyglass — runs cleanly in the background with single-instance pop-up IPC."""
from __future__ import annotations

import logging
import sys

from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from skyglass.capture import enable_dpi_awareness
from skyglass.config import APP_DIR, SkyglassConfig
from skyglass.hud import SkyglassHUD

_IPC_NAME = "SkyglassDesktopCompanion_IPC"


def _setup_logging() -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=str(APP_DIR / "skyglass.log"),
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
            encoding="utf-8",
        )
    except Exception:
        pass


def _notify_existing_instance(command: str = "SHOW") -> bool:
    sock = QLocalSocket()
    sock.connectToServer(_IPC_NAME)
    if sock.waitForConnected(250):
        sock.write(command.encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def main() -> int:
    _setup_logging()
    args = {a.lower() for a in sys.argv[1:]}
    want_background = "--background" in args
    want_voice = "--voice" in args
    want_live = "--live" in args

    enable_dpi_awareness()
    app = QApplication(sys.argv)
    app.setApplicationName("Skyglass")
    app.setQuitOnLastWindowClosed(False)

    # Single-instance guard: relaunching Skyglass simply pops up the running background app
    ipc_cmd = "LIVE" if want_live else ("VOICE" if want_voice else "SHOW")
    if _notify_existing_instance(ipc_cmd):
        return 0

    server = QLocalServer()
    QLocalServer.removeServer(_IPC_NAME)
    server.listen(_IPC_NAME)

    cfg = SkyglassConfig.load()
    hud = SkyglassHUD(cfg)

    def _handle_ipc() -> None:
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.waitForReadyRead(200)
        cmd = bytes(conn.readAll()).decode("utf-8", errors="ignore").strip().upper()
        conn.disconnectFromServer()
        if cmd == "LIVE":
            hud.start_live_popup()
        elif cmd == "VOICE":
            hud.toggle_voice_command()
        else:
            hud.popup_hud()

    server.newConnection.connect(_handle_ipc)

    if want_live:
        hud.start_live_popup()
    elif want_voice:
        hud.toggle_voice_command()
    elif want_background or cfg.start_in_background:
        hud.notify_background()
    else:
        hud.popup_hud()

    try:
        return app.exec()
    finally:
        server.close()
        QLocalServer.removeServer(_IPC_NAME)


if __name__ == "__main__":
    raise SystemExit(main())
