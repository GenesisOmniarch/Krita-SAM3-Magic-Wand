# Set up the SAM 3.1 inference server on Windows and install the GIMP plug-in.
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_server.ps1 [-Checkpoint C:\path\sam3.1_multiplex.pt]
#
# Requires Python 3.12 (python.org or `winget install Python.Python.3.12`),
# Git, and an NVIDIA GPU with a recent driver.
param(
    [string]$Checkpoint = "",
    [string]$Python = "py -3.12",
    [string]$TorchIndex = "https://download.pytorch.org/whl/cu128",
    [switch]$SkipPlugin
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
if (-not $Checkpoint) { $Checkpoint = Join-Path $Root "models\sam3.1_multiplex.pt" }

Write-Host "==> creating venv in $Venv"
Invoke-Expression "$Python -m venv `"$Venv`""
$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip wheel

Write-Host "==> installing PyTorch (CUDA) from $TorchIndex"
& $Py -m pip install torch torchvision --index-url $TorchIndex

Write-Host "==> installing SAM 3 and runtime extras"
& $Py -m pip install "git+https://github.com/facebookresearch/sam3.git"
# sam3 imports triton unconditionally; on Windows it comes from triton-windows
& $Py -m pip install einops psutil pycocotools scipy pillow "setuptools<81" opencv-python-headless triton-windows

Write-Host "==> installing the wand server"
& $Py -m pip install -e (Join-Path $Root "server")

if (-not (Test-Path $Checkpoint)) {
    Write-Host "==> $Checkpoint not found, downloading from Hugging Face (facebook/sam3.1)"
    Write-Host "    (accept the licence on huggingface.co and run: $Venv\Scripts\hf.exe auth login)"
    New-Item -ItemType Directory -Force -Path (Split-Path $Checkpoint) | Out-Null
    & (Join-Path $Venv "Scripts\hf.exe") download facebook/sam3.1 sam3.1_multiplex.pt --local-dir (Split-Path $Checkpoint)
    if ($LASTEXITCODE -ne 0) { Write-Warning "download failed - put sam3.1_multiplex.pt at $Checkpoint manually" }
}

& $Py -c "import torch; print('torch', torch.__version__, '| CUDA:', torch.cuda.is_available())"

if (-not $SkipPlugin) {
    Write-Host "==> installing GIMP plug-in"
    & $Py (Join-Path $Root "scripts\install_plugin.py") --server-python $Py --checkpoint $Checkpoint
}
Write-Host "done. GIMP starts the server on demand, or run scripts\start_server.bat"
