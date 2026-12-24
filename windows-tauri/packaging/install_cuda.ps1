[CmdletBinding()]
param(
    [ValidateSet('cn', 'official')]
    [string]$Mirror = 'cn',
    [switch]$Repair,
    [string]$AppDir = ''
)

$ErrorActionPreference = 'Stop'

if (-not $AppDir) {
    $AppDir = Split-Path -Parent $PSScriptRoot
}
$BundleRoot = if (Test-Path (Join-Path $AppDir 'runtime\python.exe')) {
    $AppDir
} elseif (Test-Path (Join-Path $AppDir 'runtime-bundle\runtime\python.exe')) {
    Join-Path $AppDir 'runtime-bundle'
} else {
    throw "未找到内嵌 Python 运行时，请确认 AppDir 指向 iCourseNotes 安装目录: $AppDir"
}

$PythonExe = Join-Path $BundleRoot 'runtime\python.exe'
$ArgsList = @('-m', 'windows_app.cuda_setup', 'install', '--mirror', $Mirror)
if ($Repair) {
    $ArgsList += '--repair'
}

Write-Host "委托 windows_app.cuda_setup 安装 CUDA PyTorch (2.11.0+cu128) 与 Qwen3-ASR…"
Push-Location $BundleRoot
try {
    & $PythonExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "CUDA 依赖安装未完成（退出码 $LASTEXITCODE）。"
    }
} finally {
    Pop-Location
}
