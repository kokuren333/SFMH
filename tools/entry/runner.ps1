# SFMH entry runner (PC side). The hub (VM) puts req-<call_id>.json into the calls
# folder and runs:  powershell -NoProfile -ExecutionPolicy Bypass -File runner.ps1 <call_id>
# This script checks the call ID, runs the Python runner, and makes sure a
# res-<call_id>.json exists (written to a temporary name, then renamed).
# Protocol: docs/ENTRY_TRANSPORT.md. No secrets are read or written here.
# The SFSH runner (sfsh/_handoff/discord/runner.ps1) is a separate path and is not changed.
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$dataDir = if ($env:SFMH_DATA_DIR) { $env:SFMH_DATA_DIR } else { Join-Path $root "data" }
$calls = Join-Path $dataDir "entry\calls"
$python = Join-Path $root ".venv\Scripts\python.exe"

if ($args.Count -lt 1 -or -not ([string]$args[0] -match '^[A-Za-z0-9_-]{1,64}$')) {
    Write-Output "RUNNER_BAD_ID"
    exit 2
}
$callId = [string]$args[0]
New-Item -ItemType Directory -Force -Path $calls | Out-Null
$resPath = Join-Path $calls ("res-" + $callId + ".json")
$errLog = Join-Path $dataDir "entry\runner.err.log"

Set-Location $root
& $python -I -m harness.entry.runner --call-id $callId --calls-dir $calls --data-dir $dataDir 2>> $errLog | Out-Null
$rc = $LASTEXITCODE

if (-not (Test-Path -LiteralPath $resPath)) {
    # The Python runner could not write a response: answer with an error, atomically.
    $body = @{ protocol = "sfmh-entry/1"; ok = $false; action = $null;
               error = @{ type = "internal"; message = ("runner exit " + $rc) } } | ConvertTo-Json -Depth 4
    $tmpPath = $resPath + "." + $PID + ".tmp"
    [IO.File]::WriteAllText($tmpPath, $body, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmpPath -Destination $resPath -Force
}

# housekeeping: per-call files older than 2 days
Get-ChildItem -LiteralPath $calls -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^(req|res)-.+\.json$' -and $_.LastWriteTime -lt (Get-Date).AddDays(-2) } |
    Remove-Item -Force -ErrorAction SilentlyContinue
Write-Output "RUNNER_DONE"
