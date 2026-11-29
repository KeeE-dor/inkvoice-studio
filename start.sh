#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "[1/3] Installing Python dependencies..."
  uv sync
fi

if [ ! -f "frontend/dist/index.html" ]; then
  echo "[2/3] Building frontend..."
  (cd frontend && npm install && npm run build)
fi

echo "[3/3] Starting InkVoice Studio..."
uv run python -m inkvoice.launcher "$@"
