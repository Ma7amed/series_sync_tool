# PyInstaller build of Series Sync: one folder (dist\SeriesSync) with two programs sharing one runtime:
#   SeriesSync.exe         the app window (no console)            <- app_window.py
#   SeriesSync-Server.exe  server mode in a console (+ browser)   <- launcher.py
# Run it through build_exe.ps1, which stages ffmpeg and sets SERIESSYNC_FFMPEG_DIR.
import os

from PyInstaller.utils.hooks import collect_submodules

root = SPECPATH
ffmpeg_dir = os.environ["SERIESSYNC_FFMPEG_DIR"]
icon = os.path.join(root, "assets", "icon.ico")

common = dict(
    pathex=[root],
    datas=[(os.path.join(root, "templates"), "templates"), (ffmpeg_dir, "ffmpeg")],
    hiddenimports=["scene_align", "server", "sync_series"],
)
uvicorn_modules = collect_submodules("uvicorn")

win_a = Analysis([os.path.join(root, "app_window.py")], hiddenimports=common["hiddenimports"] + uvicorn_modules,  # noqa: F821
                 pathex=common["pathex"], datas=common["datas"])
srv_a = Analysis([os.path.join(root, "launcher.py")], hiddenimports=common["hiddenimports"] + uvicorn_modules,  # noqa: F821
                 pathex=common["pathex"], datas=[], excludes=["webview", "clr", "clr_loader", "pythonnet"])

win_exe = EXE(PYZ(win_a.pure), win_a.scripts, exclude_binaries=True, name="SeriesSync",  # noqa: F821
              icon=icon, console=False)
srv_exe = EXE(PYZ(srv_a.pure), srv_a.scripts, exclude_binaries=True, name="SeriesSync-Server",  # noqa: F821
              icon=icon, console=True)

COLLECT(win_exe, win_a.binaries, win_a.datas, srv_exe, srv_a.binaries, srv_a.datas, name="SeriesSync")  # noqa: F821
