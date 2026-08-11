<#
.SYNOPSIS
    Register the iCUE blackout schedule with Task Scheduler.

.DESCRIPTION
    Starts night.py at the given time. night.py exits on its own when the
    window ends, so no separate stop task is needed.

    A logon trigger is registered as well, so the dark state survives a reboot
    during the night: night.py checks the current time and does nothing if it
    is started outside the window.

.EXAMPLE
    .\setup-schedule.ps1
    Register with the defaults: dark from 23:00, lights back at 07:00.

.EXAMPLE
    .\setup-schedule.ps1 -Start 01:30 -End 09:00
    Register different times. Tasks with the same name are overwritten.

.EXAMPLE
    .\setup-schedule.ps1 -Unregister
    Remove both tasks.
#>
[CmdletBinding()]
param(
    [ValidatePattern('^\d{1,2}:\d{2}$')]
    [string]$Start = '23:00',

    [ValidatePattern('^\d{1,2}:\d{2}$')]
    [string]$End = '07:00',

    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'

$root       = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw    = Join-Path $root 'venv\Scripts\pythonw.exe'
$script     = Join-Path $root 'night.py'
$taskMain   = 'iCUE Night Light'
$taskLogon  = 'iCUE Night Light (Logon)'

if ($Unregister) {
    foreach ($name in @($taskMain, $taskLogon)) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction Ignore) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "Removed: $name"
        }
    }
    return
}

foreach ($path in @($pythonw, $script)) {
    if (-not (Test-Path $path)) { throw "Not found: $path  (run .\install.ps1 first)" }
}

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('"{0}" --start {1} --end {2}' -f $script, $Start, $End) `
    -WorkingDirectory $root

# The task runs for hours, so drop the execution time limit. Never run twice.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew

# iCUE lives in the user session, so only run while interactively logged on
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskMain -Force `
    -Trigger (New-ScheduledTaskTrigger -Daily -At $Start) `
    -Action $action -Settings $settings -Principal $principal `
    -Description "Turn iCUE lighting off at $Start and hand it back at $End" | Out-Null
Write-Host "Registered: $taskMain  (daily at $Start, lights return at $End)"

# Recovery after a reboot during the night. Wait for iCUE to come up first.
$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$logonTrigger.Delay = 'PT2M'

Register-ScheduledTask -TaskName $taskLogon -Force `
    -Trigger $logonTrigger `
    -Action $action -Settings $settings -Principal $principal `
    -Description "On logon, go dark again if inside the window ($Start-$End)" | Out-Null
Write-Host "Registered: $taskLogon  (checks the window 2 minutes after logon)"

Write-Host ''
Write-Host 'Lights off now:  Start-ScheduledTask -TaskName "iCUE Night Light"'
Write-Host 'Lights on now:   Stop-ScheduledTask  -TaskName "iCUE Night Light"'
Write-Host ("Log: {0}" -f (Join-Path $root 'night.log'))
