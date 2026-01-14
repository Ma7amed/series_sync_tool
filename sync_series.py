#!/usr/bin/env python3
import sys
import re
import subprocess
import argparse
from pathlib import Path


def run_ffprobe(args):
    """Run ffprobe and return stdout as text."""
    cmd = ["ffprobe", "-v", "error"] + args
    out = subprocess.check_output(cmd, text=True)
    return out.strip()


def get_duration(path: Path) -> float:
    out = run_ffprobe([
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ])
    return float(out) if out else 0.0


def get_fps(path: Path) -> float:
    # avg_frame_rate comes as "24000/1001" or "25/1"
    out = run_ffprobe([
        "-select_streams", "v:0",
        "-show_entries", "stream=avg_frame_rate",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ])
    frac = out.strip()
    if not frac or "/" not in frac:
        return 0.0
    num, den = frac.split("/")
    num = float(num)
    den = float(den)
    return num / den if den != 0 else 0.0


# def get_initial_content_time(path: Path) -> float:
#     """
#     Use ffmpeg blackdetect to find when the first non-black content appears.
#     Returns a time in seconds. If no leading black is detected, returns 0.0.
#     """
#     cmd = [
#         "ffmpeg",
#         "-hide_banner",
#         "-i", str(path),
#         "-vf", "blackdetect=d=0.1:pix_th=0.10",
#         "-an",
#         "-f", "null",
#         "-"
#     ]
#     proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
#     out = proc.stdout

#     first_black_end = 0.0
#     # Look for the first black segment that starts very close to 0
#     m_iter = re.finditer(r"black_start:(\d+(\.\d+)?)\s+black_end:(\d+(\.\d+)?)", out)
#     for m in m_iter:
#         start = float(m.group(1))
#         end = float(m.group(3))
#         # We treat segments starting within 0.2s of 0 as "leading black"
#         if start < 0.2:
#             first_black_end = end
#             break

#     # If no such segment, assume content starts at t=0
#     return first_black_end

def get_initial_video_time(path: Path) -> float:
    """
    Use ffmpeg blackdetect to find when the first non-black content appears.
    Optimized: only scan first N seconds and downscale to speed it up.
    Returns a time in seconds. If no leading black is detected, returns 0.0.
    """
    MAX_ANALYZE_SECONDS = 120

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-ss", "0",
        "-t", str(MAX_ANALYZE_SECONDS),
        "-i", str(path),
        "-vf", "scale=320:-1,blackdetect=d=0.1:pix_th=0.10",
        "-an",
        "-f", "null",
        "-"
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = proc.stdout

    first_black_end = 0.0
    # Look for the first black segment that starts very close to 0
    m_iter = re.finditer(r"black_start:(\d+(\.\d+)?)\s+black_end:(\d+(\.\d+)?)", out)
    for m in m_iter:
        start = float(m.group(1))
        end = float(m.group(3))
        if start < 0.2:
            first_black_end = end
            break

    return first_black_end


def get_initial_audio_time(path: Path) -> float:
    """
    Use ffmpeg silencedetect to find when the first non-silent content appears.
    Returns a time in seconds. If no leading silence is detected, returns 0.0.
    """
    MAX_ANALYZE_SECONDS = 120

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-ss", "0",
        "-t", str(MAX_ANALYZE_SECONDS),
        "-i", str(path),
        "-af", "silencedetect=n=-50dB:d=0.1",
        "-vn",
        "-f", "null",
        "-"
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = proc.stdout

    first_silence_end = 0.0
    # [silencedetect @ 0x...] silence_start: 0 silence_end: 1.234
    m = re.search(r"silence_start: 0\s+silence_end: (\d+(\.\d+)?)", out)
    if not m:
        # Sometimes it doesn't start at EXACTLY 0
        m = re.search(r"silence_start: (\d+(\.\d+)?)\s+silence_end: (\d+(\.\d+)?)", out)
        if m and float(m.group(1)) < 0.2:
             first_silence_end = float(m.group(3))

    return first_silence_end


TAG_RE = re.compile(r'[sS](\d{1,2})\s*[^0-9a-zA-Z]*\s*[eE](\d{1,2})')


def extract_tag(path: Path) -> str | None:
    """Return canonical SxxEyy tag from filename, or None."""
    name = path.name
    m = TAG_RE.search(name)
    if not m:
        return None
    season = int(m.group(1))
    episode = int(m.group(2))
    return f"S{season:02d}E{episode:02d}"



# ---------------------------------------------------------------------
# EXPORTED CLASSES FOR GUI
# ---------------------------------------------------------------------

class SeriesScanner:
    """Scans directories and finds matching Arabic/German episodes."""
    
    def __init__(self, ar_dir: Path, de_dir: Path):
        self.ar_dir = ar_dir
        self.de_dir = de_dir

    def scan(self) -> list[tuple[str, Path, Path]]:
        """Returns list of (tag, ar_file, de_file)."""
        if not self.ar_dir.is_dir() or not self.de_dir.is_dir():
            return []

        # Pre-scan German files
        german_map: dict[str, Path] = {}
        for p in sorted(self.de_dir.iterdir()):
            if not p.is_file():
                continue
            if p.name.endswith(".fdmdownload"):
                continue
            tag = extract_tag(p)
            if tag:
                german_map.setdefault(tag, p)

        if not german_map:
            return []

        # Match with Arabic
        matches: list[tuple[str, Path, Path]] = []
        for ar_file in sorted(self.ar_dir.iterdir()):
            if not ar_file.is_file():
                continue
            tag = extract_tag(ar_file)
            if tag and tag in german_map:
                matches.append((tag, ar_file, german_map[tag]))
        
        return matches


class SyncProcessor:
    """Handles the synchronization logic."""

    def __init__(self, logger_func=None, cancel_event=None):
        """
        logger_func: callback(str) for logging messages.
        cancel_event: threading.Event to check for cancellation.
        """
        self.logger_func = logger_func
        self.cancel_event = cancel_event

    def log(self, msg: str = ""):
        if self.logger_func:
            self.logger_func(msg)
        else:
            print(msg)

    def process_pair(self, tag: str, video_path: Path, audio_path: Path, out_path: Path, overwrite: bool = True, align_mode: str = "video") -> str:
        self.log("=" * 60)
        self.log(f"Processing: {tag}")
        
        if out_path.exists() and not overwrite:
            self.log(f"Output file exists: {out_path.name}")
            self.log("Skipping (overwrite=False).")
            return "Skipped (Exists)"

        self.log(f"Video: {video_path.name}")
        self.log(f"Audio: {audio_path.name}")

        try:
            # Durations
            dur_vid = get_duration(video_path)
            dur_aud_full = get_duration(audio_path)
            dur_diff = abs(dur_vid - dur_aud_full)

            # FPS
            fps_vid = get_fps(video_path)
            fps_aud = get_fps(audio_path)
            fps_diff = abs(fps_vid - fps_aud)

            SAME_FPS_TOL = 0.01
            DUR_SAME_TOL = 0.01
            DUR_NORM_TOL = 0.15

            durations_equiv = False
            
            # Check logic
            if fps_vid > 0 and fps_aud > 0:
                if fps_diff < SAME_FPS_TOL:
                    # Same FPS
                    if dur_diff < DUR_SAME_TOL:
                        durations_equiv = True
                else:
                    # Diff FPS
                    dur_aud_norm = dur_aud_full * (fps_aud / fps_vid)
                    norm_diff = abs(dur_vid - dur_aud_norm)
                    if norm_diff < DUR_NORM_TOL:
                        durations_equiv = True
            else:
                # Fallback
                if dur_diff < DUR_SAME_TOL:
                    durations_equiv = True

            # Alignment
            start_vid = 0.0
            start_aud = 0.0
            lead_trim = 0.0

            if align_mode == "none":
                self.log("Alignment Mode: NONE -> Skipping leading trim.")
            elif durations_equiv:
                self.log("Durations match -> Skipping leading trim detection.")
            else:
                self.log(f"Alignment Mode: {align_mode.upper()}")
                if align_mode == "audio":
                    start_vid = get_initial_audio_time(video_path)
                    start_aud = get_initial_audio_time(audio_path)
                else: # default "video"
                    start_vid = get_initial_video_time(video_path)
                    start_aud = get_initial_video_time(audio_path)
                
                lead_offset = start_aud - start_vid
                if lead_offset > 0.15:
                    lead_trim = lead_offset
                    self.log(f"Trimming {lead_trim:.3f}s from start of Audio.")
                else:
                    self.log("No significant trim needed.")

            same_fps = fps_diff < SAME_FPS_TOL
            
            action_desc = ""

            # Construct Command
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
            
            # Inputs
            cmd.extend(["-i", str(video_path)])
            
            if lead_trim > 0:
                 cmd.extend(["-ss", f"{lead_trim:.3f}"])
            
            cmd.extend(["-i", str(audio_path)])
            
            # Maps
            
            # Filter complex for atempo if needed
            if not same_fps:
                if dur_vid <= 0: dur_vid = 0.1
                dur_aud_effective = max(dur_aud_full - lead_trim, 0.1)
                ratio = dur_aud_effective / dur_vid
                self.log(f"Correcting speed (atempo={ratio:.6f})")
                
                cmd.extend(["-filter_complex", f"[1:a]atempo={ratio:.6f}[aout]"])
                cmd.extend(["-map", "0:v", "-map", "0:s?", "-map", "[aout]"])

                cmd.extend(["-c:a", "aac"]) 
                action_desc = "Speed Adjusted"

            else:
                # Same FPS
                cmd.extend(["-map", "0:v", "-map", "0:s?", "-map", "1:a"])
                if lead_trim > 0:
                    cmd.extend(["-c:a", "aac"])
                    action_desc = f"Trimmed {lead_trim:.2f}s"
                else:
                    # Smart copy
                    self.log("Smart Copy (no re-encode)")
                    cmd.extend(["-c:a", "copy"])
                    action_desc = "Smart Copy"

            cmd.extend(["-c:v", "copy", "-c:s", "copy"])
            cmd.extend(["-shortest", str(out_path)])

            # Run
            self.log(f"Executing ffmpeg...")
            
            # Use Popen to allow cancellation
            import time
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                
                while proc.poll() is None:
                    # Check for cancellation
                    if self.cancel_event and self.cancel_event.is_set():
                        self.log("!!! Cancellation requested. Terminating FFmpeg...")
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        
                        # Clean up partial file
                        if out_path.exists():
                            try:
                                out_path.unlink()
                                self.log("Deleted partial/cancelled output file.")
                            except Exception as cleanup_err:
                                self.log(f"Warning: Could not delete partial file: {cleanup_err}")
                        
                        return "Cancelled"
                    
                    time.sleep(0.5)

                if proc.returncode != 0:
                    stderr_data = proc.stderr.read().decode() if proc.stderr else "Unknown error"
                    self.log(f"FFmpeg Error (code {proc.returncode}): {stderr_data}")
                    return f"Failed: FFmpeg Error"

            except Exception as e:
                self.log(f"Error executing FFmpeg: {e}")
                return f"Failed: {str(e)}"

            self.log("Success.")
            return f"Done ({action_desc})"

        except subprocess.CalledProcessError as e:
            self.log(f"FFmpeg Error: {e.stderr.decode() if e.stderr else str(e)}")
            return "Failed: FFmpeg Error"
        except Exception as e:
            self.log(f"Error: {e}")
            return f"Failed: {str(e)}"


# ---------------------------------------------------------------------
# MAIN (CLI)
# ---------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Merge Arabic video with German audio, fixing sync and frame rate issues."
    )
    parser.add_argument("arabic_dir", type=Path, help="Directory containing Arabic video files")
    parser.add_argument("german_dir", type=Path, help="Directory containing German audio/video files")
    parser.add_argument("output_dir", type=Path, help="Directory to save merged files")
    parser.add_argument("--name", "-n", dest="series_name", help="Series name prefix for output files")

    args = parser.parse_args()

    ar_dir = args.arabic_dir
    de_dir = args.german_dir
    out_dir = args.output_dir

    if not ar_dir.is_dir() or not de_dir.is_dir():
        print("Error: Input directories not found.")
        sys.exit(1)

    out_dir.mkdir(parents=True, exist_ok=True)
    
    # Use the new classes
    scanner = SeriesScanner(ar_dir, de_dir)
    matches = scanner.scan()

    if not matches:
        print("No matches found.")
        sys.exit(0)

    print(f"Found {len(matches)} matches.")
    print("-" * 40)
    for tag, ar, de in matches:
        print(f"{tag}: {ar.name} + {de.name}")
    print("-" * 40)

    ans = input("Proceed? [y/N]: ").strip().lower()
    if ans not in ("y", "yes"):
        sys.exit(0)

    processor = SyncProcessor()  # default prints to stdout
    
    for tag, ar_file, de_file in matches:
        stem = f"{args.series_name} {tag}" if args.series_name else tag
        out_file = out_dir / f"{stem}.mp4"
        processor.process_pair(tag, ar_file, de_file, out_file)



if __name__ == "__main__":
    main()
