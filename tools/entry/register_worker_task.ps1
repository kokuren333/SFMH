# Registers the on-demand scheduled task that runs the SFMH worker (WP-M2-07).
# Run once by hand on the PC (not by the harness, not by the hub):
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\entry\register_worker_task.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\entry\register_worker_task.ps1 -DryRun
# The task has no trigger: it starts only when the entry action start_worker runs it
# (schtasks /Run /TN SFMHWORKER). It runs as the current user, only while logged on
# (same model as SFSHWORKER), one instance at a time, without a time limit.
param(
    [string]$TaskName = "SFMHWORKER",
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$bat = Join-Path $root "tools\entry\run_worker.bat"
if (-not (Test-Path -LiteralPath $bat)) { throw "run_worker.bat not found: $bat" }

$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument ("/c `"" + $bat + "`"") -WorkingDirectory $root
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited

if ($DryRun) {
    Write-Output ("would register task " + $TaskName + ": cmd.exe /c `"" + $bat + "`"")
    exit 0
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Settings $settings -Principal $principal `
    -Description "SFMH worker (started by the entry runner action start_worker)" -Force | Out-Null
Write-Output ("registered " + $TaskName)
