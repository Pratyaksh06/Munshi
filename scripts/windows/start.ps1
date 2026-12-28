# Runs the Munshi server in THIS console (shows the log; Ctrl+C stops it). For everyday use,
# double-click Munshi.bat instead: it starts the app in the background and opens it.
# Serves on http://127.0.0.1:8787 (loopback only).
# Native tools (uv, npm) write progress to stderr; Windows PowerShell 5.1 would treat that as
# a terminating error under 'Stop'. Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'env.ps1')
Push-Location (Join-Path $PSScriptRoot '..\..\backend')
try {
    uv run python -m munshi serve
} finally {
    Pop-Location
}
