#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

HOST="${AGORA_HOST:-0.0.0.0}"
PORT="${AGORA_PORT:-8000}"

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

if command -v uv >/dev/null 2>&1; then
  if [ ! -d ".venv" ]; then
    echo "[Agora] 正在初始化 Python 虚拟环境并安装依赖..."
    uv sync
  fi
  echo "[Agora] 枢机 (Agora Council) 已启动 -> http://${HOST}:${PORT}"
  exec uv run uvicorn agora.main:app --host "$HOST" --port "$PORT"
else
  if [ ! -d ".venv" ]; then
    python3 -m venv .venv
    .venv/bin/pip install -e .
  fi
  echo "[Agora] 枢机 (Agora Council) 已启动 -> http://${HOST}:${PORT}"
  exec .venv/bin/uvicorn agora.main:app --host "$HOST" --port "$PORT"
fi
