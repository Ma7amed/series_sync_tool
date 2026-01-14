
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pathlib import Path
import threading
import queue
import json
import time

# Import existing logic
from sync_series import SeriesScanner, SyncProcessor

app = FastAPI()
templates = Jinja2Templates(directory="templates")

# Global cancellation event
cancel_event = threading.Event()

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

# Routes
@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.post("/api/scan")
async def scan_files(req: ScanRequest):
    vid = Path(req.video_dir)
    aud = Path(req.audio_dir)
    
    if not vid.exists() or not aud.exists():
        return {"error": "Directories not found"}
        
    scanner = SeriesScanner(vid, aud)
    matches = scanner.scan()
    
    # Check for existing output files
    out_path = Path(req.out_dir) if req.out_dir else None
    
    # Convert to JSON-friendly list
    result = []
    for tag, v_p, a_p in matches:
        exists = False
        if out_path:
            stem = f"{req.series_name} {tag}" if req.series_name else tag
            expected_file = out_path / f"{stem}.mp4"
            if expected_file.exists():
                exists = True

        result.append({
            "tag": tag,
            "video_file": v_p.name,
            "audio_file": a_p.name,
            "exists": exists
        })
    
    return {"matches": result}

@app.post("/api/browse")
async def browse_dir(req: BrowseRequest):
    try:
        current = Path(req.path) if req.path else Path.cwd()
        if not current.exists():
            current = Path.cwd()
        
        # Resolve to absolute
        current = current.resolve()
        
        is_file = current.is_file()
        if is_file:
            current = current.parent

        folders = []
        files = []
        try:
            for p in current.iterdir():
                if p.name.startswith("."):
                    continue
                if p.is_dir():
                    folders.append(p.name)
                elif req.include_files and p.is_file():
                    files.append(p.name)
                    
        except PermissionError:
            pass 

        folders.sort()
        files.sort()
        
        return {
            "current": str(current),
            "parent": str(current.parent),
            "folders": folders,
            "files": files
        }
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/sync")
async def start_sync_stream(req: SyncRequest):
    msg_queue = queue.Queue()
    
    def logger(msg):
        msg_queue.put(f"LOG: {msg}")

    def status_update(tag, status, color):
        # Send a special JSON packet for UI updates
        data = json.dumps({"tag": tag, "status": status, "color": color})
        msg_queue.put(f"STATUS: {data}")

    def worker():
        try:
            vid_base = Path(req.video_dir)
            aud_base = Path(req.audio_dir)
            
            # If out_dir is provided, ensure it exists
            if req.out_dir:
                Path(req.out_dir).mkdir(parents=True, exist_ok=True)
            
            # Clear any previous cancellation
            cancel_event.clear()
            
            processor = SyncProcessor(logger_func=logger, cancel_event=cancel_event)
            
            logger("Starting Processing...")
            if not req.overwrite:
                logger("Overwrite check ENABLED. Existing files will be skipped.")
            
            for item in req.items:
                tag = item.tag
                status_update(tag, "Processing...", "yellow")
                
                vid_path = vid_base / item.video_file
                aud_path = aud_base / item.audio_file
                
                if item.output_path:
                    out_path = Path(item.output_path)
                    # Ensure parent dir exists for this specific file
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                else:
                    # Batch mode logic
                    stem = f"{req.series_name} {tag}" if req.series_name else tag
                    out_path = Path(req.out_dir) / f"{stem}.mp4"
                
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
                        status_update(tag, res_str, "green")
                    elif res_str.startswith("Skipped"):
                        status_update(tag, res_str, "gray")
                    else:
                        status_update(tag, res_str, "red")
                except Exception as e:
                    logger(f"Exception for {tag}: {e}")
                    status_update(tag, f"Error: {e}", "red")

            logger("All tasks completed.")
            msg_queue.put(None) # Sentinel
        except Exception as e:
            logger(f"Worker crashed: {e}")
            msg_queue.put(None)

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
