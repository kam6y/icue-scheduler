<#
.SYNOPSIS
    iCUE 消灯スケジュールをタスクスケジューラに登録する。

.DESCRIPTION
    指定した消灯開始時刻に night.py を起動し、night.py 自身が復帰時刻に終了する。
    ログオン時トリガーも登録するので、夜間に再起動しても消灯状態が復元される
    (night.py が現在時刻を見て、時間帯外なら何もせず終了する)。

.EXAMPLE
    .\setup-schedule.ps1
    既定の 23:00 消灯 / 07:00 点灯で登録する。

.EXAMPLE
    .\setup-schedule.ps1 -Start 01:30 -End 09:00
    時刻を変えて登録し直す (同名タスクは上書きされる)。

.EXAMPLE
    .\setup-schedule.ps1 -Unregister
    登録したタスクを削除する。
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
            Write-Host "削除しました: $name"
        }
    }
    return
}

foreach ($path in @($pythonw, $script)) {
    if (-not (Test-Path $path)) { throw "見つかりません: $path" }
}

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('"{0}" --start {1} --end {2}' -f $script, $Start, $End) `
    -WorkingDirectory $root

# 8 時間動き続けるので実行時間の上限を外す。多重起動もしない。
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew

# iCUE はユーザーセッション上で動くので、対話ログオン中のみ実行する
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskMain -Force `
    -Trigger (New-ScheduledTaskTrigger -Daily -At $Start) `
    -Action $action -Settings $settings -Principal $principal `
    -Description "毎日 $Start に iCUE のライティングを消灯し、$End に元のキャンバスへ戻す" | Out-Null
Write-Host "登録しました: $taskMain  (毎日 $Start 起動 / $End 復帰)"

# 夜間に再起動した場合の復元用。iCUE の起動を待ってから実行する。
$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$logonTrigger.Delay = 'PT2M'

Register-ScheduledTask -TaskName $taskLogon -Force `
    -Trigger $logonTrigger `
    -Action $action -Settings $settings -Principal $principal `
    -Description "ログオン時、消灯時間帯 ($Start-$End) の中なら消灯し直す" | Out-Null
Write-Host "登録しました: $taskLogon  (ログオン 2 分後に時間帯を判定)"

Write-Host ''
Write-Host '手動で今すぐ消灯:  Start-ScheduledTask -TaskName "iCUE Night Light"'
Write-Host '手動で今すぐ点灯:  Stop-ScheduledTask  -TaskName "iCUE Night Light"'
Write-Host ("ログ: {0}" -f (Join-Path $root 'night.log'))
