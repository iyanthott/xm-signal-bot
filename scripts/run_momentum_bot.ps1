<#
  Bot 10 "Momentum Persistence": NOT YET APPROVED FOR LIVE TRADING. Built 2026-12-14 per Adrian's
  "5 new day-trading bots, no market limit, do not deploy, wait for me". XM_MOM_ENABLED defaults OFF
  (dry run) even once this script is run - see src/trading_signal_bot/momentum_bot.py's docstring and
  CHECKLIST.md for the full research log before setting XM_MOM_ENABLED=1 in .env.
  Demo trading only, own magic number (570060), own risk breaker (XM_MOM_RISK_CAP_PCT).
    cd D:\Claude\XM\trading-signal-bot ; .\scripts\run_momentum_bot.ps1
  Pause trading instantly: create data\momentum\TRADING_PAUSED
#>
param([string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force data\momentum | Out-Null
$crashes = New-Object System.Collections.Generic.List[datetime]
while ($true) {
  Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] starting Momentum Persistence bot"
  & $Python -m poetry run python -m trading_signal_bot.momentum_bot --env .env --lock-file data\momentum\bot.lock
  if ($LASTEXITCODE -eq 0) { break }
  $now = Get-Date; $crashes.Add($now); $crashes.RemoveAll({ param($t) ($now - $t).TotalMinutes -gt 10 }) | Out-Null
  if ($crashes.Count -gt 5) { Write-Host "more than 5 crashes in 10 minutes - stopping"; exit 1 }
  Start-Sleep -Seconds 30
}
