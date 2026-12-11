[CmdletBinding()]
param(
    [string]$Python = 'py',
    [string]$CudaIndex = 'https://download.pytorch.org/whl/cu128'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root '.venv-windows'
$pythonExe = Join-Path $venv 'Scripts\python.exe'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}

Push-Location $root
try {
    if (-not (Test-Path $pythonExe)) {
        if ($Python -eq 'py') { Invoke-Checked $Python @('-3.12', '-m', 'venv', $venv) }
        else { Invoke-Checked $Python @('-m', 'venv', $venv) }
    }
    Invoke-Checked $pythonExe @('-m', 'pip', 'install', '--upgrade', 'pip')
    Invoke-Checked $pythonExe @('-m', 'pip', 'install', 'torch==2.11.0', '--index-url', $CudaIndex)
    Invoke-Checked $pythonExe @('-m', 'pip', 'install', '-r', 'requirements-windows.txt')
    Invoke-Checked $pythonExe @('-m', 'pip', 'install', '-r', 'requirements/qwen-model.in', '-r', 'requirements-qwen.txt')
    Invoke-Checked $pythonExe @('-m', 'pip', 'check')
    Invoke-Checked $pythonExe @('-c', 'import torch; print("torch:", torch.__version__, "CUDA build:", torch.version.cuda); assert torch.version.cuda and torch.cuda.is_available(), "CUDA is unavailable: check the NVIDIA driver and PyTorch CUDA build"; print("GPU:", torch.cuda.get_device_name(0))')
    Write-Host 'Installation complete. Run .\windows_app\launch.ps1 -Doctor, then .\windows_app\launch.ps1.'
} finally { Pop-Location }
