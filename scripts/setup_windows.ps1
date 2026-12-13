<#
.SYNOPSIS
  Installs the Krita SAM3 Magic Wand on Windows.

.DESCRIPTION
  1. Creates a Python 3.12 virtual environment in %LOCALAPPDATA%\SAM3MagicWand\venv
     with PyTorch (CUDA), SAM 3 (facebookresearch/sam3) and the engine of this repository.
     Krita's own Python is not touched: Krita starts this Python as a child process
     and talks to it through pipes (no server, no port).
  2. Copies the Krita plug-in to %APPDATA%\krita\pykrita\.
  3. Puts sam3.1_multiplex.pt into %LOCALAPPDATA%\SAM3MagicWand\models\ (copied from
     -Checkpoint, or downloaded from Hugging Face with -Download after `hf auth login`).
  4. Runs the engine's self check.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Checkpoint D:\models\sam3.1_multiplex.pt

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Download
#>
param(
    [string]$Python = "",              # python.exe 3.12 to create the SAM 3 venv
    [string]$Cuda = "cu128",           # PyTorch CUDA build: cu126, cu128, ...
    [string]$TorchVersion = "",        # e.g. 2.10.0 (default: latest for the CUDA build)
    [string]$Checkpoint = "",          # existing sam3.1_multiplex.pt to copy
    [switch]$Download,                 # download sam3.1_multiplex.pt from Hugging Face (licence must be accepted)
    [string]$Sam3Source = "https://github.com/facebookresearch/sam3/archive/refs/heads/main.zip",
    [switch]$PluginOnly,               # only (re)install the Krita plug-in
    [switch]$Mock                      # no GPU stack: venv with the test engine only
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$DataDir = Join-Path $env:LOCALAPPDATA "SAM3MagicWand"
$Venv = Join-Path $DataDir "venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
$Models = Join-Path $DataDir "models"
$PyKrita = Join-Path $env:APPDATA "krita\pykrita"

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Run($exe, [string[]]$argv) {
    Write-Host "    $exe $($argv -join ' ')" -ForegroundColor DarkGray
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "failed ($LASTEXITCODE): $exe $($argv -join ' ')" }
}

# ---------------------------------------------------------------------------
Step "Krita plug-in -> $PyKrita"
New-Item -ItemType Directory -Force -Path $PyKrita | Out-Null
$dst = Join-Path $PyKrita "sam3_magic_wand"
if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
Copy-Item -Recurse (Join-Path $Repo "krita\sam3_magic_wand") $dst
Get-ChildItem -Recurse -Directory -Filter "__pycache__" $dst | Remove-Item -Recurse -Force
Copy-Item (Join-Path $Repo "krita\sam3_magic_wand.desktop") $PyKrita -Force
if ($PluginOnly) { Write-Host "done (plug-in only)"; exit 0 }

# ---------------------------------------------------------------------------
Step "Python for the engine"
# Check the interpreter that pip will actually use, including during upgrades.
if (Test-Path $VenvPy) { $Python = $VenvPy }
if (-not $Python) {
    $versions = @("3.12")
    if ($Mock) { $versions += "3.13" }
    foreach ($v in $versions) {
        try {
            $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
            if ($LASTEXITCODE -eq 0 -and $p) { $Python = $p.Trim(); break }
        } catch { }
    }
}
if (-not $Python) {
    throw "Install Python 3.12 (winget install Python.Python.3.12) or pass -Python with its executable path."
}
$ver = (& $Python -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
if ($ver -ne "3.12" -and -not $Mock) {
    throw "SAM 3 requires NumPy 1.x. Install Python 3.12, close Krita, rename the existing venv folder if present ($Venv), and rerun setup. Found Python $ver."
}
Write-Host "    $Python ($ver)"

Step "virtual environment -> $Venv"
New-Item -ItemType Directory -Force -Path $DataDir, $Models | Out-Null
if (-not (Test-Path $VenvPy)) { Run $Python @("-m", "venv", $Venv) }
Run $VenvPy @("-m", "pip", "install", "--upgrade", "pip", "wheel")

if (-not $Mock) {
    $constraints = Join-Path $PSScriptRoot "sam3-constraints.txt"
    Step "Install compatible NumPy and SciPy together"
    Run $VenvPy @("-m", "pip", "install", "--only-binary=:all:", "-r", $constraints)

    Step "PyTorch ($Cuda)"
    $torch = if ($TorchVersion) { "torch==$TorchVersion" } else { "torch" }
    Run $VenvPy @("-m", "pip", "install", "-c", $constraints, $torch, "torchvision", "--index-url", "https://download.pytorch.org/whl/$Cuda")

    Step "SAM 3 and its runtime dependencies"
    Run $VenvPy @("-m", "pip", "install", "-c", $constraints, $Sam3Source)
    # SAM 3 imports triton at load time; triton-windows 3.N belongs to torch 2.(N+4)
    $tv = (& $VenvPy -c "import torch; print(torch.__version__.split('+')[0])").Trim()
    $tparts = $tv.Split(".")
    $triton = "triton-windows"
    if ($tparts[0] -eq "2" -and [int]$tparts[1] -ge 6) {
        $tm = [int]$tparts[1] - 4
        $triton = "triton-windows>=3.$tm,<3.$($tm + 1)"
    }
    Write-Host "    torch $tv -> $triton"
    Run $VenvPy @("-m", "pip", "install", "-c", $constraints, "einops", "psutil", "pycocotools", "setuptools<81", $triton, "huggingface_hub")
}

Step "engine (this repository)"
$engineArgs = @("-m", "pip", "install", "--upgrade", (Join-Path $Repo "engine"))
if (-not $Mock) { $engineArgs += @("-c", $constraints) }
Run $VenvPy $engineArgs
Step "Verify installed dependencies"
Run $VenvPy @("-m", "pip", "check")

# ---------------------------------------------------------------------------
if (-not $Mock) {
    Step "checkpoint sam3.1_multiplex.pt -> $Models"
    $target = Join-Path $Models "sam3.1_multiplex.pt"
    if ($Checkpoint) {
        if (-not (Test-Path $Checkpoint)) { throw "not found: $Checkpoint" }
        Copy-Item $Checkpoint $target -Force
    } elseif ($Download -and -not (Test-Path $target)) {
        Write-Host "    needs an accepted licence on https://huggingface.co/facebook/sam3.1 and 'hf auth login'"
        $code = "from huggingface_hub import hf_hub_download; print(hf_hub_download('facebook/sam3.1', 'sam3.1_multiplex.pt', local_dir=r'$Models'))"
        Run $VenvPy @("-c", $code)
    }
    if (-not (Test-Path $target)) {
        Write-Warning "sam3.1_multiplex.pt is missing. Put it at $target (or set its path in the docker under Engine)."
    }
}

# ---------------------------------------------------------------------------
Step "self check"
Push-Location $DataDir
try {
    $checkArgs = @("-m", "sam3_wand_engine", "--check")
    if ($Mock) { $checkArgs += @("--engine", "mock") }
    & $VenvPy @checkArgs
} finally { Pop-Location }

Write-Host @"

Next steps in Krita:
  1. Settings > Configure Krita > Python Plugin Manager: enable "SAM3 Magic Wand", restart Krita.
  2. Open an image and click the star + 3 icon in the selection tools. Select any other tool to leave SAM3.
  3. Optional settings: Settings > Dockers > "SAM3 Magic Wand".
"@ -ForegroundColor Green
