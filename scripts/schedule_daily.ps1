# Sets up (or updates) a Windows scheduled task that runs the collector once a day.
#
# It uses pythonw.exe, so no console window pops up. Output goes to logs\collector.log.
# The computer has to be on; if it was off at the set time, the task runs as soon as it can.
#
# Usage, from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_daily.ps1             # 7:00 every day
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_daily.ps1 -Time 06:30
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_daily.ps1 -Remove     # Take it off.
param(
    [string]$Time = "07:00",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$taskName = "Steam Data Tracker daily"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Removed the scheduled task '$taskName'."
    return
}

$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    throw "Couldn't find $pythonw. Set up the .venv first (see CLAUDE.md)."
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m collector" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Collects the day's Steam numbers for every game in a group." -Force | Out-Null

Write-Output "Scheduled '$taskName' every day at $Time. Log: $(Join-Path $root 'logs\collector.log')"
