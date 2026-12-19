# Builds dist\VideoSync\VideoSync.exe (one-folder build, ffmpeg bundled) and dist\VideoSync.zip.
# Run from the repo root:  .\build_exe.ps1
# Needs: .venv-win with requirements + pyinstaller, and ffmpeg/ffprobe on PATH (winget install Gyan.FFmpeg).
# The GitHub release workflow (.github/workflows/release.yml) runs this same script.
param(
    # Build cache. Defaults to D:\tmp (C: is nearly full on the dev machine), else the system temp folder.
    [string]$WorkDir = $(if (Test-Path "D:\tmp") { "D:\tmp\claude-video_sync\pyinstaller" } else { Join-Path ([IO.Path]::GetTempPath()) "videosync-pyinstaller" }),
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
& $Python -m PyInstaller launcher.py `
    --name VideoSync `
    --icon "$PSScriptRoot\assets\icon.ico" `
    --onedir --console --noconfirm --clean `
    --workpath (Join-Path $WorkDir "build") `
    --specpath $WorkDir `
    --distpath dist `
    --paths $PSScriptRoot `
    --add-data "$PSScriptRoot\templates;templates" `
    --add-data "$stage;ffmpeg" `
    --hidden-import scene_align `
    --collect-submodules uvicorn
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$ErrorActionPreference = "Stop"

Copy-Item LICENSE dist\VideoSync\LICENSE.txt -Force
Compress-Archive -Path dist\VideoSync -DestinationPath dist\VideoSync.zip -Force
Write-Host "Built dist\VideoSync\VideoSync.exe and dist\VideoSync.zip"
