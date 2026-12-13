#!/usr/bin/env bash
# Start the SAM 3.1 Magic Wand server (extra arguments are passed through).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${VENV:-$ROOT/.venv}"
CKPT="${SAM3_CHECKPOINT:-$ROOT/models/sam3.1_multiplex.pt}"
cd "$ROOT/server"
exec "$VENV/bin/python" -m sam3_wand_server --checkpoint "$CKPT" "$@"
