[CmdletBinding()]
param(
    [ValidateSet('cn', 'official')]
    [string]$Mirror = 'cn',
    [string]$CudaIndex = 'https://download.pytorch.org/whl/cu128',
    [string]$AppDir = '',
    [string]$TargetDir = ''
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
if (-not $TargetDir) {
    $TargetDir = Join-Path $env:LOCALAPPDATA 'iCourseNotes\cuda-site'
}
$CacheDir = Join-Path $env:LOCALAPPDATA 'iCourseNotes\pip-cache'
New-Item -ItemType Directory -Force $TargetDir | Out-Null
New-Item -ItemType Directory -Force $CacheDir | Out-Null

# Keep domestic users fast while allowing official fallback.
$PipIndexArgs = if ($Mirror -eq 'cn') {
    @('-i', 'https://pypi.tuna.tsinghua.edu.cn/simple', '--trusted-host', 'pypi.tuna.tsinghua.edu.cn')
} else {
    @()
}
$TorchExtra = if ($Mirror -eq 'cn') {
    @('--extra-index-url', $CudaIndex)
} else {
    @('--index-url', $CudaIndex)
}

function Invoke-PipWithRetry {
    param([string[]]$PipArgs, [int]$MaxAttempts = 3)
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        Write-Host "[Attempt $attempt/$MaxAttempts] python -m pip $($PipArgs -join ' ')"
        & $PythonExe -m pip @PipArgs --cache-dir $CacheDir --retries 5 --timeout 120
        if ($LASTEXITCODE -eq 0) {
            return
        }
        if ($attempt -lt $MaxAttempts) {
            Start-Sleep -Seconds (5 * $attempt)
        }
    }
    throw "pip 安装在重试 $MaxAttempts 次后仍失败，可稍后重新运行此脚本以利用缓存断点续装。"
}

Write-Host "Installing CUDA PyTorch & Qwen3-ASR dependencies into persistent directory: $TargetDir"
Write-Host "Mirror mode: $Mirror"

# Ensure pip is available inside the isolated runtime or fallback to python -m pip.
Invoke-PipWithRetry -PipArgs (@('install', '--target', $TargetDir, '--upgrade', 'torch==2.11.0') + $TorchExtra)
Invoke-PipWithRetry -PipArgs (@('install', '--target', $TargetDir, '--upgrade', '-r', (Join-Path $BundleRoot 'requirements\qwen-model.in'), '-r', (Join-Path $BundleRoot 'requirements-qwen.txt')) + $PipIndexArgs)

if ($Mirror -eq 'cn') {
    Write-Host "提示：下载 Qwen3-ASR 权重时建议设置环境变量 HF_ENDPOINT=https://hf-mirror.com"
}

& $PythonExe -c "import torch; print('torch:', torch.__version__, 'CUDA build:', torch.version.cuda, 'available:', torch.cuda.is_available()); print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"
if ($LASTEXITCODE -ne 0) {
    throw "CUDA 自检未通过，请确认 NVIDIA 驱动已安装。"
}
Write-Host "完成！后续升级 iCourseNotes 客户端时，$TargetDir 中的加速依赖将自动保留。"
