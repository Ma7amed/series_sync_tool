# Checks that a built or installed Series Sync starts: the app (self-test: server up, page served,
# window library bundled) and server mode (answers on port 8000). Used by the release workflow.
#   .\tools\check_build.ps1 -Dir dist\SeriesSync
param([Parameter(Mandatory)][string]$Dir)
$ErrorActionPreference = "Stop"

$app = Start-Process (Join-Path $Dir "SeriesSync.exe") -ArgumentList "--selftest" -PassThru -Wait
if ($app.ExitCode -ne 0) { throw "SeriesSync.exe --selftest failed (exit code $($app.ExitCode))" }
Write-Host "SeriesSync.exe self-test OK"

$srv = Start-Process (Join-Path $Dir "SeriesSync-Server.exe") -ArgumentList "--no-browser" -PassThru -WindowStyle Hidden
$ok = $false
foreach ($i in 1..30) {
    Start-Sleep 1
    try { if ((Invoke-WebRequest http://127.0.0.1:8000 -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { $ok = $true; break } } catch {}
}
Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue
if (-not $ok) { throw "SeriesSync-Server.exe did not answer on port 8000" }
Write-Host "SeriesSync-Server.exe OK"
