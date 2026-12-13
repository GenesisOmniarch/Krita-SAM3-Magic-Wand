#!/usr/bin/env bash
# Krita SAM3 Magic Wand - setup for Linux (the Windows script is setup_windows.ps1).
#   scripts/setup_linux.sh [--checkpoint /path/sam3.1_multiplex.pt] [--download] [--cuda cu128] [--mock]
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/sam3-magic-wand"
VENV="$DATA/venv"
MODELS="$DATA/models"
PYKRITA="${XDG_DATA_HOME:-$HOME/.local/share}/krita/pykrita"
PYTHON="${PYTHON:-python3.12}"
CUDA=cu128
CKPT=""
DOWNLOAD=0
MOCK=0
while [ $# -gt 0 ]; do
  case "$1" in
    --checkpoint) CKPT="$2"; shift 2 ;;
    --download) DOWNLOAD=1; shift ;;
    --cuda) CUDA="$2"; shift 2 ;;
    --mock) MOCK=1; shift ;;
    --python) PYTHON="$2"; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

echo "==> Krita plug-in -> $PYKRITA"
mkdir -p "$PYKRITA"
rm -rf "$PYKRITA/sam3_magic_wand"
cp -r "$REPO/krita/sam3_magic_wand" "$PYKRITA/"
find "$PYKRITA/sam3_magic_wand" -name __pycache__ -prune -exec rm -rf {} +
cp "$REPO/krita/sam3_magic_wand.desktop" "$PYKRITA/"

echo "==> venv -> $VENV"
mkdir -p "$DATA" "$MODELS"
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
if [ "$MOCK" = 0 ] && ! "$VENV/bin/python" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
  echo "SAM 3 needs NumPy 1.x. Use Python 3.12 and rename the old venv ($VENV) before retrying." >&2
  exit 1
fi
"$VENV/bin/python" -m pip install --upgrade pip wheel
engine_args=()
if [ "$MOCK" = 0 ]; then
  constraints="$REPO/scripts/sam3-constraints.txt"
  engine_args=(-c "$constraints")
  "$VENV/bin/python" -m pip install --only-binary=:all: -r "$constraints"
  "$VENV/bin/python" -m pip install -c "$constraints" torch torchvision --index-url "https://download.pytorch.org/whl/$CUDA"
  "$VENV/bin/python" -m pip install -c "$constraints" "https://github.com/facebookresearch/sam3/archive/refs/heads/main.zip"
  "$VENV/bin/python" -m pip install -c "$constraints" einops psutil pycocotools "setuptools<81" triton huggingface_hub
fi
"$VENV/bin/python" -m pip install --upgrade "${engine_args[@]}" "$REPO/engine"
"$VENV/bin/python" -m pip check

if [ "$MOCK" = 0 ]; then
  if [ -n "$CKPT" ]; then cp "$CKPT" "$MODELS/sam3.1_multiplex.pt"
  elif [ "$DOWNLOAD" = 1 ] && [ ! -f "$MODELS/sam3.1_multiplex.pt" ]; then
    "$VENV/bin/python" -c "from huggingface_hub import hf_hub_download; print(hf_hub_download('facebook/sam3.1', 'sam3.1_multiplex.pt', local_dir='$MODELS'))"
  fi
  [ -f "$MODELS/sam3.1_multiplex.pt" ] || echo "WARNING: put sam3.1_multiplex.pt into $MODELS" >&2
fi

echo "==> self check"
cd "$DATA"
if [ "$MOCK" = 1 ]; then "$VENV/bin/python" -m sam3_wand_engine --check --engine mock || true
else "$VENV/bin/python" -m sam3_wand_engine --check || true; fi
echo
echo "Krita: Settings > Configure Krita > Python Plugin Manager > enable 'SAM3 Magic Wand', restart Krita."
