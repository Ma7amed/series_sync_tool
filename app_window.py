"""Series Sync as a desktop app (SeriesSync.exe): the page in its own window, no console.

Runs the web server on this computer only and shows it in an Edge WebView2 window. Closing the
window quits the app (it asks first while a sync is running). Starting it again brings the open
window to the front. Logs go to <data>\\logs\\seriessync.log (see launcher.data_dir).

  --selftest   start the server, load the page once and exit (0 = OK); used by the release build
"""
import ctypes
import logging
import logging.handlers
import os
import sys
import threading
import time
import urllib.request
import webbrowser

import launcher

TITLE = "Series Sync"
log = logging.getLogger("seriessync")


def setup_logging(data):
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(logs / "seriessync.log", maxBytes=1_000_000,
                                                   backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # No console: anything printed (tracebacks, library output) goes to the log file too
    if sys.stdout is None or getattr(sys, "frozen", False):
        sys.stdout = _ToLog(logging.INFO)
    if sys.stderr is None or getattr(sys, "frozen", False):
        sys.stderr = _ToLog(logging.WARNING)
    return logs / "seriessync.log"


class _ToLog:
    """File-like object that writes into the log (survives log rotation, unlike the raw stream)."""
    def __init__(self, level):
        self.level, self.buf = level, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                logging.getLogger("output").log(self.level, line)
        return len(s)

    def flush(self):
        pass

    def isatty(self):
        return False


def message_box(text: str, title: str = TITLE, error: bool = False) -> None:
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
    else:
        print(text)


def start_server(port: int):
    """uvicorn in a background thread; returns the server object (call .should_exit to stop)."""
    import uvicorn
    import server
    config = uvicorn.Config(server.app, host=launcher.HOST, port=port, log_config=None, access_log=False)
    srv = uvicorn.Server(config)
    threading.Thread(target=srv.run, daemon=True, name="uvicorn").start()
    return srv


def selftest() -> int:
    port = launcher.pick_port(launcher.WINDOW_PORT)
    start_server(port)
    if not launcher.wait_until_up(port, 30):
        return 1
    import webview  # noqa: F401 - must be bundled
    with urllib.request.urlopen(f"http://{launcher.HOST}:{port}/", timeout=10) as r:
        ok = r.status == 200 and b"Series Sync" in r.read()
    return 0 if ok else 1


def run() -> None:
    import server
    import webview

    port = launcher.pick_port(launcher.WINDOW_PORT)
    url = f"http://{launcher.HOST}:{port}"
    srv = start_server(port)
    if not launcher.wait_until_up(port):
        raise RuntimeError("The built-in server did not start.")
    launcher.register_instance(url, "window")
    log.info("Server at %s", url)

    window = webview.create_window(TITLE, url, width=1400, height=880, min_size=(1000, 640),
                                   text_select=True, background_color="#0E1117")

    def focus():
        try:
            window.restore()
            window.show()
            window.on_top = True   # Windows won't let a background app take focus; this brings it up
            window.on_top = False
        except Exception:
            log.exception("focus")
    server.focus_handler = focus

    def on_closing():
        if not server.sync_lock.locked():
            return True
        return window.create_confirmation_dialog(
            "Quit Series Sync?", "A sync is still running. Quit anyway? The file being written is deleted.")
    window.events.closing += on_closing

    if os.name == "nt":  # own taskbar group and icon, also when run from source
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SeriesSync.App")

    data = launcher.data_dir()
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(data / "webview"))
    except Exception:
        # No WebView2 (rare: very old Windows 10). Use the browser and keep running until OK is clicked.
        log.exception("Could not open the app window")
        webbrowser.open(url)
        message_box("Series Sync couldn't open its own window (Microsoft Edge WebView2 is missing),\n"
                    f"so it opened in your browser instead:\n\n{url}\n\n"
                    "Click OK to stop Series Sync.\n\nTo get the app window, install WebView2 from\n"
                    "https://developer.microsoft.com/microsoft-edge/webview2/")

    # Window closed: stop a running sync cleanly (ffmpeg is killed, the partial file deleted)
    server.cancel_event.set()
    end = time.time() + 10
    while server.sync_lock.locked() and time.time() < end:
        time.sleep(0.2)
    srv.should_exit = True
    launcher.unregister_instance()


def main() -> None:
    data = launcher.data_dir()
    log_file = setup_logging(data)
    launcher.add_bundled_ffmpeg_to_path()  # before importing server: it probes ffmpeg at import time

    if "--selftest" in sys.argv:
        sys.exit(selftest())

    running = launcher.find_running()
    if running:
        log.info("Already running at %s: handing over", running["url"])
        launcher.hand_over_to_running(running)
        return

    try:
        run()
    except Exception as e:
        log.exception("Series Sync stopped with an error")
        message_box(f"Series Sync stopped with an error:\n\n{e}\n\nDetails are in:\n{log_file}", error=True)
        sys.exit(1)
    log.info("Closed")
    os._exit(0)  # don't wait for leftover worker threads


if __name__ == "__main__":
    main()
