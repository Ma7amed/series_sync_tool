#!/usr/bin/env python3
import sys
import re
import json
import subprocess
import tempfile
import time
import argparse
from pathlib import Path


# Containers/extensions we treat as media when scanning folders
VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".ts", ".m2ts", ".mts",
              ".wmv", ".flv", ".mpg", ".mpeg", ".vob", ".3gp", ".ogv"}
AUDIO_EXTS = {".m4a", ".aac", ".mp3", ".ac3", ".eac3", ".dts", ".flac", ".wav", ".ogg",
              ".opus", ".wma", ".mka", ".mp2", ".thd"}

# Subtitle codecs that can be converted to MP4's mov_text (bitmap subs like PGS/VobSub can't)
TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
# Audio codecs that can be stream-copied into an MP4 without re-encoding
MP4_AUDIO_COPY = {"aac", "mp3", "ac3", "eac3", "alac", "opus", "flac"}

# How long a lead-in difference must be before we bother correcting it (seconds)
MIN_OFFSET = 0.15


def _run_text(cmd: list[str]) -> str:
    """Run a command and return stdout+stderr as text (never raises on bad bytes)."""
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace")
    return proc.stdout


def run_ffprobe(args):
    """Run ffprobe and return stdout as text."""
    cmd = ["ffprobe", "-v", "error"] + args
    out = subprocess.check_output(cmd, text=True, encoding="utf-8", errors="replace")
    return out.strip()


def _parse_rate(rate: str | None) -> float:
    """'24000/1001' -> 23.976..., '0/0' or junk -> 0.0"""
    if not rate or "/" not in rate:
        return 0.0
    num, den = rate.split("/", 1)
    try:
        num, den = float(num), float(den)
    except ValueError:
        return 0.0
    return num / den if den else 0.0


def probe(path: Path) -> dict:
    """
    One ffprobe call for everything we need:
      duration, fps of the main video stream (0.0 if there is no picture),
      audio streams (codec, channels) and subtitle streams (absolute index, codec).
    """
    out = run_ffprobe([
        "-show_entries",
        "format=duration:stream=index,codec_type,codec_name,channels,avg_frame_rate,r_frame_rate"
        ":stream_disposition=attached_pic",
        "-of", "json",
        str(path),
    ])
    data = json.loads(out or "{}")
    info = {"duration": 0.0, "fps": 0.0, "audio": [], "subs": []}
    try:
        info["duration"] = float(data.get("format", {}).get("duration") or 0.0)
    except ValueError:
        pass
    for s in data.get("streams", []):
        kind = s.get("codec_type")
        if kind == "video" and not info["fps"]:
            if (s.get("disposition") or {}).get("attached_pic"):
                continue  # cover art, not real video
            info["fps"] = _parse_rate(s.get("avg_frame_rate")) or _parse_rate(s.get("r_frame_rate"))
        elif kind == "audio":
            info["audio"].append({"codec": s.get("codec_name", ""), "channels": s.get("channels") or 2})
        elif kind == "subtitle":
            info["subs"].append({"index": s.get("index"), "codec": s.get("codec_name", "")})
    return info


def get_duration(path: Path) -> float:
    return probe(path)["duration"]


def get_fps(path: Path) -> float:
    return probe(path)["fps"]


def get_initial_video_time(path: Path) -> float:
    """
    Use ffmpeg blackdetect to find when the first non-black content appears.
    Optimized: only scan first N seconds and downscale to speed it up.
    Returns a time in seconds. If no leading black is detected, returns 0.0.
    """
    MAX_ANALYZE_SECONDS = 120
    out = _run_text([
        "ffmpeg", "-hide_banner",
        "-t", str(MAX_ANALYZE_SECONDS),
        "-i", str(path),
        "-vf", "scale=320:-1,blackdetect=d=0.1:pix_th=0.10",
        "-an", "-f", "null", "-",
    ])
    # blackdetect prints start and end on one line: "black_start:0 black_end:2.5 black_duration:2.5"
    for m in re.finditer(r"black_start:\s*(-?\d+(?:\.\d+)?)\s+black_end:\s*(-?\d+(?:\.\d+)?)", out):
        if float(m.group(1)) < 0.2:
            return max(float(m.group(2)), 0.0)
        break  # first black segment isn't at the start -> no leading black
    return 0.0


def get_initial_audio_time(path: Path) -> float:
    """
    Use ffmpeg silencedetect to find when the first non-silent content appears.
    Returns a time in seconds. If no leading silence is detected, returns 0.0.
    """
    MAX_ANALYZE_SECONDS = 120
    out = _run_text([
        "ffmpeg", "-hide_banner",
        "-t", str(MAX_ANALYZE_SECONDS),
        "-i", str(path),
        "-af", "silencedetect=n=-50dB:d=0.1",
        "-vn", "-f", "null", "-",
    ])
    # silencedetect logs start and end on SEPARATE lines:
    #   [silencedetect @ 0x..] silence_start: 0
    #   [silencedetect @ 0x..] silence_end: 1.5 | silence_duration: 1.5
    events = re.findall(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", out)
    if not events or events[0][0] != "start" or float(events[0][1]) >= 0.2:
        return 0.0  # no leading silence
    for kind, value in events[1:]:
        if kind == "end":
            return max(float(value), 0.0)
    return 0.0  # silent for the whole analysed window: can't tell where content starts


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

        # Pre-scan German (audio source) files: video or audio-only files
        german_map: dict[str, Path] = {}
        for p in sorted(self.de_dir.iterdir()):
            if not p.is_file() or p.suffix.lower() not in VIDEO_EXTS | AUDIO_EXTS:
                continue  # skips .srt/.nfo/.jpg/partial downloads etc.
            tag = extract_tag(p)
            if tag:
                german_map.setdefault(tag, p)

        if not german_map:
            return []

        # Match with Arabic (video source) files
        matches: list[tuple[str, Path, Path]] = []
        for ar_file in sorted(self.ar_dir.iterdir()):
            if not ar_file.is_file() or ar_file.suffix.lower() not in VIDEO_EXTS:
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
            vinfo = probe(video_path)
            ainfo = probe(audio_path)
        except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError) as e:
            self.log(f"Could not read media info: {e}")
            return "Failed: Can't read input"

        if not ainfo["audio"]:
            self.log("The audio source has no audio track.")
            return "Failed: No audio in audio source"
        if not vinfo["fps"]:
            self.log("The video source has no video track.")
            return "Failed: No video in video source"
        if len(ainfo["audio"]) > 1:
            self.log(f"Audio source has {len(ainfo['audio'])} audio tracks; using the first one.")

        dur_vid, dur_aud = vinfo["duration"], ainfo["duration"]
        fps_vid, fps_aud = vinfo["fps"], ainfo["fps"]
        self.log(f"Video: {dur_vid:.2f}s @ {fps_vid:.3f} fps | Audio source: {dur_aud:.2f}s @ "
                 + (f"{fps_aud:.3f} fps" if fps_aud else "no video track"))

        # ---- Speed: a frame-rate difference (e.g. 25 vs 23.976 "PAL speedup") means
        # the audio must be sped up/slowed down by exactly the fps ratio.
        SAME_FPS_TOL = 0.01
        tempo = 1.0
        if fps_aud and abs(fps_vid - fps_aud) >= SAME_FPS_TOL:
            tempo = fps_vid / fps_aud
            if not 0.5 <= tempo <= 2.0:
                self.log(f"Frame-rate ratio {tempo:.4f} looks wrong (bad fps metadata?); not changing speed.")
                tempo = 1.0
        elif not fps_aud:
            self.log("Audio source has no picture: assuming it already runs at the video's speed.")

        # ---- Alignment: compare where the content starts in each file.
        # offset > 0: audio content starts later than the video's -> trim the audio start
        # offset < 0: audio content starts earlier -> delay the audio
        dur_aud_norm = dur_aud / tempo  # audio length on the video's timeline
        durations_equiv = abs(dur_vid - dur_aud_norm) < (0.01 if tempo == 1.0 else 0.15)

        offset = 0.0
        if align_mode == "none":
            self.log("Alignment Mode: NONE -> no lead-in correction.")
        elif durations_equiv:
            self.log("Durations match -> no lead-in correction needed.")
        elif align_mode == "video" and not ainfo["fps"]:
            self.log("Alignment Mode VIDEO needs a picture in both files, but the audio source has none. "
                     "Use Audio alignment for audio-only files. No lead-in correction applied.")
        elif align_mode == "audio" and not vinfo["audio"]:
            self.log("Alignment Mode AUDIO needs sound in both files, but the video source has none. "
                     "No lead-in correction applied.")
        else:
            detect = get_initial_audio_time if align_mode == "audio" else get_initial_video_time
            what = "silence" if align_mode == "audio" else "black"
            self.log(f"Alignment Mode: {align_mode.upper()} (detecting leading {what})")
            if self._cancelled():
                return "Cancelled"
            start_vid = detect(video_path)
            if self._cancelled():
                return "Cancelled"
            start_aud = detect(audio_path)
            self.log(f"Content starts at {start_vid:.3f}s in video, {start_aud:.3f}s in audio source.")
            offset = start_aud / tempo - start_vid
            if abs(offset) < MIN_OFFSET:
                self.log("Lead-ins match -> no correction needed.")
                offset = 0.0

        trim_src = offset * tempo if offset > 0 else 0.0  # seconds of the audio *source* to cut
        delay = -offset if offset < 0 else 0.0              # seconds of silence to add (output time)

        # ---- Build ffmpeg command
        out_ext = out_path.suffix.lower()
        is_mkv = out_ext in (".mkv", ".mka")
        a0 = ainfo["audio"][0]

        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path)]
        if trim_src > 0:
            cmd += ["-ss", f"{trim_src:.3f}"]
        cmd += ["-i", str(audio_path)]

        cmd += ["-map", "0:V"]  # real video stream(s), not cover art

        filters, parts = [], []
        if tempo != 1.0:
            filters.append(f"atempo={tempo:.6f}")
            parts.append(f"Speed x{tempo:.4f}")
            self.log(f"Correcting speed (atempo={tempo:.6f})")
        if delay > 0:
            filters.append(f"adelay=delays={round(delay * 1000)}:all=1")
            parts.append(f"Delayed {delay:.2f}s")
            self.log(f"Delaying audio by {delay:.3f}s.")
        if trim_src > 0:
            parts.append(f"Trimmed {trim_src:.2f}s")
            self.log(f"Trimming {trim_src:.3f}s from start of audio source.")

        if filters:
            cmd += ["-filter_complex", f"[1:a:0]{','.join(filters)}[aout]", "-map", "[aout]"]
        else:
            cmd += ["-map", "1:a:0"]

        can_copy_audio = is_mkv or a0["codec"] in MP4_AUDIO_COPY
        if filters or trim_src > 0 or not can_copy_audio:
            if not can_copy_audio and not (filters or trim_src > 0):
                self.log(f"Audio codec '{a0['codec']}' can't go into {out_ext or 'this file'} as-is; re-encoding.")
            bitrate = min(max(128, 64 * int(a0["channels"])), 384)
            cmd += ["-c:a", "aac", "-b:a", f"{bitrate}k"]
        else:
            self.log("Smart Copy (audio not re-encoded)")
            cmd += ["-c:a", "copy"]
            if not parts:
                parts.append("Smart Copy")

        # Subtitles from the video source
        if vinfo["subs"]:
            if is_mkv:
                cmd += ["-map", "0:s", "-c:s", "copy"]
            elif out_ext in (".mp4", ".m4v", ".mov"):
                text_subs = [s for s in vinfo["subs"] if s["codec"] in TEXT_SUB_CODECS]
                skipped = [s["codec"] for s in vinfo["subs"] if s["codec"] not in TEXT_SUB_CODECS]
                for s in text_subs:
                    cmd += ["-map", f"0:{s['index']}"]
                if text_subs:
                    cmd += ["-c:s", "mov_text"]
                if skipped:
                    self.log(f"Skipping {len(skipped)} image-based subtitle track(s) ({', '.join(skipped)}): "
                             "MP4 can't hold them. Save as .mkv to keep them.")
            else:
                self.log("Subtitles not kept for this output format.")

        # Output is exactly as long as the video. (Not -shortest: it cuts the video if the audio
        # is a bit shorter, and with a subtitle track mapped it stops the output after ~10s.)
        cmd += ["-c:v", "copy"]
        if dur_vid > 0:
            cmd += ["-t", f"{dur_vid:.3f}"]
        cmd.append(str(out_path))

        # ---- Run (stderr goes to a temp file so a chatty ffmpeg can never fill a pipe and hang)
        self.log("Executing ffmpeg...")
        try:
            with tempfile.TemporaryFile() as err:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)
                while proc.poll() is None:
                    if self._cancelled():
                        self.log("!!! Cancellation requested. Terminating FFmpeg...")
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                        self._remove_partial(out_path, "Deleted partial/cancelled output file.")
                        return "Cancelled"
                    time.sleep(0.5)

                if proc.returncode != 0:
                    err.seek(0)
                    stderr_data = err.read().decode("utf-8", errors="replace").strip()
                    self.log(f"FFmpeg Error (code {proc.returncode}): {stderr_data[-4000:]}")
                    self._remove_partial(out_path, "Deleted incomplete output file.")
                    return "Failed: FFmpeg Error"
        except Exception as e:
            self.log(f"Error executing FFmpeg: {e}")
            return f"Failed: {e}"

        self.log("Success.")
        return f"Done ({', '.join(parts)})"

    def _cancelled(self) -> bool:
        return bool(self.cancel_event and self.cancel_event.is_set())

    def _remove_partial(self, out_path: Path, msg: str):
        if out_path.exists():
            try:
                out_path.unlink()
                self.log(msg)
            except Exception as cleanup_err:
                self.log(f"Warning: Could not delete partial file: {cleanup_err}")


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
    parser.add_argument("--align", choices=["video", "audio", "none"], default="video",
                        help="How to line up the start: by black frames (video), silence (audio), or not at all")

    args = parser.parse_args()

    ar_dir = args.arabic_dir
    de_dir = args.german_dir
    out_dir = args.output_dir

    if not ar_dir.is_dir() or not de_dir.is_dir():
        print("Error: Input directories not found.")
        sys.exit(1)

    out_dir.mkdir(parents=True, exist_ok=True)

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
        processor.process_pair(tag, ar_file, de_file, out_file, align_mode=args.align)


if __name__ == "__main__":
    main()
