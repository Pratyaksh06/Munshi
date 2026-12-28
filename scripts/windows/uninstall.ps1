# Stops Munshi and removes its background task.
# Your data folder and the database key in Credential Manager are NOT touched.
$ErrorActionPreference = 'Stop'
$taskName = 'Munshi'
$taskPath = '\Munshi\'
$task = Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
if ($task) {
    Stop-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Confirm:$false
    Write-Host 'Background task removed.'
} else {
    Write-Host 'No background task found.'
}
