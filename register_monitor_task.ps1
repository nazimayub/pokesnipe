# Registers a Windows Scheduled Task that runs the PokeSnipe monitor automatically.
# Usage:  powershell -ExecutionPolicy Bypass -File register_monitor_task.ps1 [-Minutes 20]
# Remove: Unregister-ScheduledTask -TaskName "PokeSnipe Monitor" -Confirm:$false
param([int]$Minutes = 20)

$root = "C:\Users\karee\buyee-bid-finder"
$py   = Join-Path $root ".venv\Scripts\pythonw.exe"   # pythonw = no console window
if (-not (Test-Path $py)) { Write-Error "venv python not found at $py"; exit 1 }

$action  = New-ScheduledTaskAction -Execute $py -Argument "monitor.py" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
            -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName "PokeSnipe Monitor" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Scan tracked Pokemon cards and log/alert on profitable auctions." -Force

Write-Host "Registered 'PokeSnipe Monitor' to run every $Minutes minutes."
Write-Host "Alerts -> data\alerts.log / data\alerts.csv.  Run now: Start-ScheduledTask -TaskName 'PokeSnipe Monitor'"
