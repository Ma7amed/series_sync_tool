"""Entry point for the packaged Windows exe (see build_exe.ps1).

Puts the bundled ffmpeg/ffprobe on PATH, starts the web server and opens the browser.
Closing the console window stops the server.
"""
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"
PREFERRED_PORT = 8000


def bundle_dir() -> Path:
    # PyInstaller unpacks data files to sys._MEIPASS; fall back to this file's folder when run from source
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def add_bundled_ffmpeg_to_path():
    ffmpeg_dir = bundle_dir() / "ffmpeg"
    if (ffmpeg_dir / "ffmpeg.exe").is_file():
        os.environ["PATH"] = str(ffmpeg_dir) + os.pathsep + os.environ.get("PATH", "")


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((HOST, port)) != 0


def pick_port() -> int:
    if port_is_free(PREFERRED_PORT):
        return PREFERRED_PORT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def open_browser_when_ready(url: str, port: int):
    def wait_and_open():
        for _ in range(100):  # up to ~20 s
            if not port_is_free(port):
                webbrowser.open(url)
                return
            time.sleep(0.2)
    threading.Thread(target=wait_and_open, daemon=True).start()


def main():
    add_bundled_ffmpeg_to_path()  # before importing server: it probes ffmpeg at import time

    import uvicorn
    from server import app

    port = pick_port()
    url = f"http://{HOST}:{port}"
    print(f"Video Sync is running at {url}")
    print("Your browser should open automatically. Close this window to stop the server.\n")
    open_browser_when_ready(url, port)
    uvicorn.run(app, host=HOST, port=port)


if __name__ == "__main__":
    main()
