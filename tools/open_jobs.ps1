# Opens every new analyst job of one report day in Chrome (one new window, a tab per job).
# Windows runs this for links like  jobagent://2026-12-15  (the blue row at the bottom of "חדשות אנליסט").
# Registered once by tools/install_open_jobs.ps1. The job list is reports/open/<date>.txt in the repository.
#
#   powershell -File tools\open_jobs.ps1 jobagent://2026-12-15 -DryRun   # print the URLs, open nothing
param([string]$Link = "", [switch]$DryRun)

$ErrorActionPreference = "Stop"
$Repo = "neryabenami/data-jobs-agent"

function Show-Message([string]$text) {
    if ($DryRun) { Write-Output $text; return }
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($text, "סוכן המשרות") | Out-Null
}

if ($Link -notmatch '(\d{4}-\d{2}-\d{2})') {
    Show-Message "הקישור לא תקין: $Link"
    exit 1
}
$day = $Matches[1]

# the repository copy first (the daily run pushes it right after the e-mail); the local clone as a fallback
$text = $null
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $text = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 20 `
        -Uri "https://raw.githubusercontent.com/$Repo/main/reports/open/$day.txt").Content
} catch {
    $local = Join-Path $PSScriptRoot "..\reports\open\$day.txt"
    if (Test-Path $local) { $text = Get-Content -Raw $local }
}
if ($text -is [byte[]]) { $text = [Text.Encoding]::ASCII.GetString($text) }
if (-not $text) {
    Show-Message "לא נמצאה רשימת משרות ליום $day. אולי אין חיבור לאינטרנט, או שהדוח של היום עוד לא עלה ל-GitHub."
    exit 1
}

# only plain web addresses are opened
$urls = @($text -split "`r?`n" | Where-Object { $_ -match '^https?://[^\s"]+$' })
if ($urls.Count -eq 0) {
    Show-Message "אין משרות חדשות ביום $day."
    exit 0
}
if ($DryRun) { $urls; exit 0 }

$chrome = "chrome"
foreach ($key in @("HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
                   "HKLM:\Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe")) {
    $p = (Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).'(default)'
    if ($p -and (Test-Path $p)) { $chrome = $p; break }
}
$chromeArgs = @("--new-window") + ($urls | ForEach-Object { '"' + $_ + '"' })
Start-Process -FilePath $chrome -ArgumentList $chromeArgs
