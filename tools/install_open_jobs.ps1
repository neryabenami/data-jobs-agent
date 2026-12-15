# One-time setup on your PC: makes the blue "open all jobs" row in the daily report work.
# Registers the  jobagent:  link type for the current Windows user only (no administrator rights needed)
# so that clicking it runs tools/open_jobs.ps1 from this folder.
#
#   powershell -ExecutionPolicy Bypass -File tools\install_open_jobs.ps1              # install
#   powershell -ExecutionPolicy Bypass -File tools\install_open_jobs.ps1 -Uninstall   # remove
param([switch]$Uninstall)

$ErrorActionPreference = "Stop"
$key = "HKCU:\Software\Classes\jobagent"

if ($Uninstall) {
    if (Test-Path $key) { Remove-Item -Path $key -Recurse }
    Write-Output "removed"
    exit 0
}

$handler = (Resolve-Path (Join-Path $PSScriptRoot "open_jobs.ps1")).Path
$command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$handler`" `"%1`""

if (-not (Test-Path $key)) { New-Item -Path $key | Out-Null }
Set-ItemProperty -Path $key -Name "(default)" -Value "URL:Job Agent - open all jobs"
Set-ItemProperty -Path $key -Name "URL Protocol" -Value ""
$cmdKey = "$key\shell\open\command"
if (-not (Test-Path $cmdKey)) { New-Item -Path $cmdKey -Force | Out-Null }
Set-ItemProperty -Path $cmdKey -Name "(default)" -Value $command
Write-Output "installed: jobagent: -> $handler"
