"""Series Sync as a desktop app (SeriesSync.exe): the page in its own window, no console.

Runs the web server on this computer only and shows it in an Edge WebView2 window. Closing the
window quits the app (it asks first while a sync is running). Starting it again brings the open
window to the front (see launcher.claim_single_instance). Logs go to
<data>\\logs\\seriessync.log (see launcher.data_dir).

  --selftest   start the server, load the page once and exit (0 = OK); used by the release build
"""
import ctypes
import functools
import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import urllib.request
import webbrowser

import launcher
import win_native

TITLE = "Series Sync"
log = logging.getLogger("seriessync")

MEDIA_TYPES = ("Video and audio files (*.mkv;*.mp4;*.m4v;*.mov;*.avi;*.ts;*.m2ts;*.webm;*.wmv;"
               "*.m4a;*.mka;*.aac;*.ac3;*.eac3;*.dts;*.mp3;*.flac;*.wav;*.opus;*.ogg)", "All files (*.*)")
# Path fields of the page that accept a dropped file or folder, and which of the two they want
DROP_FIELDS = {"videoDir": "folder", "audioDir": "folder", "outDir": "folder",
               "singleVideoFile": "file", "singleAudioFile": "file", "singleOutDir": "folder"}


class Api:
    """Called from the page (window.pywebview.api). Only public methods are exposed."""

    def __init__(self):
        self._window = None

    def pick_path(self, kind: str, start: str = ""):
        """The Windows folder/file dialog. Returns {"path", "dir"} or None if cancelled."""
        import webview
        start = (start or "").strip().strip('"')
        folder = start if os.path.isdir(start) else os.path.dirname(start)
        folder = folder if folder and os.path.isdir(folder) else ""
        if kind == "folder":
            picked = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=folder)
        else:
            picked = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=folder, file_types=MEDIA_TYPES)
        if not picked:
            return None
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        return {"path": path, "dir": path if kind == "folder" else os.path.dirname(path)}


def hook_drops(window):
    """Dropping a file or folder from Explorer onto a path field fills it in (full paths come from
    pywebview's drop handling; the page itself only ever sees file names)."""
    from webview.dom import DOMEventHandler
    for field, kind in DROP_FIELDS.items():
        try:
            el = window.dom.get_element("#" + field)
            if el is not None:
                (el.parent or el).events.drop += DOMEventHandler(functools.partial(on_drop, window, field, kind), True, True)
        except Exception:
            log.exception("drop handler for %s", field)


def on_drop(window, field, kind, event):
    files = ((event or {}).get("dataTransfer") or {}).get("files") or []
    path = next((f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")), None)
    if not path:
        return
    if kind == "folder" and os.path.isfile(path):
        path = os.path.dirname(path)   # a file dropped on a folder field: use its folder
    elif kind == "file" and os.path.isdir(path):
        return
    folder = path if kind == "folder" else os.path.dirname(path)
    window.evaluate_js(f"ssSetPath({json.dumps(field)}, {json.dumps(path)}, {json.dumps(folder)})")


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

    api = Api()
    # Same colour as the page, so a resize never flashes the wrong colour at the edges
    bg = "#F3F4F7" if win_native.windows_uses_light_theme() else "#0E1117"
    window = webview.create_window(TITLE, url, width=1400, height=880, min_size=(1000, 640),
                                   text_select=True, background_color=bg, js_api=api)
    api._window = window
    window.events.loaded += lambda: hook_drops(window)

    # Taskbar button: progress while syncing, flashes when a sync ends while you're elsewhere
    taskbar = win_native.TaskbarProgress()

    def on_job(event, done, total):
        hwnd = win_native.main_window(os.getpid(), TITLE)
        log.info("Sync %s %s/%s (window %s)", event, done, total, hwnd)
        if event == "end":
            taskbar.set(hwnd, taskbar.NONE)
            if not win_native.is_foreground(hwnd):
                win_native.flash_until_focused(hwnd)
        elif done == 0:
            taskbar.set(hwnd, taskbar.INDETERMINATE)
        else:
            taskbar.set(hwnd, taskbar.NORMAL, done, total)
    server.job_listener = on_job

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

    if not launcher.claim_single_instance():
        running = launcher.running_instance()
        log.info("Already running (%s): handing over", running)
        if not launcher.hand_over_to_running(running):
            message_box("Series Sync is already running.")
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
