
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pathlib import Path
import subprocess
import threading
import queue
import json
import os
import platform
import re
import secrets

# Import existing logic
from sync_series import SeriesScanner, SyncProcessor, NO_WINDOW, guess_series_name

# ---------------------------------------------------------------------
# WSL <-> Windows path translation
# The server runs inside WSL (for ffmpeg), but the UI is used from Windows,
# so the UI shows/accepts Windows paths and we translate at the API boundary.
# ---------------------------------------------------------------------
IS_WSL = "microsoft" in platform.uname().release.lower()
WSL_DISTRO = os.environ.get("WSL_DISTRO_NAME", "")
MNT_ROOT = Path("/mnt")

_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):(?:[\\/](.*))?$")
_WIN_UNC_RE = re.compile(r"^[\\/]{2}wsl(?:\$|\.localhost)[\\/][^\\/]+(?:[\\/](.*))?$", re.IGNORECASE)
_MNT_RE = re.compile(r"^/mnt/([a-z])(?:/(.*))?$")


def to_internal(p: str) -> str:
    """Windows-style path from the UI -> path usable inside WSL."""
    p = (p or "").strip().strip('"')
    if not IS_WSL or not p:
        return p
    m = _WIN_DRIVE_RE.match(p)
    if m:  # D:\foo\bar -> /mnt/d/foo/bar
        rest = (m.group(2) or "").replace("\\", "/").strip("/")
        return f"/mnt/{m.group(1).lower()}" + ("/" + rest if rest else "")
    m = _WIN_UNC_RE.match(p)
    if m:  # \\wsl.localhost\Ubuntu\home\me -> /home/me
        return "/" + (m.group(1) or "").replace("\\", "/").strip("/")
    return p


def to_display(p) -> str:
    """Path inside WSL -> Windows-style path for the UI."""
    s = str(p)
    if not IS_WSL:
        return s
    m = _MNT_RE.match(s)
    if m:  # /mnt/d/foo -> D:\foo
        return m.group(1).upper() + ":\\" + (m.group(2) or "").replace("/", "\\")
    if s.startswith("/") and WSL_DISTRO:  # /home/me -> \\wsl.localhost\Ubuntu\home\me
        return "\\\\wsl.localhost\\" + WSL_DISTRO + s.replace("/", "\\")
    return s


# UI shows Windows-style paths (D:\...) when running on Windows or inside WSL
WINDOWS_STYLE = IS_WSL or os.name == "nt"
DRIVES = "::drives"  # virtual "This PC" location listing all drives
_HIDDEN_NAMES = {"$recycle.bin", "system volume information", "lost+found"}

if WINDOWS_STYLE:
    PATH_EXAMPLES = {
        "video_dir": r"D:\Series\Video",
        "audio_dir": r"D:\Series\Audio",
        "out_dir": r"D:\Series\Output",
        "video_file": r"D:\Videos\episode.mkv",
        "audio_file": r"D:\Audio\episode.m4a",
        "save_dir": r"D:\Videos\Synced",
    }
else:
    PATH_EXAMPLES = {
        "video_dir": "/home/you/series/video",
        "audio_dir": "/home/you/series/audio",
        "out_dir": "/home/you/series/output",
        "video_file": "/home/you/videos/episode.mkv",
        "audio_file": "/home/you/audio/episode.m4a",
        "save_dir": "/home/you/videos/synced",
    }


def list_drives() -> list[str]:
    """Windows drive roots in display form, e.g. ['C:\\', 'D:\\']."""
    if IS_WSL:
        try:
            return sorted(
                p.name.upper() + ":\\"
                for p in MNT_ROOT.iterdir()
                if len(p.name) == 1 and p.name.isalpha() and p.is_dir()
            )
        except OSError:
            return []
    if os.name == "nt":
        if hasattr(os, "listdrives"):  # Python 3.12+
            return [d for d in os.listdrives() if os.path.isdir(d)]
        return [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{c}:\\")]
    return []


def _windows_home() -> Path | None:
    """The Windows user profile folder (C:\\Users\\<name>), as a usable path."""
    if os.name == "nt":
        return Path.home()
    if not IS_WSL:
        return None
    try:
        out = subprocess.run(
            ["cmd.exe", "/c", "echo %USERPROFILE%"], cwd="/mnt/c",
            capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW,
        ).stdout.strip()
        if out and "%" not in out:
            p = Path(to_internal(out))
            if p.is_dir():
                return p
    except Exception:
        pass
    # Fallback: the only real user folder under C:\Users
    skip = {"public", "default", "default user", "all users"}
    try:
        users = [p for p in (MNT_ROOT / "c" / "Users").iterdir()
                 if p.is_dir() and p.name.lower() not in skip]
    except OSError:
        users = []
    return users[0] if len(users) == 1 else None


_places_cache: list[dict] | None = None


def get_places() -> list[dict]:
    global _places_cache
    if _places_cache is None:
        places = []
        home = _windows_home() if WINDOWS_STYLE else Path.home()
        if home:
            places.append({"name": "Home", "icon": "home", "path": to_display(home)})
            for sub, icon in [("Desktop", "desktop"), ("Downloads", "download"),
                              ("Videos", "video"), ("Music", "audio"), ("Documents", "doc")]:
                if (home / sub).is_dir():
                    places.append({"name": sub, "icon": icon, "path": to_display(home / sub)})
        if IS_WSL:
            places.append({"name": "Linux home", "icon": "linux", "path": to_display(Path.home())})
        _places_cache = places
    return _places_cache


def _crumb_name(p: Path) -> str:
    s = str(p)
    m = _MNT_RE.match(s) if IS_WSL else None
    if m and not m.group(2):
        return m.group(1).upper() + ":"
    if p.name:
        return p.name
    if p.drive:  # native Windows drive root
        return p.drive
    return f"{WSL_DISTRO} (Linux)" if IS_WSL and WSL_DISTRO else "/"


def make_crumbs(p: Path) -> list[dict]:
    chain = list(reversed([p, *p.parents]))
    if IS_WSL and _MNT_RE.match(str(p)):
        chain = [a for a in chain if _MNT_RE.match(str(a))]  # drop "/" and "/mnt"
    crumbs = [{"name": "This PC", "path": DRIVES}] if WINDOWS_STYLE else []
    crumbs += [{"name": _crumb_name(a), "path": to_display(a)} for a in chain]
    return crumbs


def drives_listing() -> dict:
    return {
        "current": "",
        "parent": None,
        "crumbs": [{"name": "This PC", "path": DRIVES}],
        "entries": [{"name": d.rstrip("\\"), "path": d, "kind": "drive"} for d in list_drives()],
    }


app = FastAPI()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

# ---------------------------------------------------------------------
# Set by the launchers (launcher.py / app_window.py)
# ---------------------------------------------------------------------
# Server mode with --lan: other devices must bring this code (from the printed link) once;
# it is then kept in a cookie. Requests from this computer itself never need it.
ACCESS_TOKEN: str | None = None
# The window app sets this to follow a sync (taskbar progress, flash when done):
#   job_listener(event, done, total) with event "start", "progress" or "end"
job_listener = None
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@app.middleware("http")
async def require_access_code(request: Request, call_next):
    if ACCESS_TOKEN is None or (request.client and request.client.host in _LOOPBACK):
        return await call_next(request)
    given = request.query_params.get("token")
    if given is not None and secrets.compare_digest(given, ACCESS_TOKEN):
        # Remember it and drop it from the address bar
        resp = RedirectResponse(request.url.remove_query_params("token"), status_code=303)
        resp.set_cookie("ss_token", ACCESS_TOKEN, httponly=True, samesite="strict")
        return resp
    if secrets.compare_digest(request.cookies.get("ss_token", ""), ACCESS_TOKEN):
        return await call_next(request)
    return PlainTextResponse("Series Sync: open the link shown in the server window on the computer "
                             "that runs it (it contains the access code).", status_code=403)


def _tell_listener(event: str, done: int, total: int):
    if job_listener is not None:
        try:
            job_listener(event, done, total)
        except Exception:
            pass  # cosmetic: never let it break a sync


# Global cancellation event
cancel_event = threading.Event()
# Held while a sync job runs
sync_lock = threading.Lock()

# Models
class ScanRequest(BaseModel):
    video_dir: str
    audio_dir: str
    out_dir: str = ""
    series_name: str = ""

class SyncItem(BaseModel):
    tag: str
    video_file: str
    audio_file: str
    output_path: str = ""

class SyncRequest(BaseModel):
    video_dir: str
    audio_dir: str
    out_dir: str
    series_name: str
    overwrite: bool = False
    align_mode: str = "video"
    items: list[SyncItem]

class BrowseRequest(BaseModel):
    path: str = ""
    include_files: bool = False
    strict: bool = False  # True when the user typed the path: report "not found" instead of falling back

def _environment() -> dict:
    """ffmpeg version and system, for the status chip in the page header."""
    system = "WSL" if IS_WSL else {"nt": "Windows", "posix": platform.system() or "Linux"}.get(os.name, os.name)
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-version"], capture_output=True, text=True, timeout=10,
                             creationflags=NO_WINDOW).stdout
        m = re.search(r"ffmpeg version (?:n)?(\d+(?:\.\d+)?)", out)
        return {"ok": True, "label": f"ffmpeg {m.group(1) if m else ''} · {system}".replace("  ", " ")}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "label": f"ffmpeg not found · {system}"}

ENV = _environment()

# Routes
@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse(request, "index.html", {"ex": PATH_EXAMPLES, "env": ENV})

@app.post("/api/scan")
async def scan_files(req: ScanRequest):
    vid = Path(to_internal(req.video_dir))
    aud = Path(to_internal(req.audio_dir))

    if not vid.exists() or not aud.exists():
        return {"error": "Directories not found"}

    scanner = SeriesScanner(vid, aud)
    matches = scanner.scan()

    # The series name for the output files: the page fills it in when its field is empty
    guess = guess_series_name([v.name for _, v, _ in matches], vid) or \
        guess_series_name([a.name for _, _, a in matches], aud)
    name = req.series_name or guess

    # Check for existing output files
    out_path = Path(to_internal(req.out_dir)) if req.out_dir else None

    # Convert to JSON-friendly list
    result = []
    for tag, v_p, a_p in matches:
        exists = False
        if out_path:
            stem = f"{name} {tag}" if name else tag
            expected_file = out_path / f"{stem}.mp4"
            if expected_file.exists():
                exists = True

        result.append({
            "tag": tag,
            "video_file": v_p.name,
            "audio_file": a_p.name,
            "exists": exists
        })
    
    return {"matches": result, "series_guess": guess}

@app.get("/api/places")
def places():
    return {"places": get_places(), "drives": list_drives()}

@app.post("/api/browse")
def browse_dir(req: BrowseRequest):
    try:
        if req.path == DRIVES:
            return drives_listing()

        raw = to_internal(req.path)
        if os.name == "nt" and re.fullmatch(r"[A-Za-z]:", raw):
            raw += "\\"  # "D:" alone means "current dir on D:", we want the root
        current = Path(raw) if raw else Path.cwd()
        if not current.exists():
            if req.strict:
                return {"error": f"Can't find '{req.path}'. Check the spelling and try again."}
            # Stale value in an input box: open the nearest folder that still exists
            current = next((a for a in current.parents if a.exists()), Path.cwd())

        current = current.resolve()

        selected = None
        if current.is_file():
            selected = current.name
            current = current.parent

        # In WSL, /mnt is shown as the "This PC" list of Windows drives
        if IS_WSL and current == MNT_ROOT:
            return drives_listing()

        dirs, files = [], []
        try:
            for p in current.iterdir():
                if p.name.startswith((".", "$")) or p.name.lower() in _HIDDEN_NAMES:
                    continue
                try:
                    is_dir = p.is_dir()
                    if not is_dir and not (req.include_files and p.is_file()):
                        continue
                    st = p.stat()
                except OSError:
                    continue  # broken link / no access
                entry = {"name": p.name, "path": to_display(p), "mtime": st.st_mtime}
                if is_dir:
                    entry["kind"] = "dir"
                    dirs.append(entry)
                else:
                    entry["kind"] = "file"
                    entry["size"] = st.st_size
                    files.append(entry)
        except PermissionError:
            return {"error": f"Access to '{to_display(current)}' was denied."}

        dirs.sort(key=lambda e: e["name"].lower())
        files.sort(key=lambda e: e["name"].lower())

        m = _MNT_RE.match(str(current)) if IS_WSL else None
        if m and not m.group(2):
            parent = DRIVES  # WSL drive root (/mnt/d) -> This PC
        elif current.parent != current:
            parent = to_display(current.parent)
        else:
            parent = DRIVES if os.name == "nt" else None  # native Windows drive root

        return {
            "current": to_display(current),
            "parent": parent,
            "crumbs": make_crumbs(current),
            "entries": dirs + files,
            "selected": selected,
        }
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/sync")
async def start_sync_stream(req: SyncRequest):
    # Only one job at a time: two jobs would share the cancel button and could write the same files
    if not sync_lock.acquire(blocking=False):
        busy = "LOG: Another sync job is already running. Wait for it to finish or cancel it first.\n"
        return StreamingResponse(iter([busy]), media_type="text/plain")

    # Reset the cancel flag here (not in the worker) so a Cancel clicked right after Start isn't lost
    cancel_event.clear()
    msg_queue = queue.Queue()

    def logger(msg):
        msg_queue.put(f"LOG: {msg}")

    def status_update(tag, status, color, report=None):
        # Send a special JSON packet for UI updates (report: the sync map of a finished item)
        data = json.dumps({"tag": tag, "status": status, "color": color, "report": report})
        msg_queue.put(f"STATUS: {data}")

    def worker():
        try:
            vid_base = Path(to_internal(req.video_dir))
            aud_base = Path(to_internal(req.audio_dir))
            out_dir = Path(to_internal(req.out_dir)) if req.out_dir else None

            # If out_dir is provided, ensure it exists
            if out_dir:
                out_dir.mkdir(parents=True, exist_ok=True)
            
            processor = SyncProcessor(logger_func=logger, cancel_event=cancel_event)
            
            logger("Starting Processing...")
            total, done = len(req.items), 0
            _tell_listener("start", 0, total)
            if not req.overwrite:
                logger("Overwrite check ENABLED. Existing files will be skipped.")
            
            for item in req.items:
                tag = item.tag
                status_update(tag, "Processing...", "yellow")
                
                # In single mode these are full Windows paths; in batch mode just names
                vid_path = vid_base / to_internal(item.video_file)
                aud_path = aud_base / to_internal(item.audio_file)

                if item.output_path:
                    out_path = Path(to_internal(item.output_path))
                    # Ensure parent dir exists for this specific file
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                else:
                    # Batch mode logic
                    stem = f"{req.series_name} {tag}" if req.series_name else tag
                    out_path = out_dir / f"{stem}.mp4"
                
                try:
                    # Check for cancellation before processing each item
                    if cancel_event.is_set():
                        logger("Sync job aborted by user.")
                        break

                    res_str = processor.process_pair(tag, vid_path, aud_path, out_path, overwrite=req.overwrite, align_mode=req.align_mode)
                    
                    if res_str == "Cancelled":
                        logger(f"Item {tag} was cancelled.")
                        status_update(tag, "Cancelled", "gray")
                        break # Stop the entire batch
                    if res_str.startswith("Done"):
                        status_update(tag, res_str, "green", processor.last_report)
                    elif res_str.startswith("Skipped"):
                        status_update(tag, res_str, "gray")
                    else:
                        status_update(tag, res_str, "red")
                except Exception as e:
                    logger(f"Exception for {tag}: {e}")
                    status_update(tag, f"Error: {e}", "red")
                done += 1
                _tell_listener("progress", done, total)

            logger("Stopped." if cancel_event.is_set() else "All tasks completed.")
        except Exception as e:
            logger(f"Worker crashed: {e}")
        finally:
            sync_lock.release()
            msg_queue.put(None)  # Sentinel: ends the response stream
            _tell_listener("end", 0, 0)

    # Start thread
    t = threading.Thread(target=worker)
    t.start()
    
    # Stream generator
    def event_generator():
        while True:
            msg = msg_queue.get()
            if msg is None:
                break
            yield msg + "\n"
    
    return StreamingResponse(event_generator(), media_type="text/plain")

@app.post("/api/cancel")
async def cancel_sync():
    cancel_event.set()
    return {"message": "Sync job requested to cancel"}

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
