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
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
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


def _http(method: str, url: str, timeout: float = 2.0):
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def find_running():
    """The Series Sync already running on this computer, if any: {"url", "window", ...} or None."""
    try:
        info = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        url = info["url"]
        live = _http("GET", url + "/api/instance")
        if live.get("app") == "series-sync":
            return {**info, **live}
    except Exception:
        pass
    return None


def register_instance(url: str, mode: str):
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


def hand_over_to_running(running) -> None:
    """Show the copy that is already running: its window, or its page in the browser."""
    if running.get("window"):
        try:
            if _http("POST", running["url"] + "/api/instance/focus").get("ok"):
                return
        except Exception:
            pass
    webbrowser.open(running["url"])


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

    if not args.lan:
        running = find_running()
        if running:
            print(f"Series Sync is already running at {running['url']}")
            if not args.no_browser:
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


if __name__ == "__main__":
    main()
