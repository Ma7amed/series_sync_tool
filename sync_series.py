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

ALIGN_MODES = ("video", "audio", "smart", "none")

# How long a lead-in difference must be before we bother correcting it (seconds)
MIN_OFFSET = 0.15

# ffmpeg/ffprobe are console programs: without this, the window app (no console of its own)
# would flash a black console window for every call.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_text(cmd: list[str]) -> str:
    """Run a command and return stdout+stderr as text (never raises on bad bytes)."""
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    return proc.stdout


def run_ffprobe(args):
    """Run ffprobe and return stdout as text."""
    cmd = ["ffprobe", "-v", "error"] + args
    out = subprocess.check_output(cmd, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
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
        "format=duration:stream=index,codec_type,codec_name,channels,channel_layout,sample_rate,"
        "avg_frame_rate,r_frame_rate,start_time"
        ":stream_disposition=attached_pic",
        "-of", "json",
        str(path),
    ])
    data = json.loads(out or "{}")
    # vstart: when the main video track starts (s). Audio tracks may start later (MP4 edit lists).
    info = {"duration": 0.0, "fps": 0.0, "vstart": 0.0, "audio": [], "subs": []}

    def _start(s):
        try:
            return float(s.get("start_time") or 0.0)
        except ValueError:
            return 0.0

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
            info["vstart"] = _start(s)
        elif kind == "audio":
            info["audio"].append({
                "codec": s.get("codec_name", ""),
                "channels": s.get("channels") or 2,
                "layout": s.get("channel_layout") or "",
                "sample_rate": int(s.get("sample_rate") or 48000),
                "start": _start(s),
            })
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


# Folder names that say nothing about the series
_GENERIC_FOLDER = re.compile(
    r"^(video|videos|audio|sound|picture|output|synced|dub|dubbed|original|originals|series|shows?|tv|"
    r"downloads?|movies?|media|new folder|arabic|english|german|french|spanish|italian|turkish|"
    r"(season|staffel|saison|temporada)\s*\d+|s\d{1,2}|\d+)$", re.IGNORECASE)


def _clean_title(text: str) -> str:
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}", " ", text)      # [FASELHD] (2016) {tags}
    text = re.sub(r"[._\-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+(19|20)\d\d$", "", text)                     # trailing year
    if text and (text.islower() or text.isupper()):
        text = text.title()
    return text


def guess_series_name(file_names, folder: Path | None = None) -> str:
    """The series name, from the text before the SxxEyy tag in the file names
    ("The.Good.Place.S01E01.720p.mkv" -> "The Good Place"); else from the folder names."""
    counts = {}
    for name in file_names:
        m = TAG_RE.search(name)
        title = _clean_title(name[:m.start()]) if m else ""
        if title:
            counts[title.lower()] = counts.get(title.lower(), (0, title))[0] + 1, title
    if counts:
        return max(counts.values())[1]
    for part in ([folder] + list(folder.parents)) if folder else []:
        title = _clean_title(part.name)
        if title and not _GENERIC_FOLDER.match(title) and len(title) > 1:
            return title
    return ""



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
        self.last_report = None      # filled on success: what was done, for the web page's sync map
        self._smart_segments = None

        if align_mode not in ALIGN_MODES:
            # Never silently fall into another mode (an outdated server once treated "smart" as "video")
            self.log(f"Unknown alignment mode '{align_mode}'. Known modes: {', '.join(ALIGN_MODES)}. "
                     "If you just updated the tool, restart the server.")
            return f"Failed: Unknown mode '{align_mode}'"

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
        pieces = None  # Smart mode with several segments: piecewise audio plan
        smart_done = False
        if align_mode == "smart":
            kind, value = self._smart_align(video_path, audio_path, vinfo, ainfo, tempo, dur_aud)
            if kind == "cancelled":
                return "Cancelled"
            if kind == "error":
                return f"Failed: {value}"
            if kind == "pieces":
                pieces, smart_done = value, True
            elif kind == "offset":
                offset, smart_done = value, True
            else:  # fallback to a simpler mode
                align_mode = value

        if smart_done:
            pass
        elif align_mode == "none":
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
        filters, parts = [], []
        if tempo != 1.0:
            parts.append(f"Speed x{tempo:.4f}")
            self.log(f"Correcting speed (atempo={tempo:.6f})")

        if pieces is not None:
            # Smart mode: rebuild the audio from slices of the audio source plus silences
            inputs, graph = self._piecewise_audio(audio_path, pieces, tempo, a0,
                                                  video_vstart=vinfo["vstart"], source_vstart=ainfo["vstart"])
            cmd += inputs
            cmd += ["-map", "0:V", "-filter_complex", graph, "-map", "[aout]"]
            n_audio = sum(1 for p in pieces if p[0] == "audio")
            parts.append(f"Scene-matched {n_audio} parts")
            filters.append("piecewise")  # forces re-encoding below
        else:
            if trim_src > 0:
                cmd += ["-ss", f"{trim_src:.3f}"]
            cmd += ["-i", str(audio_path)]
            cmd += ["-map", "0:V"]  # real video stream(s), not cover art

            if tempo != 1.0:
                filters.append(f"atempo={tempo:.6f}")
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
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, creationflags=NO_WINDOW)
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
        segs = self._smart_segments or [{"start": 0.0, "end": dur_vid, "offset": offset, "score": None}]
        self.last_report = {
            "mode": "smart" if smart_done else align_mode,
            "duration": round(dur_vid, 3),
            "tempo": round(tempo, 6),
            "segments": [{"start": round(g["start"], 3), "end": round(min(g["end"], dur_vid), 3),
                          "offset": round(g["offset"], 3),
                          "score": None if g.get("score") is None else round(float(g["score"]), 3)}
                         for g in segs],
        }
        return f"Done ({', '.join(parts)})"

    def _smart_align(self, video_path, audio_path, vinfo, ainfo, tempo, dur_aud):
        """
        Scene matching. Returns one of:
          ("pieces", [...])     several segments -> piecewise audio
          ("offset", seconds)   one constant offset (same meaning as the simple modes)
          ("fallback", mode)    can't use smart mode here; use this simpler mode instead
          ("error", message) / ("cancelled", None)
        """
        if not ainfo["fps"]:
            mode = "audio" if vinfo["audio"] else "none"
            self.log(f"Smart mode matches the picture, but the audio source has none. Falling back to {mode.upper()} alignment.")
            return "fallback", mode
        try:
            import scene_align
        except ImportError:
            return "error", ("Smart mode needs numpy, which this Python doesn't have. "
                             f"Install it with: \"{sys.executable}\" -m pip install numpy  (then restart the server)")

        self.log("Alignment Mode: SMART (scene matching)")
        try:
            segments, warnings = scene_align.analyze(video_path, audio_path, tempo, self.log,
                                                     self.cancel_event, video_fps=vinfo["fps"])
        except scene_align.Cancelled:
            return "cancelled", None
        except scene_align.AlignError as e:
            self.log(f"Scene matching failed: {e}")
            return "error", "Scene matching failed"
        if self._cancelled():
            return "cancelled", None

        for w in warnings:
            self.log(f"Warning: {w}")
        self._smart_segments = segments
        pieces = scene_align.plan_pieces(segments, tempo, dur_aud / tempo)
        for line in scene_align.describe(segments, pieces):
            self.log(line)

        if len(segments) == 1:
            off = segments[0]["offset"]
            return "offset", (off if abs(off) >= 0.04 else 0.0)  # below one frame: leave as is
        return "pieces", pieces

    def _piecewise_audio(self, audio_path: Path, pieces, tempo: float, a0: dict,
                         video_vstart: float = 0.0, source_vstart: float = 0.0):
        """ffmpeg inputs + filter graph that glue audio slices and silences into one track [aout].

        Piece times are relative to each file's picture start (that's what the fingerprints see).
        Seeking (-ss) works in file time, and the audio track may start later than the picture
        (MP4 edit list, e.g. +0.536 s), so both are converted here."""
        layout = a0.get("layout") or {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(int(a0["channels"]), "stereo")
        rate = int(a0.get("sample_rate") or 48000)
        fmt = f"aresample={rate},aformat=sample_fmts=fltp:sample_rates={rate}:channel_layouts={layout}"
        speed = f"atempo={tempo:.6f}," if tempo != 1.0 else ""
        audio_start = float(a0.get("start") or 0.0)
        if video_vstart > 0.001:  # output audio starts at 0, the copied picture at video_vstart
            pieces = [("silence", video_vstart)] + list(pieces)
        inputs, chains, labels = [], [], []
        n_input = 1  # input 0 is the video
        for i, p in enumerate(pieces):
            if p[0] == "audio":
                _, src_start, src_dur, out_dur = p
                src_file = source_vstart + src_start
                # If the slice begins before the audio track does, keep that lead-in as silence
                # (otherwise resetting timestamps below would pull the audio early).
                lead = max(0.0, audio_start - src_file)
                pad = f"adelay=delays={round(lead * 1000)}:all=1," if lead > 0.0005 else ""
                # read a little extra, then cut to the exact length so pieces never drift
                inputs += ["-ss", f"{max(0.0, src_file):.6f}", "-t", f"{src_dur + 0.1:.6f}", "-i", str(audio_path)]
                fade = min(0.01, out_dur / 4)  # tiny fades avoid clicks at the joins
                chains.append(
                    f"[{n_input}:a:0]asetpts=PTS-STARTPTS,{pad}{speed}{fmt},afade=t=in:d={fade:.4f},"
                    f"apad,atrim=end={out_dur:.6f},afade=t=out:st={out_dur - fade:.6f}:d={fade:.4f}[p{i}]")
                n_input += 1
            else:
                chains.append(f"anullsrc=r={rate}:cl={layout},{fmt},atrim=end={p[1]:.6f}[p{i}]")
            labels.append(f"[p{i}]")
        chains.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[aout]")
        return inputs, ";".join(chains)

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
    parser.add_argument("--align", choices=["video", "audio", "smart", "none"], default="video",
                        help="How to line up: by leading black frames (video), leading silence (audio), "
                             "scene matching through the whole file (smart, needs numpy), or not at all")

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
