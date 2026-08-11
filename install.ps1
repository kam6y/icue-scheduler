<#
.SYNOPSIS
    Create the venv and install cuesdk.

.DESCRIPTION
    Creates venv/ next to this script and installs requirements.txt into it.
    Pass -Python if the interpreter cannot be detected automatically.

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
    # Also pick up official installer builds that are not on PATH
    $candidates += Get-ChildItem `
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') `
        -ErrorAction Ignore | ForEach-Object { $_.FullName }

    foreach ($c in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path $c)) { continue }
        # The Microsoft Store alias stub exits non-zero, so it drops out here
        $version = & $c --version 2>&1
        if ($LASTEXITCODE -eq 0 -and $version -match 'Python 3\.') { return $c }
    }
    return $null
}

if (-not $Python) { $Python = Find-Python }
if (-not $Python) {
    throw 'No Python 3 found. Pass -Python <full path to python.exe>.'
}

Write-Host "Python: $Python ($(& $Python --version))"

if (Test-Path $venv) {
    Write-Host "Reusing the existing venv: $venv"
} else {
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the venv' }
    Write-Host "Created the venv: $venv"
}

$venvPy = Join-Path $venv 'Scripts\python.exe'
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $root 'requirements.txt') --quiet
if ($LASTEXITCODE -ne 0) { throw 'Failed to install cuesdk' }

Write-Host ''
Write-Host 'Done. Try it out (goes dark for 10 seconds):'
Write-Host "  $venvPy `"$(Join-Path $root 'night.py')`" --duration 10"
Write-Host ''
Write-Host 'Register the schedule:'
Write-Host "  $(Join-Path $root 'setup-schedule.ps1') -Start 23:00 -End 07:00"
