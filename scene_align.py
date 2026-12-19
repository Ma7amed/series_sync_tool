"""
Smart (scene matching) alignment.

Two releases of the same episode often differ by more than a constant offset: ad-break
separators (black gaps) of different lengths, or extra/missing material. A single offset
then drifts further out of sync after every gap.

This module matches the *picture* of the two files (it is the same in both, whatever the
language) to find where the offset changes, and returns a list of segments, each with its
own offset. sync_series.py turns that into a piecewise audio track.

Timeline convention: everything is in OUTPUT time (= the video file's timeline). The audio
source is mapped onto it after speed correction: t_out = t_src / tempo.
An offset d means: video time t shows the same picture as audio-source (output) time t + d.
"""
import subprocess
import threading
from fractions import Fraction

import numpy as np

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flash (window app)
FP_W, FP_H = 32, 18     # fingerprint size (tiny grayscale frames)
FP_FPS = 10.0           # fallback fingerprint rate (normally the video's own frame rate is used)
COARSE_FPS = 5.0        # the global search uses about this many fingerprints per second
WIN_S = 10.0            # matching window length (seconds)
HOP_S = 5.0             # step between windows
MIN_SCORE = 0.55        # window similarity needed to trust a match (1.0 = identical)
MIN_MARGIN = 0.08       # best match must beat the best *different* offset by this much
SAME_OFFSET_S = 0.35    # windows within this distance belong to the same segment


class AlignError(Exception):
    pass


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------

def extract_fingerprints(path, rate: float, cancel_event=None) -> np.ndarray:
    """Decode `path` at `rate` frames/s into tiny grayscale frames: uint8 array (N, W*H)."""
    # Exact fraction (24000/1001, 25/1...) so a file read at its own frame rate is passed through 1:1
    frac = Fraction(rate).limit_denominator(100000)
    # Skipping the deblocking filter is invisible at 32x18 and saves decode time
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "0",
           "-skip_loop_filter", "all", "-i", str(path),
           "-an", "-sn", "-dn",
           "-vf", f"fps={frac.numerator}/{frac.denominator},scale={FP_W}:{FP_H}:flags=area,format=gray",
           "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    chunks, err = [], []
    reader = threading.Thread(target=lambda: chunks.append(proc.stdout.read()), daemon=True)
    err_reader = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
    reader.start()
    err_reader.start()
    while reader.is_alive():
        reader.join(0.5)
        if cancel_event is not None and cancel_event.is_set():
            proc.kill()
            proc.wait()
            raise Cancelled()
    proc.wait()
    err_reader.join(5)
    if proc.returncode != 0:
        msg = (err[0] if err else b"").decode("utf-8", "replace").strip()
        raise AlignError(f"Could not read the picture of {path}: {msg[-500:]}")
    raw = chunks[0] if chunks else b""
    n = len(raw) // (FP_W * FP_H)
    if n == 0:
        raise AlignError(f"No video frames could be read from {path}")
    return np.frombuffer(raw[: n * FP_W * FP_H], np.uint8).reshape(n, FP_W * FP_H)


def _normalize(f: np.ndarray):
    """Zero-mean/unit-norm rows so a dot product is a correlation in [-1, 1].
    Black or flat frames carry no information: they are zeroed and flagged invalid."""
    f = f.astype(np.float32)
    mean = f.mean(1, keepdims=True)
    std = f.std(1, keepdims=True)
    valid = (std[:, 0] > 6.0) & (mean[:, 0] > 12.0)
    n = (f - mean) / np.maximum(std, 1e-3) / np.sqrt(f.shape[1])
    n[~valid] = 0.0
    return n, valid


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _window_matches(na, va, nb, fps, cancel_event=None):
    """For each window of the video, find the best offset anywhere in the audio source."""
    coarse = max(1, round(fps / COARSE_FPS))
    a, b, v = na[::coarse], nb[::coarse], va[::coarse]
    rate = fps / coarse
    win, hop = int(WIN_S * rate), int(HOP_S * rate)
    nb_pos = len(b) - win + 1
    if nb_pos < 1 or len(a) < win:
        raise AlignError("Files are too short for scene matching.")
    exclude = int(1.5 * rate)  # "different offset" means at least this far from the best
    out = []
    for i in range(0, len(a) - win + 1, hop):
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled()
        n_valid = int(v[i:i + win].sum())
        t = (i + win / 2) / rate
        if n_valid < win * 0.4:
            out.append({"t": t, "i": i * coarse, "valid": False})
            continue
        c = a[i:i + win] @ b.T                       # win x len(b)
        acc = np.zeros(nb_pos, np.float32)
        for w in range(win):                          # sum along diagonals
            acc += c[w, w:w + nb_pos]
        acc /= n_valid
        j = int(acc.argmax())
        best = float(acc[j])
        lo, hi = max(0, j - exclude), min(nb_pos, j + exclude + 1)
        rest = np.concatenate([acc[:lo], acc[hi:]])
        second = float(rest.max()) if len(rest) else -1.0
        out.append({"t": t, "i": i * coarse, "valid": True, "offset": (j - i) / rate,
                    "score": best, "margin": best - second})
    return out


def _runs(windows):
    """Group confident windows with the same offset into runs; drop lone outliers."""
    conf = [w for w in windows if w["valid"] and w["score"] >= MIN_SCORE and w["margin"] >= MIN_MARGIN]
    runs = []
    for w in conf:
        if runs and abs(w["offset"] - np.median(runs[-1]["offsets"])) <= SAME_OFFSET_S:
            runs[-1]["wins"].append(w)
            runs[-1]["offsets"].append(w["offset"])
        else:
            runs.append({"wins": [w], "offsets": [w["offset"]]})
    runs = [r for r in runs if len(r["wins"]) >= 2]
    merged = []  # runs split only by dropped outliers are the same segment
    for r in runs:
        if merged and abs(np.median(r["offsets"]) - np.median(merged[-1]["offsets"])) <= SAME_OFFSET_S:
            merged[-1]["wins"] += r["wins"]
            merged[-1]["offsets"] += r["offsets"]
        else:
            merged.append(r)
    return merged


def _refine(na, va, nb, start, end, coarse_off, fps):
    """Sub-frame offset for frames [start, end): best mean similarity + parabolic peak fit."""
    k0 = int(round(coarse_off * fps))
    reach = max(3, int(round(0.6 * fps)))  # coarse estimate is within ~0.2s; search +-0.6s
    ks = np.arange(k0 - reach, k0 + reach + 1)
    idx = np.arange(start, end)
    idx = idx[va[idx]]
    scores = []
    for k in ks:
        j = idx + k
        ok = (j >= 0) & (j < len(nb))
        scores.append(float((na[idx[ok]] * nb[j[ok]]).sum() / max(1, len(idx))))
    scores = np.array(scores)
    m = int(scores.argmax())
    frac = 0.0
    if 0 < m < len(ks) - 1:
        y0, y1, y2 = scores[m - 1], scores[m], scores[m + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            frac = float(np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    return (ks[m] + frac) / fps, float(scores[m])


def _consistency(na, va, nb, vb, idx, k):
    """Per-frame evidence that video frame idx shows audio-source frame idx+k (+ good, - bad)."""
    j = idx + k
    inside = (j >= 0) & (j < len(nb))
    jj = np.clip(j, 0, len(nb) - 1)
    b_black = ~vb[jj] | ~inside
    sim = (na[idx] * nb[jj]).sum(1)
    content = np.where(inside, sim - 0.5, -0.5)
    black = np.where(b_black, 0.5, -0.5)          # black should meet black
    return np.where(va[idx], content, black)


def _overlap_gap(d1, d2, seg1_len):
    """Silence (seconds) plan_pieces inserts when switching from offset d1 to d2: only when the
    next segment would re-play audio the previous one just played (its gap is a little shorter in
    the audio source). A bigger jump back lands before that audio: the scenes are in a different
    order and the audio there has not been played yet, so no silence is needed."""
    back = d1 - d2
    return back if 0 < back < seg1_len else 0.0


def _best_cut(na, va, nb, vb, lo, hi, d1, d2, fps, seg1_len):
    """
    Where to switch from offset d1 to d2 between video frames lo..hi.
    If the audio source's gap is shorter (d2 < d1) we insert silence of (d1-d2) right after the
    cut, so the cut must sit where the video is black long enough. Maximises total evidence.
    """
    k1, k2 = int(round(d1 * fps)), int(round(d2 * fps))
    gap = int(round(_overlap_gap(d1, d2, seg1_len) * fps))
    if hi - lo < gap + 1:  # the silence is longer than the search range: widen it
        hi = min(len(na), lo + gap + int(2 * fps))
        gap = min(gap, hi - lo)
    if hi <= lo:
        return lo / fps
    idx = np.arange(lo, hi)
    c1 = _consistency(na, va, nb, vb, idx, k1)
    c2 = _consistency(na, va, nb, vb, idx, k2)
    c0 = np.where(va[idx], -0.5, 0.5)               # silence is fine over black, bad over content
    p1, p2, p0 = (np.concatenate([[0.0], np.cumsum(c)]) for c in (c1, c2, c0))
    n = len(idx)
    t = np.arange(0, n - gap + 1)
    f = p1[t] + (p0[t + gap] - p0[t]) + (p2[n] - p2[t + gap])
    best = f.max()
    good = np.flatnonzero(f >= best - 0.25)
    # middle of the plateau that contains the maximum
    m = int(f.argmax())
    run_lo = run_hi = m
    s = set(good.tolist())
    while run_lo - 1 in s:
        run_lo -= 1
    while run_hi + 1 in s:
        run_hi += 1
    return (lo + (run_lo + run_hi) / 2) / fps


def analyze_fingerprints(fa, fb, fps=FP_FPS, log=print, cancel_event=None):
    """
    fa: video fingerprints at `fps`. fb: audio-source fingerprints sampled so that they also
    sit on an `fps` grid in output time. Returns segments covering the whole video:
      [{"start", "end", "offset", "score"}...]  (seconds, output timeline)
    and a list of warnings.
    """
    na, va = _normalize(fa)
    nb, vb = _normalize(fb)
    total = len(fa) / fps

    windows = _window_matches(na, va, nb, fps, cancel_event)
    runs = _runs(windows)
    if not runs:
        raise AlignError("The two files' pictures don't match anywhere: are they the same episode?")

    hop_f = int(HOP_S * fps)
    win_f = int(WIN_S * fps)
    segs = []
    for r in runs:
        start = r["wins"][0]["i"]
        end = min(len(fa), r["wins"][-1]["i"] + win_f)
        off, score = _refine(na, va, nb, start, end, float(np.median(r["offsets"])), fps)
        segs.append({"lo": start, "hi": end, "offset": off, "score": score})

    warnings = []
    # Long stretches of real picture with no confident match: probably material that exists only
    # in the video file. The audio there will come from whichever neighbouring segment covers it.
    bad = [w for w in windows if w["valid"] and not (w["score"] >= MIN_SCORE and w["margin"] >= MIN_MARGIN)]
    if bad:
        stretch = [bad[0]]
        for w in bad[1:] + [None]:
            if w is not None and w["t"] - stretch[-1]["t"] <= HOP_S + 0.01:
                stretch.append(w)
                continue
            if len(stretch) * HOP_S >= 20:
                warnings.append(f"No confident match for {_fmt(stretch[0]['t'] - WIN_S / 2)}–"
                                f"{_fmt(stretch[-1]['t'] + WIN_S / 2)}: this part may exist only in the video file.")
            if w is not None:
                stretch = [w]

    # Cut points between neighbouring segments
    cuts = []
    for s1, s2 in zip(segs, segs[1:]):
        lo = max(s1["lo"], s1["hi"] - win_f - hop_f)
        hi = min(len(fa), max(s2["lo"] + win_f + hop_f, lo + 1))
        lo, hi = max(0, lo - hop_f), min(len(fa), hi + hop_f)
        cuts.append(_best_cut(na, va, nb, vb, lo, hi, s1["offset"], s2["offset"], fps,
                              (s1["hi"] - s1["lo"]) / fps))

    bounds = [0.0] + cuts + [total]
    result = []
    for i, s in enumerate(segs):
        result.append({"start": bounds[i], "end": bounds[i + 1], "offset": s["offset"], "score": s["score"]})
    return result, warnings


def analyze(video_path, audio_path, tempo: float, log=print, cancel_event=None, video_fps: float = 0.0):
    """Fingerprint both files (in parallel) and return (segments, warnings).
    Fingerprints are taken at the video's own frame rate (one per frame) when it is sensible;
    after speed correction the audio source's frames then land 1:1 on the same grid."""
    fps = video_fps if 10.0 <= video_fps <= 61.0 else FP_FPS
    results, errors = {}, []
    failed = threading.Event()  # one extraction failed: stop the other (without cancelling the job)

    class _Stop:
        @staticmethod
        def is_set():
            return failed.is_set() or (cancel_event is not None and cancel_event.is_set())

    def run(key, path, rate):
        try:
            results[key] = extract_fingerprints(path, rate, _Stop)
        except BaseException as e:  # noqa: BLE001 - re-raised below in the caller thread
            errors.append(e)
            failed.set()

    log("Scene matching: reading both files' pictures (takes a minute or two)...")
    threads = [threading.Thread(target=run, args=("a", video_path, fps), daemon=True),
               # sample the audio source so its frames land on the same grid in output time
               threading.Thread(target=run, args=("b", audio_path, fps / tempo), daemon=True)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        # report the real failure, not the "stopped" of the other thread
        real = [e for e in errors if not isinstance(e, Cancelled)]
        if real and not (cancel_event is not None and cancel_event.is_set()):
            raise real[0]
        raise errors[0]
    log("Scene matching: comparing scenes...")
    return analyze_fingerprints(results["a"], results["b"], fps, log, cancel_event)


# ---------------------------------------------------------------------------
# From segments to audio pieces
# ---------------------------------------------------------------------------

def plan_pieces(segments, tempo: float, audio_out_duration: float):
    """
    Turn segments into an ordered list of pieces that together last exactly as long as the video:
      ("audio", src_start, src_duration, out_duration)  - a slice of the audio source
      ("silence", out_duration)
    Segments may jump back in the audio source (the two releases put scenes in a different
    order). But when the next segment would re-play audio the previous one just played (its gap
    is shorter in the audio source), silence is inserted instead.
    """
    pieces = []
    prev = None  # audio-source interval (output time) the previous segment played
    for seg in segments:
        length = seg["end"] - seg["start"]
        if length <= 0:
            continue
        want_s, want_e = seg["start"] + seg["offset"], seg["end"] + seg["offset"]
        s = max(want_s, 0.0)
        if prev is not None and prev[0] <= s < prev[1]:
            s = prev[1]
        e = min(want_e, audio_out_duration)
        if e - s <= 0.001:
            pieces.append(("silence", length))
            continue
        if s - want_s > 0.001:
            pieces.append(("silence", s - want_s))
        pieces.append(("audio", s * tempo, (e - s) * tempo, e - s))
        if want_e - e > 0.001:
            pieces.append(("silence", want_e - e))
        prev = (s, e)
    merged = []
    for p in pieces:
        if p[0] == "silence" and merged and merged[-1][0] == "silence":
            merged[-1] = ("silence", merged[-1][1] + p[1])
        else:
            merged.append(p)
    return merged


def _fmt(t: float) -> str:
    t = round(max(0.0, t), 1)  # round first so 59.96 s shows as 01:00.0, not 00:60.0
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}" if t >= 3600 \
        else f"{int(t // 60):02d}:{t % 60:04.1f}"


def describe(segments, pieces):
    """Human-readable summary lines for the log."""
    lines = []
    for i, s in enumerate(segments):
        change = ""
        if i:
            p = segments[i - 1]
            delta = s["offset"] - p["offset"]
            if delta > 0:
                change = f"  <- audio source has {delta:.2f}s more here: skipped"
            elif _overlap_gap(p["offset"], s["offset"], p["end"] - p["start"]):
                change = f"  <- audio source gap {-delta:.2f}s shorter: silence added"
            else:
                change = f"  <- scene order differs: audio jumps back {-delta:.2f}s"
        lines.append(f"  {_fmt(s['start'])} - {_fmt(s['end'])}  offset {s['offset']:+.2f}s  "
                     f"(match {s['score']:.2f}){change}")
    added = sum(p[1] for p in pieces if p[0] == "silence")
    lines.append(f"  {len(segments)} segment(s), {len(pieces)} audio piece(s), {added:.2f}s of silence in total")
    return lines
