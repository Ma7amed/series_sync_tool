"""Series Sync in server mode (SeriesSync-Server.exe, start_server.bat, `python launcher.py`).

Starts the web server in this console and opens the page in the browser. Close the console
(or press Ctrl+C) to stop it.
  --port N       listen on this port (default 8000, or a free one if it's taken)
  --lan          let other devices on your network use it (they need the printed link)
  --no-browser   don't open the browser

Also holds what the window app (app_window.py) shares with it: where the app keeps its data,
the bundled ffmpeg, picking a port and finding an already running copy.
"""
import argparse
import ctypes
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path

HOST = "127.0.0.1"
SERVER_PORT = 8000   # server mode
WINDOW_PORT = 8765   # window app; kept stable because the page saves its settings per address
INSTANCE_FILE = Path(tempfile.gettempdir()) / "SeriesSync-instance.json"


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def bundle_dir() -> Path:
    # PyInstaller unpacks data files to sys._MEIPASS; fall back to this file's folder when run from source
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def app_dir() -> Path:
    """Folder of the exe (or of this file, when run from source)."""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def data_dir() -> Path:
    """Where settings and logs go. The portable zip carries a portable.txt marker: then everything
    stays in a data folder next to the exe (nothing left on the PC). Otherwise, or if that folder
    can't be written, the usual per-user place."""
    if (app_dir() / "portable.txt").is_file():
        d = app_dir() / "data"
        try:
            d.mkdir(exist_ok=True)
            probe = d / ".write-test"
            probe.write_text("ok")
            probe.unlink()
            return d
        except OSError:
            pass
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    d = Path(base) / "Series Sync"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_bundled_ffmpeg_to_path():
    ffmpeg_dir = bundle_dir() / "ffmpeg"
    if (ffmpeg_dir / "ffmpeg.exe").is_file():
        os.environ["PATH"] = str(ffmpeg_dir) + os.pathsep + os.environ.get("PATH", "")


# ---------------------------------------------------------------------------
# Ports and the running copy
# ---------------------------------------------------------------------------

def port_is_free(port: int, host: str = HOST) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((HOST if host == "0.0.0.0" else host, port)) != 0


def pick_port(preferred: int) -> int:
    if port_is_free(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


_instance_lock = None  # held for the whole life of the process


def claim_single_instance() -> bool:
    """True if no other Series Sync (window or server mode) is running; from now on this one counts
    as running. Uses an OS lock rather than asking the running copy's server, which can be too busy
    to answer in time during a sync (that used to start a second copy next to the first)."""
    global _instance_lock
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        handle = k32.CreateMutexW(None, False, "Local\\SeriesSync-instance")
        if not handle:
            return True  # can't tell: don't block the start
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            return False
        _instance_lock = handle
    else:
        import fcntl
        f = open(INSTANCE_FILE.with_suffix(".lock"), "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        _instance_lock = f
    try:
        INSTANCE_FILE.unlink()  # left over from a copy that crashed
    except OSError:
        pass
    return True


def register_instance(url: str, mode: str):
    """Tell later launches where the running copy is (call once its server is up)."""
    try:
        INSTANCE_FILE.write_text(json.dumps({"url": url, "mode": mode, "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        pass


def unregister_instance():
    try:
        if json.loads(INSTANCE_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
            INSTANCE_FILE.unlink()
    except Exception:
        pass


def running_instance(wait: float = 20.0):
    """{"url", "mode", "pid"} of the copy that holds the lock. It may still be starting up, so wait
    for it to register."""
    end = time.time() + wait
    while True:
        try:
            return json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if time.time() > end:
                return None
            time.sleep(0.2)


def activate_window(pid: int) -> bool:
    """Bring the visible window(s) of process `pid` to the front. Done from this (new, foreground)
    process with plain Win32 calls, so the running app doesn't have to do anything."""
    if os.name != "nt":
        return False
    u32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and u32.IsWindowVisible(hwnd) and u32.GetWindowTextLengthW(hwnd):
            found.append(hwnd)
        return True
    u32.EnumWindows(each, 0)
    for hwnd in reversed(found):  # topmost last: e.g. the "Quit?" dialog over the main window
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
    return bool(found)


def hand_over_to_running(info) -> bool:
    """Show the copy that is already running: its window, or its page in the browser."""
    if not info:
        return False
    if info.get("mode") == "window" and activate_window(int(info.get("pid", 0))):
        return True
    webbrowser.open(info["url"])
    return True


def wait_until_up(port: int, seconds: float = 20.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if not port_is_free(port):
            return True
        time.sleep(0.1)
    return False


def lan_addresses() -> list[str]:
    """This computer's address(es) on the local network."""
    found = []
    try:  # the address used to reach the outside world (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found


# ---------------------------------------------------------------------------
# Server mode
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(prog="SeriesSync-Server", description="Series Sync in server mode.")
    parser.add_argument("--port", type=int, default=0, help=f"port to listen on (default {SERVER_PORT}, or a free one)")
    parser.add_argument("--lan", action="store_true",
                        help="let other devices on your network use it (they need the printed link)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    args = parser.parse_args()
    try:  # show the address at once, also when the output goes to a file or pipe
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    if not claim_single_instance():
        running = running_instance()
        where = f" at {running['url']}" if running else ""
        print(f"Series Sync is already running{where}" + (" in its own window." if running and running.get("mode") == "window" else "."))
        if args.lan:
            print("Close it first to start it with --lan.")
        elif not args.no_browser:
            hand_over_to_running(running)
        return

    add_bundled_ffmpeg_to_path()  # before importing server: it probes ffmpeg at import time
    import uvicorn
    import server

    host = "0.0.0.0" if args.lan else HOST
    port = args.port or pick_port(SERVER_PORT)
    if args.port and not port_is_free(port):
        sys.exit(f"Port {port} is already in use. Pick another one with --port, or leave it out.")
    url = f"http://{HOST}:{port}"

    print(f"Series Sync is running at {url}")
    if args.lan:
        server.ACCESS_TOKEN = secrets.token_urlsafe(12)
        ips = lan_addresses() or ["<this computer's IP address>"]
        print("\nOther devices on your network can open this link (it includes the access code):")
        print(f"    http://{ips[0]}:{port}/?token={server.ACCESS_TOKEN}")
        if len(ips) > 1:  # VPN / virtual adapters: the first one is the main network
            print(f"  (on another network adapter, use one of {', '.join(ips[1:])} instead of {ips[0]})")
        print("\nWARNING: whoever has that link can browse this computer's drives and write files.")
        print("Only use --lan on a network you trust. Windows may ask to allow it through the firewall.")
    print("\nClose this window or press Ctrl+C to stop the server.\n")

    register_instance(url, "server")
    if not args.no_browser:
        threading.Thread(target=lambda: wait_until_up(port) and webbrowser.open(url), daemon=True).start()
    try:
        uvicorn.run(server.app, host=host, port=port)
    finally:
        unregister_instance()


def main_keeping_errors_on_screen():
    """start_server.bat hands its console to this process and exits (so Ctrl+C doesn't end with
    cmd's "Terminate batch job (Y/N)?"). The console window closes when this process ends, so on
    an error wait for Enter first, or the message would vanish with the window."""
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit as e:
        if e.code in (0, None):
            raise
        print(e.code if isinstance(e.code, str) else f"Stopped with exit code {e.code}.", file=sys.stderr)
        _wait_for_enter()
        sys.exit(1)
    except BaseException:
        import traceback
        traceback.print_exc()
        _wait_for_enter()
        sys.exit(1)


def _wait_for_enter():
    try:
        input("\nPress Enter to close this window.")
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    if os.environ.get("SERIES_SYNC_PAUSE_ON_ERROR") == "1":
        main_keeping_errors_on_screen()
    else:
        main()
