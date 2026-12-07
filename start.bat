@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================================
echo   枢机 · Agora Council 本机启动器 (Windows)
echo   自动识别本机 ChatGPT(codex) / Claude / Antigravity 订阅
echo ========================================================

where uv >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    if not exist ".venv" (
        echo [Agora] 正在使用 uv 初始化运行环境...
        uv sync
    )
    start "" "http://127.0.0.1:8000"
    uv run uvicorn agora.main:app --host 127.0.0.1 --port 8000
    goto :eof
)

if not exist ".venv" (
    echo [Agora] 正在使用 Python 创建虚拟环境并安装依赖...
    python -m venv .venv
    .venv\Scripts\pip install -e .
)
start "" "http://127.0.0.1:8000"
.venv\Scripts\uvicorn agora.main:app --host 127.0.0.1 --port 8000
