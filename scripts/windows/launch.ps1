# The one step to use Munshi: run by Munshi.bat (double-click).
#  - already running: opens it in the browser
#  - installed but stopped: starts it in the background (no window, no log), then opens it
#  - not installed yet: checks uv and Node are present, runs install.ps1, then opens it
# Nothing here keeps a console open once the app is up. Exit code 0 = fine.
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'env.ps1')

$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$backend = Join-Path $root 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$built = Join-Path $root 'frontend\dist\index.html'
$port = if ($env:MUNSHI_PORT) { $env:MUNSHI_PORT } else { '8787' }
$url = "http://127.0.0.1:$port"

function Get-MunshiHealth {
    try { Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2 } catch { $null }
}

# Fast path: it is up and already has a login, so there is nothing to explain.
$health = Get-MunshiHealth
if ($health -and -not $health.setup_required) {
    Start-Process $url
    exit 0
}

if (-not ((Test-Path $python) -and (Test-Path $built))) {
    $missing = @()
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        $missing += '  uv (Python tooling):  winget install --id astral-sh.uv -e'
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        $missing += '  Node.js (builds the web app):  winget install --id OpenJS.NodeJS.LTS -e'
    }
    if ($missing.Count) {
        Write-Host 'Munshi needs these installed first (run each line, then open a new window and double-click Munshi.bat again):' -ForegroundColor Yellow
        $missing | ForEach-Object { Write-Host $_ }
        exit 1
    }
    Write-Host 'First run: setting Munshi up. This takes a few minutes.' -ForegroundColor Cyan
    try {
        & (Join-Path $PSScriptRoot 'install.ps1') -NoBrowser
    } catch {
        Write-Host "Setup failed: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
    if (-not (Test-Path $python)) { Write-Host 'Setup did not finish.' -ForegroundColor Red; exit 1 }
}

# Starts the server detached if needed, prints the setup code on a first run, opens the browser.
& $python -m munshi start
exit $LASTEXITCODE
