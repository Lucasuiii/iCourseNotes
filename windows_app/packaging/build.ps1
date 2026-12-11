[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$CudaIndex = 'https://download.pytorch.org/whl/cu128',
    [string]$Python = 'python',
    [string]$InnoCompiler = 'iscc.exe'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$output = [IO.Path]::GetFullPath($OutputDirectory)
$build = Join-Path $output 'build'
$stage = Join-Path $build 'payload'
$envPython = Join-Path $build 'venv\Scripts\python.exe'
if (Test-Path $build) { throw 'Output build directory already exists; choose an empty output directory.' }
New-Item -ItemType Directory -Force $build | Out-Null
function Checked([string]$program, [string[]]$argv) {
    & $program @argv
    if ($LASTEXITCODE -ne 0) { throw "$program failed with exit code $LASTEXITCODE" }
}
Push-Location $root
try {
    Checked $Python @('-m', 'venv', (Join-Path $build 'venv'))
    Checked $envPython @('-m', 'pip', 'install', '--upgrade', 'pip')
    Checked $envPython @('-m', 'pip', 'install', 'torch==2.11.0', '--index-url', $CudaIndex)
    Checked $envPython @('-m', 'pip', 'install', '-r', 'requirements-windows.txt')
    Checked $envPython @('-m', 'pip', 'install', '-r', 'requirements/qwen-model.in', '-r', 'requirements-qwen.txt')
    Checked $envPython @('-m', 'pip', 'check')
    Checked $envPython @('windows_app/packaging/stage.py', $stage)
    Checked (Join-Path $stage 'runtime\python.exe') @('-c', 'import torch, PySide6.QtWebEngineWidgets, qwen_asr, win32crypt; assert torch.version.cuda, "CUDA PyTorch required"')
    Checked $InnoCompiler @("/DPayload=$stage", "/O$output", (Join-Path $PSScriptRoot 'installer.iss'))
} finally { Pop-Location }
