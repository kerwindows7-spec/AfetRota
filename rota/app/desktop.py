"""Starts the application in its own window (pywebview / Microsoft Edge WebView2).
Falls back to the default web browser if a window cannot be created."""
import logging
import sys
import webbrowser

from .. import config
from .server import AppServer
from .service import AppService
from .tiles import TileProxy

log = logging.getLogger(__name__)


class WindowDialogs:
    """Native open/save dialogs of the pywebview window."""

    def __init__(self, webview, window):
        self.webview, self.window = webview, window

    def _kind(self, name):
        modern = getattr(self.webview, "FileDialog", None)       # pywebview 6+
        if modern is not None:
            return getattr(modern, name)
        return getattr(self.webview, f"{name}_DIALOG")

    @staticmethod
    def _first(chosen):
        if not chosen:
            return None
        return chosen if isinstance(chosen, str) else chosen[0]

    def open_file(self, file_types):
        return self._first(self.window.create_file_dialog(
            self._kind("OPEN"), file_types=file_types))

    def save_file(self, name, file_types):
        return self._first(self.window.create_file_dialog(
            self._kind("SAVE"), save_filename=name, file_types=file_types))


def create_server(root=None) -> AppServer:
    root = root or config.data_dir()
    service = AppService(root)
    tiles = TileProxy(root / "cache" / "map", service.settings["tile_url"],
                      config.user_agent(service.settings))
    return AppServer(service, tiles)


def run_window(server) -> bool:
    try:
        import webview
    except ImportError as exc:
        log.warning("pywebview is not installed: %s", exc)
        return False
    try:
        window = webview.create_window(
            config.APP_NAME, server.url, width=1440, height=900, min_size=(1100, 700),
            text_select=True)
        server.dialogs = WindowDialogs(webview, window)
        webview.start(gui="edgechromium" if sys.platform == "win32" else None)
        return True
    except Exception:
        log.exception("the application window could not be opened")
        server.dialogs = None
        return False


def run_browser(server, forced: bool) -> None:
    webbrowser.open(server.url)
    message = f"{config.APP_NAME} tarayıcıda çalışıyor.\n{server.url}"
    if sys.platform == "win32" and not forced and sys.stdin is None:    # windowed EXE
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, message + "\n\nProgramı kapatmak için Tamam'a basın.", config.APP_NAME, 0)
        return
    if sys.stdout is not None:
        print(message + "\nKapatmak için Ctrl+C.", flush=True)
    import time
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def main(browser=False) -> int:
    root = config.data_dir()
    config.setup_logging(root)
    server = create_server(root)
    server.start()
    try:
        if browser or not run_window(server):
            run_browser(server, forced=browser)
    finally:
        server.close()
    return 0
