@echo off
chcp 65001 >nul
cd /d %~dp0
echo ============================================
echo   AI Ops Terminal Assistant  v1.0
echo ============================================
if not exist .venv (
  echo [1/2] 首次运行，正在创建虚拟环境并安装依赖...
  set "UV_CACHE_DIR=%~dp0.uv-cache"
  uv venv .venv --python 3.12
  uv pip install --python ".venv\Scripts\python.exe" -r backend\requirements.txt
)
echo [2/2] 启动服务...
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8080
pause
