# Builds dist\SeriesSync\ (SeriesSync.exe = app window, SeriesSync-Server.exe = server mode; ffmpeg bundled)
# and the portable zip dist\SeriesSync-Portable.zip. The installer is made from the same folder
# (installer\SeriesSync.iss).
# Run from the repo root:  .\build_exe.ps1
# Needs: .venv-win with requirements.txt + pyinstaller, and ffmpeg/ffprobe on PATH (winget install Gyan.FFmpeg).
# The GitHub release workflow (.github/workflows/release.yml) runs this same script.
param(
    # Build cache. Defaults to D:\tmp (C: is nearly full on the dev machine), else the system temp folder.
    [string]$WorkDir = $(if (Test-Path "D:\tmp") { "D:\tmp\claude-video_sync\pyinstaller" } else { Join-Path ([IO.Path]::GetTempPath()) "seriessync-pyinstaller" }),
    [string]$Python = ".\.venv-win\Scripts\python.exe"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Stage ffmpeg + ffprobe (and ffmpeg's license, which must ship with it) for bundling
$ffmpeg = (Get-Command ffmpeg -ErrorAction Stop).Source
$ffprobe = (Get-Command ffprobe -ErrorAction Stop).Source
$stage = Join-Path $WorkDir "ffmpeg"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item $ffmpeg, $ffprobe $stage -Force
$ffLicense = Join-Path (Split-Path (Split-Path $ffmpeg)) "LICENSE"   # builds from gyan.dev keep it next to bin\
if (Test-Path $ffLicense) { Copy-Item $ffLicense (Join-Path $stage "LICENSE.txt") -Force }
@"
This folder contains FFmpeg ($((& $ffmpeg -version | Select-Object -First 1)))
FFmpeg is licensed under the GNU GPL; see LICENSE.txt.
Source code: https://ffmpeg.org/download.html  -  build: https://www.gyan.dev/ffmpeg/builds/
"@ | Set-Content -Encoding utf8 (Join-Path $stage "README.txt")

# PyInstaller logs to stderr; with "Stop", Windows PowerShell 5.1 would treat that as a failure when
# output is redirected. Judge it by its exit code instead.
$ErrorActionPreference = "Continue"
$env:SERIESSYNC_FFMPEG_DIR = $stage
& $Python -m PyInstaller seriessync.spec --noconfirm --clean `
    --workpath (Join-Path $WorkDir "build") `
    --distpath dist
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$ErrorActionPreference = "Stop"

Copy-Item LICENSE dist\SeriesSync\LICENSE.txt -Force

# Portable zip: the portable.txt marker makes the app keep its settings and logs in a data\ folder
# next to the exe. The installer leaves the marker out (see installer\SeriesSync.iss).
@"
Series Sync, portable version.
This file makes Series Sync keep its settings and logs in the "data" folder here,
so nothing is left on the computer. Delete it to use %LOCALAPPDATA%\Series Sync instead.

SeriesSync.exe         the app
SeriesSync-Server.exe  server mode: runs in a console and opens your browser
                       (SeriesSync-Server.exe --help for options, e.g. --lan)
"@ | Set-Content -Encoding utf8 dist\SeriesSync\portable.txt
Compress-Archive -Path dist\SeriesSync -DestinationPath dist\SeriesSync-Portable.zip -Force
Write-Host "Built dist\SeriesSync\ and dist\SeriesSync-Portable.zip"
