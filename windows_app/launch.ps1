[CmdletBinding()]
param([switch]$Doctor)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $root '.venv-windows\Scripts\python.exe'
if (-not (Test-Path $pythonExe)) { throw 'Windows environment missing. Run .\windows_app\install.ps1 first.' }
Push-Location $root
try {
    if ($Doctor) { & $pythonExe -m windows_app --doctor }
    else { & $pythonExe -m windows_app }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally { Pop-Location }
