<#
.SYNOPSIS
    venv を作って cuesdk を入れる。

.DESCRIPTION
    リポジトリ直下に venv/ を作り、requirements.txt を入れる。
    Python が自動検出できない場合は -Python でフルパスを指定する。

.EXAMPLE
    .\install.ps1

.EXAMPLE
    .\install.ps1 -Python "C:\Python313\python.exe"
#>
[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = Join-Path $root 'venv'

function Find-Python {
    $candidates = @()
    foreach ($name in 'python', 'python3', 'py') {
        Get-Command $name -All -ErrorAction Ignore |
            ForEach-Object { $candidates += $_.Source }
    }
    # PATH に通っていない公式インストーラ版も拾う
    $candidates += Get-ChildItem `
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') `
        -ErrorAction Ignore | ForEach-Object { $_.FullName }

    foreach ($c in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path $c)) { continue }
        # Microsoft Store のエイリアススタブは非 0 で落ちるのでここで弾かれる
        $version = & $c --version 2>&1
        if ($LASTEXITCODE -eq 0 -and $version -match 'Python 3\.') { return $c }
    }
    return $null
}

if (-not $Python) { $Python = Find-Python }
if (-not $Python) {
    throw 'Python 3 が見つかりません。-Python <python.exe のフルパス> で指定してください。'
}

Write-Host "Python: $Python ($(& $Python --version))"

if (Test-Path $venv) {
    Write-Host "既存の venv を使います: $venv"
} else {
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'venv の作成に失敗しました' }
    Write-Host "venv を作成しました: $venv"
}

$venvPy = Join-Path $venv 'Scripts\python.exe'
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $root 'requirements.txt') --quiet
if ($LASTEXITCODE -ne 0) { throw 'cuesdk のインストールに失敗しました' }

Write-Host ''
Write-Host '完了。動作確認 (10 秒だけ消灯):'
Write-Host "  $venvPy `"$(Join-Path $root 'night.py')`" --duration 10"
Write-Host ''
Write-Host 'スケジュール登録:'
Write-Host "  $(Join-Path $root 'setup-schedule.ps1') -Start 23:00 -End 07:00"
