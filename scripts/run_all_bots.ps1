<#
  Starts the MT5 terminal (if not already up) and every live signal/trading bot, each in its
  own visible PowerShell window so Adrian can watch them directly - same pattern used for the
  manual "run all bots" relaunch, now wired to a Scheduled Task so it also runs at Windows logon.

    cd D:\Claude\XM\trading-signal-bot ; .\scripts\run_all_bots.ps1

  How new bots get picked up automatically:
  Every recurring bot's launcher follows the naming convention run_<name>_bot.ps1 (e.g.
  run_dip_bot.ps1 -> module trading_signal_bot.dip_bot). This script auto-discovers every
  scripts\run_*_bot.ps1 file and launches it - a new bot added later with that naming pattern
  starts getting launched automatically, with NOTHING to edit here.

  Only retired bots or one-time (non-recurring) jobs need to be listed in $Excluded below -
  everything else matching run_*_bot.ps1 is treated as part of the live fleet.

  Safe to re-run any time (e.g. if Windows re-fires the logon trigger on unlock): each bot is
  skipped if a matching trading_signal_bot.<module> python process is already running, so this
  never double-launches a bot.
#>
param(
  [string]$MT5Path = "C:\Program Files\XM Global MT5\terminal64.exe"
)

$RepoRoot = Split-Path $PSScriptRoot -Parent
Set-Location $RepoRoot

# Retired / rejected / one-time-only - must NEVER be auto-started even though their script name
# matches run_*_bot.ps1. Add a bot here only when it is genuinely retired, not just paused.
$Excluded = @(
  'run_p2_forwardtest_bot.ps1',  # Power of 2 - RETIRED 2026-12-15 (net ~break-even over 17 days live)
  'run_m1_bot.ps1'               # M1 scalping - rejected on spread economics, never enabled
)

function Write-Log([string]$Message) {
  Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
}

# --- MT5 terminal ---
if (-not (Get-Process -Name terminal64 -ErrorAction SilentlyContinue)) {
  Write-Log "MT5 terminal not running - starting it..."
  if (-not (Test-Path $MT5Path)) {
    Write-Error "MT5 terminal not found at $MT5Path. Pass -MT5Path <path to terminal64.exe>."
    exit 1
  }
  Start-Process -FilePath $MT5Path
  Start-Sleep -Seconds 15
} else {
  Write-Log "MT5 terminal already running."
}

# --- Discover the live bot fleet ---
$BotScripts = Get-ChildItem -Path (Join-Path $RepoRoot 'scripts') -Filter 'run_*_bot.ps1' |
  Where-Object { $Excluded -notcontains $_.Name } |
  Select-Object -ExpandProperty Name | Sort-Object

if (-not $BotScripts) {
  Write-Error "No bot scripts found under scripts\run_*_bot.ps1 - nothing to launch."
  exit 1
}
Write-Log "Live fleet ($($BotScripts.Count) bots): $($BotScripts -join ', ')"

function Test-BotAlreadyRunning([string]$ModuleName) {
  $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue
  foreach ($p in $procs) {
    if ($p.CommandLine -and $p.CommandLine -like "*trading_signal_bot.$ModuleName*") { return $true }
  }
  return $false
}

$launched = 0
$skipped = 0
foreach ($script in $BotScripts) {
  $moduleGuess = ($script -replace '^run_', '') -replace '\.ps1$', ''
  if (Test-BotAlreadyRunning $moduleGuess) {
    Write-Log "$script - already running, skipping."
    $skipped++
    continue
  }
  Write-Log "launching $script ..."
  Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", "cd '$RepoRoot'; .\scripts\$script" -WindowStyle Normal
  $launched++
  Start-Sleep -Milliseconds 800
}

Write-Log "Done. $launched bot window(s) opened, $skipped already running and skipped."
