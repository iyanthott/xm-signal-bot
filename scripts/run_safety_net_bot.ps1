<#
  Safety net: fleet-wide guarantee that every open position has a stop-loss and is under the
  fleet ratchet, even if it wasn't opened by one of the 8 persistent bots (covers one-off
  baskets like Set 3 "3rd AI" and anything opened manually in the terminal). Never opens trades
  itself. Runs alongside the other bots.
    cd D:\Claude\XM\trading-signal-bot ; .\scripts\run_safety_net_bot.ps1
  Pause stop-adoption instantly: create data\safety_net\TRADING_PAUSED
#>
param([string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force data\safety_net | Out-Null
$crashes = New-Object System.Collections.Generic.List[datetime]
while ($true) {
  Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] starting Safety Net bot"
  & $Python -m poetry run python -m trading_signal_bot.safety_net_bot --env .env --lock-file data\safety_net\bot.lock
  if ($LASTEXITCODE -eq 0) { break }
  $now = Get-Date; $crashes.Add($now); $crashes.RemoveAll({ param($t) ($now - $t).TotalMinutes -gt 10 }) | Out-Null
  if ($crashes.Count -gt 5) { Write-Host "more than 5 crashes in 10 minutes - stopping"; exit 1 }
  Start-Sleep -Seconds 30
}
