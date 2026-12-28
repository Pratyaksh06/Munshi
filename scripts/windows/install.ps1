# Installs (or updates) Munshi as a per-user background app.
#  - installs backend dependencies and applies database migrations
#  - builds the web UI
#  - registers a Task Scheduler task that starts the server hidden at logon and relaunches it
#    within 5 minutes if it ever stops
# Safe to re-run. Does not need administrator rights. Never touches your data folder contents.
# -NoBrowser: do not start the app's first-run page at the end (launch.ps1 does that itself).
param([switch]$NoBrowser)
# Native tools (uv, npm) write progress to stderr; Windows PowerShell 5.1 would treat that as
# a terminating error under 'Stop'. Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'env.ps1')

$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$taskName = 'Munshi'
$taskPath = '\Munshi\'
$url = 'http://127.0.0.1:8787'

Write-Host '1/4 Backend dependencies and database' -ForegroundColor Cyan
Push-Location $backend
try {
    uv sync --frozen --no-dev
    if ($LASTEXITCODE) { throw 'uv sync failed' }
    # Prints a one-time setup code while no login exists: the first sign-in page asks for it.
    uv run --no-dev python -m munshi init
    if ($LASTEXITCODE) { throw 'munshi init failed' }

    # The database key lives only in Windows Credential Manager. Without a recovery kit, a
    # Windows reinstall makes the database and every backup unreadable. Asked once.
    $kitMarker = Join-Path $script:DataDir 'recovery-kit-created.txt'
    if (-not (Test-Path $kitMarker)) {
        Write-Host ''
        Write-Host 'Recovery kit: a file holding your database key, for a USB drive or paper.' -ForegroundColor Cyan
        $kitPath = Read-Host 'Full path for it on a removable drive (for example a USB drive), or Enter to skip'
        if ($kitPath) {
            uv run --no-dev python -m munshi recovery-kit --out $kitPath
            if ($LASTEXITCODE) {
                Write-Host 'The recovery kit was NOT written (see the message above).' -ForegroundColor Red
            } else {
                Set-Content -Path $kitMarker -Value "Recovery kit written on $(Get-Date -Format s)" -Encoding utf8
            }
        }
        if (-not (Test-Path $kitMarker)) {
            Write-Host 'No recovery kit yet. If Windows is reinstalled, your data and backups cannot be opened.' -ForegroundColor Red
            Write-Host 'Create one with: cd backend; uv run python -m munshi recovery-kit --out <path on a USB drive>' -ForegroundColor Red
        }
    }
} finally { Pop-Location }

Write-Host '2/4 Web UI' -ForegroundColor Cyan
Push-Location $frontend
try {
    npm ci --no-fund --no-audit
    if ($LASTEXITCODE) { throw 'npm ci failed' }
    npm run build
    if ($LASTEXITCODE) { throw 'UI build failed' }
} finally { Pop-Location }

Write-Host '3/4 Background task' -ForegroundColor Cyan
$pythonw = Join-Path $backend '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "missing $pythonw" }
$user = "$env:USERDOMAIN\$env:USERNAME"

$existing = Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
if ($existing) {
    Stop-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Confirm:$false -ErrorAction Stop
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument '-m munshi serve' -WorkingDirectory $backend
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
# Watchdog: fire every 5 minutes starting now (a logon trigger's repetition would only begin at the
# next logon). MultipleInstances=IgnoreNew makes this a no-op while the server is running.
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$trigger = @($atLogon, $watchdog)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal `
    -Description 'Munshi local server (127.0.0.1:8787)' -ErrorAction Stop | Out-Null

Write-Host '4/4 Starting' -ForegroundColor Cyan
Start-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction Stop
$ok = $false
for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 500
    try { $ok = (Invoke-WebRequest -UseBasicParsing "$url/api/health").StatusCode -eq 200 } catch { }
}
if (-not $ok) { throw "server did not respond; run scripts\status.ps1 or see $script:DataDir\logs\munshi.log" }
Write-Host "Munshi is running at $url" -ForegroundColor Green
if (-not $NoBrowser) {
    # Opens the app and, on a first run, shows the setup code for the sign-in page.
    & (Join-Path $backend '.venv\Scripts\python.exe') -m munshi start
}
