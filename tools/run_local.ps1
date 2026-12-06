# Local fallback runner for the Metaculus bot (Windows Task Scheduler, every 20 min).
# Single-instance via lock file; logs to $env:KAM_LOCAL_DIR\logs (default: <repo>\local\logs). Keys come from .env / user env.
param([string]$Mode = "tournament")
$ErrorActionPreference = "Continue"
$repo = "C:\_workspace\metaculus-bot"
$base = if ($env:KAM_LOCAL_DIR) { $env:KAM_LOCAL_DIR } else { Join-Path $repo "local" }
$logDir = Join-Path $base "logs"
$lock = Join-Path $logDir "run_$Mode.lock"
New-Item -ItemType Directory -Force $logDir | Out-Null
if (Test-Path $lock) {
    $age = (Get-Date) - (Get-Item $lock).LastWriteTime
    if ($age.TotalMinutes -lt 90) { exit 0 }   # previous run still going
    Remove-Item $lock -Force
}
# RAM floor: skip this tick if < 2.5 GB free
$freeMB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024
if ($freeMB -lt 2500) { Add-Content (Join-Path $logDir "skipped.log") "$(Get-Date -Format s) skip $Mode free=${freeMB}MB"; exit 0 }
Set-Content $lock $PID
try {
    $stamp = Get-Date -Format "yyyyMMdd_HHmm"
    $env:KAM_SPEND_LOG = Join-Path $base "spend.parquet"
    $env:KAM_REPORTS_DIR = Join-Path $base "reports"
    $env:PYTHONIOENCODING = "utf-8"
    Set-Location $repo
    $log = Join-Path $logDir "${Mode}_$stamp.log"
    cmd /c "`"$repo\.venv\Scripts\python.exe`" kam_bot.py --mode $Mode > `"$log`" 2>&1"
} finally {
    Remove-Item $lock -Force -ErrorAction SilentlyContinue
}
# keep 7 days of logs
Get-ChildItem $logDir -Filter "*.log" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-7) } | Remove-Item -Force
