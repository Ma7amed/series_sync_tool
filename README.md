<div align="center">

<img src="assets/icon.png" width="96" alt="Series Sync icon">

# Series Sync

**Put the audio of one release onto the picture of another: in sync, a whole season at a time.**

Have an episode with the picture you want and another one in the language you want?
Series Sync matches them up, lines the sound up with the picture and writes a new file,
without re-encoding the video.

[![Download the installer](https://img.shields.io/badge/Download-Windows%20installer-2F62D9?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/Ma7amed/series_sync_tool/releases/latest/download/SeriesSync-Setup.exe)
&nbsp;
[![Download the portable zip](https://img.shields.io/badge/Portable-zip-7A4CD6?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/Ma7amed/series_sync_tool/releases/latest/download/SeriesSync-Portable.zip)

[![Latest release](https://img.shields.io/github/v/release/Ma7amed/series_sync_tool?label=latest&color=7A4CD6)](https://github.com/Ma7amed/series_sync_tool/releases/latest)
[![Build](https://img.shields.io/github/actions/workflow/status/Ma7amed/series_sync_tool/release.yml?label=build)](https://github.com/Ma7amed/series_sync_tool/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-555)](LICENSE)

<img src="preview1.png" alt="Series Sync: the whole-season view with the sync map" width="900">

</div>

## What it does

You point it at two folders, for example **Arabic** (the picture you want to keep) and **German** (the sound you want). Then it:

1. **Pairs the episodes** by their `S01E03`-style tags, whatever the rest of the file name says.
2. **Fixes the speed.** A 25 fps European release plays about 4% faster than a 23.976 fps one, so the audio is slowed or sped up to match.
3. **Lines the sound up with the picture.** It handles different intros, studio logos, ad-break gaps and even scenes that are in a different order (see [Alignment modes](#alignment-modes)).
4. **Writes the new file.** The video is copied as-is (no quality loss, takes seconds). Subtitles from the video file are kept, and the audio is only re-encoded when it has to be.

## Download and run (Windows)

There are two ways to get it. Both include ffmpeg, so there is nothing else to install.

**Installer (recommended)**

1. **[Download SeriesSync-Setup.exe](https://github.com/Ma7amed/series_sync_tool/releases/latest/download/SeriesSync-Setup.exe)** and run it. No admin rights needed: it installs just for you.
2. Start **Series Sync** from the Start menu (or the desktop shortcut, if you chose one).
3. To update, run the newer installer. To remove it, use **Settings → Apps**.

**Portable (no installation)**

1. **[Download SeriesSync-Portable.zip](https://github.com/Ma7amed/series_sync_tool/releases/latest/download/SeriesSync-Portable.zip)** and unzip it anywhere, for example on a USB stick.
2. Open the `SeriesSync` folder and double-click **`SeriesSync.exe`**.

The portable copy keeps its settings and logs in a `data` folder next to the exe, so it leaves
nothing on the computer.

Either way, Series Sync opens in **its own window**. Everything runs on your own computer; nothing
is uploaded.

- **Browse** opens the normal Windows folder and file dialogs, or just **drag a folder or file from
  Explorer** onto a field.
- While it syncs, the **taskbar button shows the progress**, and it flashes when the sync is done
  while you're working in another window.
- The window can be any size: the panels fill it and each one scrolls on its own.
- Close the window to quit (if a sync is still running, it asks first). Starting it again while
  it's open just brings the window to the front.

### Server mode (browser, or other devices)

Both downloads also include **`SeriesSync-Server.exe`** (the installer adds a **Series Sync
(server mode)** shortcut). It runs in a console window and opens the page in your browser instead
of its own window; close the console to stop it.

```text
SeriesSync-Server.exe              this computer only, http://127.0.0.1:8000
SeriesSync-Server.exe --port 9000  another port
SeriesSync-Server.exe --lan        also other devices on your network, e.g. the files are on a
                                   home server and you use the page from your laptop
```

With `--lan` it prints a link that includes a random **access code**; other devices need that
link once (it's then remembered). **Anyone with the link can browse that computer's drives and
write files**, so only use `--lan` on a network you trust. Windows may ask to let it through the
firewall.

> **"Windows protected your PC"?** The app isn't code-signed (that costs money every year), so
> SmartScreen doesn't know it yet. Click **More info → Run anyway** (for the installer and the exe
> alike). Some antivirus programs also flag apps built with PyInstaller by mistake. If you'd rather not run the exe, [run it from the
> source code](#run-from-source) instead.

## How to use it

### Whole season
1. **Take the picture from:** the folder with the video you want to keep.
2. **Take the sound from:** the folder with the audio language you want.
3. **Save synced files to:** where the new files go. The files are named like `My Show S01E01.mp4`;
   the series name is taken from the file names when you scan (you can change it).
4. Choose how to **line up** the files (see below), click **Scan folders**, check the pairs, then click **Sync episodes**.

### One episode
Pick the two files, a folder and a file name, then click **Sync this episode**.

Each finished episode shows a **sync map**: the picture lane over the sound lane, with how far
the audio was shifted in each part. Click **Stop** any time; a half-written file is deleted.

## Alignment modes

| Line up by | How it works | Use it when |
|---|---|---|
| **Scene matching** (best) | Compares the *picture* of both files frame by frame and finds where each scene sits in the other file. Gives every part its own offset. | The releases differ by more than a fixed delay: different ad-break gaps, extra or missing scenes, scenes in a different order. Slower (reads both files' pictures, about a minute per episode). |
| **First black frame** | Skips the black frames at the start of both files and lines up the first real picture. | Both releases start the same way and only the lead-in differs. Fast. |
| **First silence** | Skips the silence at the start of both files. | The picture starts with logos or text that differ between releases. |
| **Don't shift** | Doesn't shift anything; only fixes the speed. | The files already start together. |

If scene matching can't use the picture (for example, the audio source has no video), it says so and
falls back to a simpler mode.

## Run from source

Requires **Python 3.10+** and **ffmpeg** on your PATH (`winget install Gyan.FFmpeg` on Windows).

```bash
git clone https://github.com/Ma7amed/series_sync_tool.git
cd series_sync_tool
python -m venv .venv-win
.venv-win\Scripts\pip install -r requirements.txt     # macOS/Linux: .venv-win/bin/pip ...
```

Then start it:

```bash
python app_window.py    # the app in its own window (Windows: uses Edge WebView2)
python launcher.py      # server mode: starts the server and opens the browser (same options as above)
```

On Windows you can double-click `start_app.bat` (the window, no console) or `start_server.bat` (server mode).

There is also a command-line version for whole folders:

```bash
python sync_series.py <video_dir> <audio_dir> <output_dir> --align smart
```

## Build the Windows app yourself

```powershell
.venv-win\Scripts\pip install pyinstaller
.\build_exe.ps1        # -> dist\SeriesSync\ (both programs) and dist\SeriesSync-Portable.zip
```

For the installer, install [Inno Setup 6](https://jrsoftware.org/isdl.php) and run
`ISCC.exe /DAppVersion=1.2.0 installer\SeriesSync.iss` (makes `dist\SeriesSync-Setup.exe`).

Releases are built automatically by GitHub Actions ([`release.yml`](.github/workflows/release.yml)).
Pushing a tag such as `v1.2.0` builds the app and publishes it as a release.

## How it works

- **[`sync_series.py`](sync_series.py)**: episode matching, speed correction, the simple alignment modes and the final ffmpeg run.
- **[`scene_align.py`](scene_align.py)**: scene matching. It reduces every frame to a tiny 32×18 grayscale fingerprint and matches 10-second windows of the video against the whole audio source. Windows with the same offset are grouped into segments, and each segment's offset is refined to a fraction of a frame. The switch from one segment to the next is placed at a black frame where possible, and silence is added only where the audio source has a shorter gap.
- **[`server.py`](server.py)** and **[`templates/index.html`](templates/index.html)**: the FastAPI server and the web interface, with a live log over server-sent events.
- **[`app_window.py`](app_window.py)**: the app (`SeriesSync.exe`): runs the server on this computer only and shows it in a WebView2 window; one copy at a time.
- **[`launcher.py`](launcher.py)**: server mode (`SeriesSync-Server.exe`), plus what both share: where settings live (portable or per-user), the bundled ffmpeg, ports.
- **[`seriessync.spec`](seriessync.spec)** and **[`installer/SeriesSync.iss`](installer/SeriesSync.iss)**: how the Windows programs and the installer are built.

## Contributing

Bug reports and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). When a sync goes
wrong, the log shown in the app (especially the scene matching segment list) is the most useful thing to include.

## License

[MIT](LICENSE). The Windows download bundles [FFmpeg](https://ffmpeg.org), which is licensed under
the GPL. Its license is included in the zip under `_internal\ffmpeg\`.
