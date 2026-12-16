# Starts the agent in a window (handy for watching it work).
# If the agent is already running in the background, shows its live log instead of starting a second copy.
Set-Location -Path $PSScriptRoot
$Host.UI.RawUI.WindowTitle = "Freelancer AI Agent"
& "$PSScriptRoot\.venv\Scripts\python.exe" "$PSScriptRoot\main.py"
if ($LASTEXITCODE -eq 3) {
    Write-Host ""
    Write-Host "The agent is already running in the background. Showing its log." -ForegroundColor Green
    Write-Host "You can close this window at any time: the agent keeps working." -ForegroundColor Green
    Write-Host ""
    Get-Content -Path "$PSScriptRoot\data\agent.log" -Tail 20 -Wait -Encoding UTF8
} else {
    Write-Host ""
    Write-Host "The agent stopped (exit code $LASTEXITCODE). Press Enter to close the window." -ForegroundColor Yellow
    Read-Host | Out-Null
}
