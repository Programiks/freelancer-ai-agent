# Registers a Windows Task Scheduler task that runs the agent in the background:
#   - starts 1 minute after you log in to Windows (the network is usually up by then);
#   - pythonw.exe = no console window;
#   - if the agent crashes, Windows restarts it after 1 minute;
#   - no time limit, works on battery, never two copies at once.
# Run once:     powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1
# Remove:       powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1 -Remove
param([switch]$Remove)

$TaskName = "Freelancer AI Agent"

if ($Remove) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Autostart removed." -ForegroundColor Green
    return
}

$Pythonw = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
$Main = Join-Path $PSScriptRoot "main.py"
if (-not (Test-Path $Pythonw)) {
    Write-Host "Not found: $Pythonw. Create the virtual environment first (see README, Setup)." -ForegroundColor Red
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $Pythonw -Argument "`"$Main`"" -WorkingDirectory $PSScriptRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Trigger.Delay = "PT1M"
$Settings = New-ScheduledTaskSettingsSet `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Description "Freelancer.com AI agent: job search, bid drafts, client conversations in Telegram" -Force | Out-Null

Write-Host "Autostart is set: the agent will start 1 minute after you log in to Windows." -ForegroundColor Green
Write-Host "Start now:  Start-ScheduledTask -TaskName `"$TaskName`""
Write-Host "Stop:       Stop-ScheduledTask -TaskName `"$TaskName`""
Write-Host "Log:        $PSScriptRoot\data\agent.log"
