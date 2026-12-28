# Shows whether Munshi is running, and why it last failed to start.
. (Join-Path $PSScriptRoot 'env.ps1')
$task = Get-ScheduledTask -TaskName 'Munshi' -TaskPath '\Munshi\' -ErrorAction SilentlyContinue
if ($task) {
    $info = $task | Get-ScheduledTaskInfo
    Write-Host "Task state: $($task.State); last run $($info.LastRunTime) (result $($info.LastTaskResult))"
} else {
    Write-Host 'Background task: not installed (run scripts\install.ps1)'
}
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -TimeoutSec 3
    Write-Host "Server: up, version $($health.version)" -ForegroundColor Green
} catch {
    Write-Host 'Server: not responding' -ForegroundColor Red
}
# Written by the server when startup fails (migration, database key, port in use); removed once
# it starts cleanly.
$startError = Join-Path $script:DataDir 'last-start-error.txt'
if (Test-Path $startError) {
    Write-Host "Last startup failure: $(Get-Content $startError -Raw)" -ForegroundColor Yellow
}
$backups = Join-Path $script:DataDir 'backups'
$latest = Get-ChildItem $backups -Filter 'munshi-*.db' -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -First 1
if ($latest) { Write-Host "Latest daily backup: $($latest.Name)" } else { Write-Host 'Daily backups: none yet' }
