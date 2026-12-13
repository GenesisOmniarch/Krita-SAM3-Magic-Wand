#!/usr/bin/env bash
# Set up the SAM 3.1 inference server (Linux / macOS*) and install the plug-in.
#
#   scripts/setup_server.sh [path/to/sam3.1_multiplex.pt]
#
# Environment overrides:
#   PYTHON=python3.12      interpreter used to create the venv (3.12+ recommended)
#   VENV=.venv             venv location
#   TORCH_INDEX=https://download.pytorch.org/whl/cu128   CUDA build of PyTorch
#   SKIP_PLUGIN=1          do not install the GIMP plug-in
#
# * SAM 3.1 needs an NVIDIA GPU with CUDA; macOS can only run the server on
#   another machine (see README).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3.12}"
VENV="${VENV:-$ROOT/.venv}"
TORCH_INDEX="${TORCH_INDEX:-https://download.pytorch.org/whl/cu128}"
CKPT="${1:-$ROOT/models/sam3.1_multiplex.pt}"

command -v "$PYTHON" >/dev/null || PYTHON=python3
echo "==> creating venv in $VENV with $PYTHON"
"$PYTHON" -m venv "$VENV"
PIP="$VENV/bin/pip"
"$PIP" install --upgrade pip wheel

echo "==> installing PyTorch (CUDA) from $TORCH_INDEX"
"$PIP" install torch torchvision --index-url "$TORCH_INDEX"

echo "==> installing SAM 3 (facebookresearch/sam3) and runtime extras"
"$PIP" install "git+https://github.com/facebookresearch/sam3.git"
"$PIP" install einops psutil pycocotools scipy pillow "setuptools<81" opencv-python-headless

echo "==> installing the wand server"
"$PIP" install -e "$ROOT/server"

if [ ! -f "$CKPT" ]; then
  echo "==> $CKPT not found, downloading from Hugging Face (facebook/sam3.1)"
  echo "    (you must have accepted the licence on huggingface.co and run: $VENV/bin/hf auth login)"
  mkdir -p "$(dirname "$CKPT")"
  if "$VENV/bin/hf" download facebook/sam3.1 sam3.1_multiplex.pt --local-dir "$(dirname "$CKPT")"; then
    :
  else
    echo "!! download failed - put sam3.1_multiplex.pt at $CKPT manually"
  fi
fi

"$VENV/bin/python" - <<'EOF'
import torch
print("torch", torch.__version__, "| CUDA available:", torch.cuda.is_available(),
      "|", torch.cuda.get_device_name() if torch.cuda.is_available() else "no GPU")
EOF

if [ "${SKIP_PLUGIN:-0}" != "1" ]; then
  echo "==> installing GIMP plug-in"
  "$VENV/bin/python" "$ROOT/scripts/install_plugin.py" --server-python "$VENV/bin/python" --checkpoint "$CKPT"
fi
echo "done. Start the server manually with: scripts/start_server.sh  (GIMP also starts it on demand)"
